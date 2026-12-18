"""API tests. A 4-day fixture snapshot and a fake Snowflake connection stand in for real data."""
from __future__ import annotations

import json
import logging
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from app.export_snapshot import export
from app.main import DataService, app
from app.sources import SnapshotSource, SnowflakeSource, SourceError, snowflake_settings

FIXTURES = Path(__file__).parent / "fixtures"


def snapshot():
    return SnapshotSource(FIXTURES)


class BrokenSnowflake:
    """Connects fine, then every query fails (like an expired trial mid-run)."""

    name = "snowflake"

    def __init__(self):
        self.calls = 0

    def query(self, sql, params=None):
        self.calls += 1
        raise SourceError("simulated Snowflake outage")

    def describe(self):
        return {"source": self.name}


def unreachable_snowflake():
    raise SourceError("Snowflake is not reachable: simulated")


@pytest.fixture
def client():
    app.state.data = DataService(mode="snapshot", snapshot_factory=snapshot)
    with TestClient(app) as test_client:
        yield test_client
    app.state.data = None


@pytest.fixture
def log_lines():
    records = []

    class Collect(logging.Handler):
        def emit(self, record):
            records.append({"message": record.getMessage(), **getattr(record, "fields", {})})

    handler = Collect()
    main.log.addHandler(handler)
    yield records
    main.log.removeHandler(handler)


# ----------------------------------------------------------------- /health

def test_health_reports_the_source_without_querying_it(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["mode"] == "snapshot" and body["source"] == "snapshot"
    assert body["snapshot_exported_at"] == "2026-12-18T00:00:00+00:00"
    assert "X-Cache" not in response.headers          # no data query was made


# ----------------------------------------------------------------- /metrics/summary

def test_summary_numbers(client):
    response = client.get("/metrics/summary")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["days"] == 4
    assert data["first_day"] == "2026-11-27" and data["last_day"] == "2026-11-30"
    assert data["total_trips"] == 8500
    assert data["member_share"] == round(6000 / 8500, 4)
    assert data["electric_share"] == round(3800 / 8500, 4)
    assert data["avg_trips_per_day"] == 2125.0
    assert data["busiest_day"] == {"ride_date": "2026-11-28", "trips": 3000}
    assert response.json()["meta"]["source"] == "snapshot"


# ----------------------------------------------------------------- /metrics/daily

def test_daily_defaults_to_the_last_30_days_of_data(client):
    body = client.get("/metrics/daily").json()
    assert body["meta"]["end"] == "2026-11-30" and body["meta"]["start"] == "2026-11-01"
    assert [row["ride_date"] for row in body["data"]] == ["2026-11-27", "2026-11-28", "2026-11-29", "2026-11-30"]
    first = body["data"][0]
    assert first["trips"] == 2000 and first["is_weekend"] is False and first["is_wet_day"] is False
    assert body["data"][2]["is_wet_day"] is True
    assert body["data"][3]["temperature_mean_c"] is None


def test_daily_range(client):
    body = client.get("/metrics/daily", params={"start": "2026-11-28", "end": "2026-11-29"}).json()
    assert [row["trips"] for row in body["data"]] == [3000, 1000]
    assert body["meta"]["days"] == 2


@pytest.mark.parametrize("params", [
    {"start": "2026-11-30", "end": "2026-11-01"},      # start after end
    {"start": "2025-01-01", "end": "2026-11-30"},      # more than 366 days
    {"start": "not-a-date"},
])
def test_daily_rejects_bad_ranges(client, params):
    assert client.get("/metrics/daily", params=params).status_code == 422


# ----------------------------------------------------------------- /metrics/top-stations

def test_top_stations_default(client):
    body = client.get("/metrics/top-stations").json()
    assert [row["station_id"] for row in body["data"]] == ["JC115", "HB101", "HB102"]   # 0-trip station left out
    assert body["data"][0]["trips_started"] == 179562
    assert body["meta"] == {"source": "snapshot", "cached": False, "limit": 10, "area": None}


def test_top_stations_limit_and_area(client):
    assert len(client.get("/metrics/top-stations", params={"limit": 2}).json()["data"]) == 2
    hoboken = client.get("/metrics/top-stations", params={"area": "Hoboken"}).json()["data"]
    assert {row["area"] for row in hoboken} == {"Hoboken"} and len(hoboken) == 2


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 51}, {"area": "Brooklyn"}])
def test_top_stations_rejects_bad_parameters(client, params):
    assert client.get("/metrics/top-stations", params=params).status_code == 422


# ----------------------------------------------------------------- logging, headers, cache

def test_request_id_timing_and_cache_headers(client):
    first = client.get("/metrics/top-stations", headers={"X-Request-ID": "abc123"})
    second = client.get("/metrics/top-stations")
    assert first.headers["X-Request-ID"] == "abc123"
    assert len(second.headers["X-Request-ID"]) == 12
    assert float(first.headers["X-Response-Time-ms"]) >= 0
    assert first.headers["X-Cache"] == "MISS" and second.headers["X-Cache"] == "HIT"
    assert second.json()["meta"]["cached"] is True


def test_every_request_is_logged_as_one_json_line(client, log_lines):
    client.get("/metrics/daily", params={"start": "2026-11-28", "end": "2026-11-29"},
               headers={"X-Request-ID": "req-1"})
    client.get("/metrics/top-stations", params={"limit": 0})
    requests = [line for line in log_lines if line.get("event") == "request"]
    assert [(r["path"], r["status"]) for r in requests] == [("/metrics/daily", 200), ("/metrics/top-stations", 422)]
    first = requests[0]
    assert first["request_id"] == "req-1" and first["method"] == "GET" and first["cache"] == "MISS"
    assert "start=2026-11-28" in first["query"] and first["duration_ms"] >= 0


def test_json_formatter_writes_valid_json():
    record = logging.LogRecord("citibike.api", logging.INFO, __file__, 1, "request", None, None)
    record.fields = {"path": "/health", "status": 200}
    line = json.loads(main.JsonFormatter().format(record))
    assert line["message"] == "request" and line["path"] == "/health" and line["status"] == 200


# ----------------------------------------------------------------- choosing and falling back

def test_auto_mode_falls_back_when_a_snowflake_query_fails(log_lines):
    broken = BrokenSnowflake()
    app.state.data = DataService(mode="auto", snowflake_factory=lambda: broken, snapshot_factory=snapshot)
    with TestClient(app) as test_client:
        response = test_client.get("/metrics/summary")
        assert response.status_code == 200
        assert response.json()["meta"]["source"] == "snapshot"
        assert test_client.get("/health").json()["fallbacks_since_start"] >= 1
    app.state.data = None
    assert broken.calls >= 1
    assert any(line.get("event") == "fallback" for line in log_lines)


def test_auto_mode_uses_the_snapshot_when_snowflake_is_unreachable_at_startup():
    data = DataService(mode="auto", snowflake_factory=unreachable_snowflake, snapshot_factory=snapshot)
    assert data.active.name == "snapshot"
    assert "not reachable" in data.startup_note


def test_snowflake_only_mode_answers_503_when_snowflake_fails():
    app.state.data = DataService(mode="snowflake", snowflake_factory=BrokenSnowflake)
    with TestClient(app) as test_client:
        assert test_client.get("/metrics/summary").status_code == 503
        assert test_client.get("/health").status_code == 200
    app.state.data = None


def test_snowflake_only_mode_refuses_to_start_without_snowflake():
    with pytest.raises(SourceError):
        DataService(mode="snowflake", snowflake_factory=unreachable_snowflake)


def test_auto_mode_runs_on_snowflake_alone_when_there_is_no_snapshot(tmp_path):
    data = DataService(mode="auto", snowflake_factory=BrokenSnowflake,
                       snapshot_factory=lambda: SnapshotSource(tmp_path))
    assert data.active.name == "snowflake" and data.snapshot is None
    assert "No snapshot" in data.startup_note


def test_auto_mode_needs_at_least_one_source(tmp_path):
    with pytest.raises(SourceError):
        DataService(mode="auto", snowflake_factory=unreachable_snowflake,
                    snapshot_factory=lambda: SnapshotSource(tmp_path))


def test_unknown_mode_is_rejected():
    with pytest.raises(ValueError):
        DataService(mode="postgres")


# ----------------------------------------------------------------- the Snowflake source itself

ENV = {
    "API_SNOWFLAKE_ACCOUNT": "ORG-ACCT", "API_SNOWFLAKE_USER": "CITIBIKE_API_SVC",
    "API_SNOWFLAKE_PRIVATE_KEY_PATH": "~/.snowflake/keys/citibike_api.p8",
    "API_SNOWFLAKE_ROLE": "CITIBIKE_API_READER", "API_SNOWFLAKE_WAREHOUSE": "CITIBIKE_WH",
    "API_SNOWFLAKE_DATABASE": "citibike", "API_SNOWFLAKE_SCHEMA": "citibike_gold",
}


class FakeCursor:
    def __init__(self, log):
        self.log = log
        self.description = [("RIDE_DATE",), ("TRIPS",), ("MEMBER_SHARE",), ("IS_WET_DAY",)]

    def execute(self, sql, params=None):
        self.log.append((sql, params))

    def fetchall(self):
        return [(date(2026, 11, 30), 2500, Decimal("0.8000"), False)]


class FakeConnection:
    def __init__(self, log):
        self.log = log

    def cursor(self):
        return FakeCursor(self.log)


def test_snowflake_source_qualifies_tables_and_converts_values():
    executed, connect_args = [], {}

    def connect(**kwargs):
        connect_args.update(kwargs)
        return FakeConnection(executed)

    source = SnowflakeSource(env=ENV, connect=connect)
    rows = source.query("select * from {daily_ridership} where ride_date >= :start", {"start": "2026-11-01"})

    assert connect_args["authenticator"] == "SNOWFLAKE_JWT" and connect_args["role"] == "CITIBIKE_API_READER"
    assert "~" not in connect_args["private_key_file"]
    sql, params = executed[-1]
    assert "CITIBIKE.CITIBIKE_GOLD.DAILY_RIDERSHIP" in sql and "%(start)s" in sql
    assert params == {"start": "2026-11-01"}
    assert rows == [{"ride_date": "2026-11-30", "trips": 2500, "member_share": 0.8, "is_wet_day": False}]


def test_snowflake_source_reports_a_failed_connection_as_source_error():
    def connect(**kwargs):
        raise OSError("JWT token is invalid")

    with pytest.raises(SourceError, match="not reachable"):
        SnowflakeSource(env=ENV, connect=connect)


def test_missing_snowflake_settings_are_named():
    with pytest.raises(SourceError, match="API_SNOWFLAKE_ROLE"):
        snowflake_settings({k: v for k, v in ENV.items() if k != "API_SNOWFLAKE_ROLE"})


# ----------------------------------------------------------------- snapshot export round trip

def test_export_then_read_back_gives_the_same_answers(tmp_path):
    original = snapshot()
    manifest = export(original, tmp_path)
    assert manifest["rows"] == {"daily_ridership": 4, "top_stations": 4}
    copy = SnapshotSource(tmp_path)
    sql = "select sum(trips) as trips, sum(is_wet_day) as wet from {daily_ridership}"
    assert copy.query(sql) == original.query(sql) == [{"trips": 8500, "wet": 1}]
    assert copy.query("select * from {top_stations} order by start_rank") == \
        original.query("select * from {top_stations} order by start_rank")
