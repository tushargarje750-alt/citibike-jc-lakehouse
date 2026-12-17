"""Unit tests for the Snowflake loader. A fake cursor stands in for Snowflake, so no driver,
account or network is needed; the fake bucket from conftest.py stands in for S3."""
import json
import os
import re
from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

import pytest

import load_snowflake
from citibike_ingest import snowflake_load as sl
from citibike_ingest import weather
from conftest import CURRENT_HEADER, LEGACY_HEADER, FakeBucket, csv_text, make_zip


class FakeCursor:
    """Records every statement and answers the few queries the loader reads back."""

    def __init__(self, manifest=(), copy_fails=False):
        self.statements = []
        self.many = []
        self.manifest = {key: etag for key, etag in manifest}
        self.bronze = {}            # month -> rows
        self.staged_rows = {}       # staged file name -> rows
        self.copy_fails = copy_fails
        self.description = None
        self._result = []

    def _answer(self, columns, rows):
        self.description = [(c,) for c in columns]
        self._result = rows

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        text = " ".join(sql.split())
        self._answer([], [])
        if text.startswith("SELECT source_key, source_etag FROM"):
            self._answer(["SOURCE_KEY", "SOURCE_ETAG"], list(self.manifest.items()))
        elif text.startswith("PUT "):
            path = re.search(r"PUT 'file://([^']+)'", text).group(1)
            with open(path) as handle:
                self.staged_rows[os.path.basename(path) + ".gz"] = sum(1 for line in handle if line.strip()) - 1
        elif text.startswith("COPY INTO"):
            if self.copy_fails:
                raise RuntimeError("simulated COPY failure")
            files = re.findall(r"'(JC-[^']+\.gz)'", text)
            rows = []
            for name in files:
                month = re.search(r"JC-(\d{6})", name).group(1)
                self.bronze[month] = self.staged_rows[name]
                rows.append((f"raw_stage/tripdata/current/{name}", "LOADED", self.staged_rows[name], self.staged_rows[name]))
            self._answer(["file", "status", "rows_parsed", "rows_loaded"], rows)
        elif text.startswith("INSERT INTO CITIBIKE_LANDING.TRIPDATA_MANIFEST"):
            self.manifest[params[0]] = params[3]
            self.last_manifest_row = dict(zip(sl.MANIFEST_COLUMNS, params))
            self.manifest_rows = getattr(self, "manifest_rows", {})
            self.manifest_rows[params[1]] = params[sl.MANIFEST_COLUMNS.index("data_rows")]
        elif text.startswith("WITH versions AS"):
            landed = getattr(self, "manifest_rows", {})
            months = sorted(set(landed) | set(self.bronze))
            rows = [(m, landed.get(m), self.bronze.get(m), (self.bronze.get(m) or 0) - (landed.get(m) or 0)) for m in months]
            self._answer(["MONTH", "LANDED_ROWS", "BRONZE_ROWS", "DIFFERENCE"], rows)
        return self

    def executemany(self, sql, rows):
        self.many.append((sql, list(rows)))
        return self

    def fetchall(self):
        return list(self._result)

    def sql(self, prefix):
        return [s for s, _ in self.statements if " ".join(s.split()).startswith(prefix)]


@pytest.fixture
def bucket():
    b = FakeBucket()
    b.put("JC-202012-citibike-tripdata.csv.zip", make_zip({"a.csv": csv_text(LEGACY_HEADER, 3)}))
    b.put("JC-202102-citibike-tripdata.csv.zip", make_zip({"b.csv": csv_text(CURRENT_HEADER, 5)}))
    b.put("JC-202207-citbike-tripdata.csv.zip", make_zip({"c.csv": csv_text(CURRENT_HEADER, 7)}))
    b.put("JC-202610-citibike-tripdata.zip", make_zip({"d.csv": csv_text(CURRENT_HEADER, 2)}))
    return b


def quiet(_):
    pass


# ----------------------------------------------------------------- settings

def test_settings_name_every_missing_variable():
    with pytest.raises(RuntimeError) as error:
        sl.settings_from_env({"SNOWFLAKE_ACCOUNT": "ORG-ACCT"})
    for name in ("SNOWFLAKE_USER", "SNOWFLAKE_PRIVATE_KEY_PATH", "SNOWFLAKE_DATABASE"):
        assert name in str(error.value)


def test_settings_expand_the_home_folder_in_the_key_path():
    env = {name: "x" for name in sl.REQUIRED_ENV}
    env["SNOWFLAKE_PRIVATE_KEY_PATH"] = "~/.snowflake/keys/citibike_svc.p8"
    settings = sl.settings_from_env(env)
    assert settings["private_key_file"] == os.path.expanduser("~/.snowflake/keys/citibike_svc.p8")
    assert "~" not in settings["private_key_file"]


# ----------------------------------------------------------------- SQL

def test_bronze_table_matches_the_databricks_columns():
    for name in sl.CURRENT_COLUMNS + [m[0] for m in sl.METADATA_COLUMNS]:
        assert f"{name} " in sl.TRIPS_DDL
    assert "TIMESTAMP_NTZ" in sl.TRIPS_DDL and "STRING" not in sl.TRIPS_DDL


def test_put_quotes_paths_with_spaces():
    sql = sl.put_sql("/Users/me/Documents/citi bikes/repo/data/JC-202102.csv")
    assert sql.startswith("PUT 'file:///Users/me/Documents/citi bikes/repo/data/JC-202102.csv' ")
    assert "@CITIBIKE_LANDING.RAW_STAGE/tripdata/current/" in sql
    assert "AUTO_COMPRESS = TRUE" in sql and "OVERWRITE = TRUE" in sql


def test_copy_loads_all_files_in_one_statement_with_metadata():
    sql = sl.copy_sql(["JC-202102.csv.gz", "JC-202103.csv.gz"], "run123")
    assert sql.count("COPY INTO") == 1
    assert "FILES = ('JC-202102.csv.gz', 'JC-202103.csv.gz')" in sql
    assert "$13" in sql and "$14" not in sql
    assert "METADATA$FILENAME" in sql and "METADATA$FILE_LAST_MODIFIED" in sql
    assert "METADATA$START_SCAN_TIME" in sql and "SYSDATE" not in sql
    assert "'run123'" in sql and "ON_ERROR = ABORT_STATEMENT" in sql
    assert "JC-([0-9]{6})" in sql


def test_copy_refuses_an_empty_file_list():
    with pytest.raises(ValueError):
        sl.copy_sql([], "run")


def test_manifest_values_turn_lists_and_times_into_text():
    from datetime import datetime, timezone
    record = {c: None for c in sl.MANIFEST_COLUMNS}
    record.update(csv_paths=["/a.csv"], landed_at=datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc))
    values = dict(zip(sl.MANIFEST_COLUMNS, sl.manifest_values(record)))
    assert values["csv_paths"] == '["/a.csv"]'
    assert values["landed_at"] == "2026-12-17 06:00:00"


# ----------------------------------------------------------------- trips end to end

def test_first_run_loads_every_current_month_once(bucket, tmp_path):
    cursor = FakeCursor()
    result = sl.load_trips(cursor, str(tmp_path), fetch=bucket.fetch, log=quiet)

    assert result.landed == 3 and result.loaded == 3          # 202012 is older than the cut-off
    assert result.rows_loaded == 5 + 7 + 2
    assert len(cursor.sql("PUT ")) == 3
    assert len(cursor.sql("COPY INTO")) == 1                     # one COPY for the whole run
    assert result.months_mismatched == []
    assert sorted(cursor.bronze) == ["202102", "202207", "202610"]
    # extracted CSVs are removed after a successful load; the zips stay as the audit copy
    assert not list((tmp_path / "tripdata" / "csv").rglob("*.csv"))
    assert len(list((tmp_path / "tripdata" / "zip").glob("*.zip"))) == 3


def test_second_run_uploads_and_copies_nothing(bucket, tmp_path):
    cursor = FakeCursor()
    sl.load_trips(cursor, str(tmp_path), fetch=bucket.fetch, log=quiet)
    second = FakeCursor(manifest=cursor.manifest.items())
    second.manifest_rows, second.bronze = cursor.manifest_rows, cursor.bronze

    result = sl.load_trips(second, str(tmp_path), fetch=bucket.fetch, log=quiet)

    assert result.loaded == 0 and result.already_loaded == 3
    assert second.sql("PUT ") == [] and second.sql("COPY INTO") == []
    assert result.months_mismatched == []


def test_max_files_loads_a_small_batch_first(bucket, tmp_path):
    cursor = FakeCursor()
    result = sl.load_trips(cursor, str(tmp_path), max_files=1, fetch=bucket.fetch, log=quiet)
    assert result.loaded == 1 and list(cursor.bronze) == ["202102"]


def test_failed_copy_records_nothing_so_the_next_run_retries(bucket, tmp_path):
    cursor = FakeCursor(copy_fails=True)
    with pytest.raises(RuntimeError):
        sl.load_trips(cursor, str(tmp_path), fetch=bucket.fetch, log=quiet)
    assert cursor.manifest == {}
    assert cursor.sql("INSERT INTO CITIBIKE_LANDING.TRIPDATA_MANIFEST") == []


def test_a_file_with_an_unexpected_header_is_not_loaded(tmp_path):
    bucket = FakeBucket()
    bucket.put("JC-202102-citibike-tripdata.csv.zip", make_zip({"b.csv": csv_text(CURRENT_HEADER, 5)}))
    bucket.put("JC-202103-citibike-tripdata.csv.zip", make_zip({"c.csv": csv_text(LEGACY_HEADER, 4)}))
    cursor = FakeCursor()

    result = sl.load_trips(cursor, str(tmp_path), fetch=bucket.fetch, log=quiet)

    assert result.loaded == 1
    assert [key for key, _ in result.failures] == ["JC-202103-citibike-tripdata.csv.zip"]
    assert "JC-202103" not in " ".join(cursor.sql("COPY INTO"))


def test_mismatch_between_bronze_and_landing_is_reported(bucket, tmp_path):
    cursor = FakeCursor()
    original = cursor.execute

    def lossy(sql, params=None):
        out = original(sql, params)
        if sql.startswith("COPY INTO"):
            cursor.bronze["202207"] -= 1          # pretend one row went missing
        return out

    cursor.execute = lossy
    result = sl.load_trips(cursor, str(tmp_path), fetch=bucket.fetch, log=quiet)
    assert [row["month"] for row in result.months_mismatched] == ["202207"]


# ----------------------------------------------------------------- weather

def fake_weather_fetch(url):
    query = parse_qs(urlparse(url).query)
    start = date.fromisoformat(query["start_date"][0])
    end = date.fromisoformat(query["end_date"][0])
    days = [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]
    daily = {"time": days, **{v: [1.0] * len(days) for v in weather.DAILY_VARIABLES}}
    return json.dumps({"latitude": 40.7, "longitude": -74.0, "elevation": 9, "daily": daily}).encode()


def test_weather_is_rebuilt_in_one_transaction_in_batches(tmp_path, monkeypatch):
    monkeypatch.setattr(weather, "date", type("D", (date,), {"today": classmethod(lambda cls: date(2017, 3, 20))}))
    cursor = FakeCursor()
    result = sl.load_weather(cursor, str(tmp_path), first_day=date(2015, 9, 1),
                             fetch=fake_weather_fetch, batch_size=200, log=quiet)

    assert result.years_fetched >= 2 and result.failures == []
    assert result.first_day == "2015-09-01"
    statements = [" ".join(s.split()) for s, _ in cursor.statements]
    begin = statements.index("BEGIN")
    assert statements[begin + 1] == "DELETE FROM CITIBIKE_BRONZE.WEATHER_DAILY_RAW"
    assert statements[-1] == "COMMIT"
    inserted = sum(len(rows) for _, rows in cursor.many)
    assert inserted == result.rows and all(len(rows) <= 200 for _, rows in cursor.many)
    assert all(row[-1].startswith("open_meteo_daily_") for _, rows in cursor.many for row in rows)


def test_weather_rows_reject_a_day_that_appears_twice(tmp_path):
    folder = tmp_path / "weather"
    folder.mkdir()
    payload = json.loads(fake_weather_fetch("x?start_date=2024-01-01&end_date=2024-01-02"))
    (folder / "open_meteo_daily_2024.json").write_text(json.dumps(payload))
    (folder / "open_meteo_daily_2024_copy.json").write_text(json.dumps(payload))
    with pytest.raises(RuntimeError):
        sl.weather_rows(str(folder))


# ----------------------------------------------------------------- summary

def test_summary_block_shows_the_numbers_for_the_metrics_log(bucket, tmp_path):
    cursor = FakeCursor()
    trips = sl.load_trips(cursor, str(tmp_path), fetch=bucket.fetch, log=quiet)
    totals = {"months": 3, "first_month": "202102", "last_month": "202610",
              "rows_total": 14, "blank_ride_id": 0}
    text = "\n".join(load_snowflake.summary_lines(trips, totals, None, 12.3))
    assert "loaded this run:             3" in text
    assert "rows loaded this run:        14" in text
    assert "months with a row mismatch:  0 of 3" in text
    assert "rows in bronze:              14" in text
