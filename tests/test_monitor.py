"""Tests for the Snowflake monitor. A fake cursor answers each check's query; no driver needed."""
from __future__ import annotations

import re
from contextlib import contextmanager
from datetime import date

import pytest

import monitor_snowflake
from citibike_ingest import monitor
from citibike_ingest.monitor import FAIL, OK, WARN, Thresholds


def healthy():
    """Answers that look like the real project on 2026-12-18."""
    return {
        "trips_freshness": [{"NEWEST": date(2026, 11, 30), "DAYS_OLD": 18}],
        "weather_freshness": [{"NEWEST": date(2026, 12, 11), "DAYS_OLD": 7}],
        "bronze_matches_landing": [
            {"MONTH": "202610", "LANDED_ROWS": 111446, "BRONZE_ROWS": 111446, "DIFFERENCE": 0},
            {"MONTH": "202611", "LANDED_ROWS": 84676, "BRONZE_ROWS": 84676, "DIFFERENCE": 0},
        ],
        "staged_rows_accounted": [{"STAGED": 5511121, "ACCEPTED": 5443601, "REJECTED": 67520}],
        "gold_matches_silver": [{"GOLD_TRIPS": 5443601, "SILVER_TRIPS": 5443601}],
        "gold_tables_not_empty": [{"TABLE_NAME": name, "ROW_COUNT": 10} for name in monitor.GOLD_TABLES],
        "latest_month_volume": [{"MONTH": date(2026, 11, 1), "TRIPS": 84618, "YEAR_BEFORE": 76000}],
        "latest_month_quarantine": [{"MONTH": "202611", "STAGED": 84676, "REJECTED": 58}],
    }


class FakeCursor:
    def __init__(self, answers):
        self.answers = answers
        self.statements = []
        self.description, self._rows = None, []

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        match = re.search(r"-- check: (\w+)", sql)
        rows = self.answers.get(match.group(1), []) if match else []
        names = list(rows[0]) if rows else ["X"]
        self.description = [(name,) for name in names]
        self._rows = [tuple(row[name] for name in names) for row in rows]
        return self

    def fetchall(self):
        return list(self._rows)


def run_with(**changes):
    answers = healthy()
    answers.update(changes)
    return monitor.run_checks(FakeCursor(answers))


def status_of(run, check):
    return next(r.status for r in run.results if r.check == check)


# ----------------------------------------------------------------- the checks on real-looking data

def test_healthy_project_passes_every_check():
    run = run_with()
    assert [r.check for r in run.results] == [
        "trips_freshness", "weather_freshness", "bronze_matches_landing", "staged_rows_accounted",
        "gold_matches_silver", "gold_tables_not_empty", "latest_month_volume", "latest_month_quarantine"]
    assert run.status == OK and run.count(OK) == 8


@pytest.mark.parametrize("days, expected", [(45, OK), (46, WARN), (62, WARN), (63, FAIL)])
def test_trip_freshness_thresholds(days, expected):
    run = run_with(trips_freshness=[{"NEWEST": date(2026, 10, 1), "DAYS_OLD": days}])
    assert status_of(run, "trips_freshness") == expected


def test_stale_weather_means_the_pipeline_stopped():
    run = run_with(weather_freshness=[{"NEWEST": date(2026, 11, 20), "DAYS_OLD": 28}])
    assert status_of(run, "weather_freshness") == FAIL and run.status == FAIL


def test_missing_data_fails_instead_of_passing_silently():
    run = run_with(trips_freshness=[{"NEWEST": None, "DAYS_OLD": None}])
    assert status_of(run, "trips_freshness") == FAIL


def test_a_month_that_differs_from_landing_fails_and_is_named():
    months = healthy()["bronze_matches_landing"] + [
        {"MONTH": "202609", "LANDED_ROWS": 106628, "BRONZE_ROWS": 106627, "DIFFERENCE": -1}]
    run = run_with(bronze_matches_landing=months)
    result = next(r for r in run.results if r.check == "bronze_matches_landing")
    assert result.status == FAIL and result.value == 1 and "202609" in result.detail


def test_unaccounted_and_mismatched_rows_fail():
    run = run_with(staged_rows_accounted=[{"STAGED": 100, "ACCEPTED": 90, "REJECTED": 9}],
                   gold_matches_silver=[{"GOLD_TRIPS": 89, "SILVER_TRIPS": 90}])
    assert status_of(run, "staged_rows_accounted") == FAIL
    assert status_of(run, "gold_matches_silver") == FAIL


def test_an_empty_gold_table_fails():
    counts = [{"TABLE_NAME": name, "ROW_COUNT": 0 if name == "PEAK_HOURS" else 5} for name in monitor.GOLD_TABLES]
    run = run_with(gold_tables_not_empty=counts)
    result = next(r for r in run.results if r.check == "gold_tables_not_empty")
    assert result.status == FAIL and "peak_hours 0" in result.detail


@pytest.mark.parametrize("trips, year_before, expected", [
    (84618, 76000, OK), (30000, 76000, WARN), (200000, 76000, WARN), (500, None, OK)])
def test_volume_against_the_same_month_a_year_earlier(trips, year_before, expected):
    run = run_with(latest_month_volume=[{"MONTH": date(2026, 11, 1), "TRIPS": trips, "YEAR_BEFORE": year_before}])
    assert status_of(run, "latest_month_volume") == expected


@pytest.mark.parametrize("rejected, expected", [(58, OK), (2000, WARN), (5000, FAIL)])
def test_quarantine_share_of_the_newest_month(rejected, expected):
    run = run_with(latest_month_quarantine=[{"MONTH": "202611", "STAGED": 84676, "REJECTED": rejected}])
    assert status_of(run, "latest_month_quarantine") == expected


def test_queries_point_at_the_right_tables():
    cursor = FakeCursor(healthy())
    monitor.run_checks(cursor)
    sql = "\n".join(s for s, _ in cursor.statements)
    for table in ("CITIBIKE_GOLD.DAILY_RIDERSHIP", "CITIBIKE_BRONZE.WEATHER_DAILY_RAW",
                  "CITIBIKE_SILVER.FCT_TRIPS", "CITIBIKE_SILVER.TRIPS_QUARANTINE",
                  "CITIBIKE_LANDING.TRIPDATA_MANIFEST", "current_date()"):
        assert table in sql


# ----------------------------------------------------------------- recording and the command line

def test_record_stores_one_row_per_check():
    cursor = FakeCursor(healthy())
    run = monitor.run_checks(cursor)
    cursor.statements.clear()
    monitor.record(cursor, run)
    assert "CREATE TABLE IF NOT EXISTS CITIBIKE_LANDING.MONITOR_RESULTS" in cursor.statements[0][0]
    inserts = [p for s, p in cursor.statements if s.startswith("INSERT INTO CITIBIKE_LANDING.MONITOR_RESULTS")]
    assert len(inserts) == 8 and all(p[0] == run.run_id for p in inserts)


def fake_connect(answers):
    cursor = FakeCursor(answers)

    @contextmanager
    def connect(query_tag):
        assert query_tag == "citibike:monitor"

        class Connection:
            def cursor(self):
                return cursor

        yield Connection()

    return connect, cursor


def test_command_line_exit_codes_and_summary(capsys):
    connect, cursor = fake_connect(healthy())
    assert monitor_snowflake.main([], connect=connect) == 0
    out = capsys.readouterr().out
    assert "MONITOR SUMMARY" in out and "overall: OK (8 ok, 0 warn, 0 fail)" in out
    assert any(s.startswith("INSERT INTO") for s, _ in cursor.statements)


def test_a_stricter_threshold_forces_a_failure_for_alert_testing(capsys):
    connect, _ = fake_connect(healthy())
    assert monitor_snowflake.main(["--trips-fail-days", "5", "--no-record"], connect=connect) == 1
    assert "FAIL  trips_freshness" in capsys.readouterr().out


def test_warnings_pass_unless_asked_to_fail(capsys):
    answers = healthy()
    answers["trips_freshness"] = [{"NEWEST": date(2026, 10, 31), "DAYS_OLD": 48}]
    connect, cursor = fake_connect(answers)
    assert monitor_snowflake.main(["--no-record"], connect=connect) == 0
    assert monitor_snowflake.main(["--no-record", "--fail-on-warn"], connect=connect) == 2
    assert not any(s.startswith("INSERT INTO") for s, _ in cursor.statements)
