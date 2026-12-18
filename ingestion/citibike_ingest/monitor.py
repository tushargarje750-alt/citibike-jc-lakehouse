"""Data freshness and row-count checks for the Snowflake side (v2 Phase 4).

Each check runs one query and gives OK, WARN or FAIL:

    trips_freshness         days since the newest trip day in gold      warn > 45, fail > 62
    weather_freshness       days since the newest weather day in bronze  warn > 10, fail > 21
    bronze_matches_landing  months whose bronze rows differ from the rows counted at download   fail > 0
    staged_rows_accounted   staged rows - accepted - quarantined                                fail != 0
    gold_matches_silver     trips in daily_ridership - rows in fct_trips                        fail != 0
    gold_tables_not_empty   gold tables with no rows                                            fail > 0
    latest_month_volume     newest month's trips / the same month a year earlier   warn < 0.5 or > 2.0
    latest_month_quarantine share of the newest month's rows set aside             warn > 2%, fail > 5%

Citi Bike publishes a month's file early in the next month, so up to about 40 days without new
trips is normal; weather is refreshed on every pipeline run, so stale weather also means the
pipeline has stopped running. Every run is stored in CITIBIKE_LANDING.MONITOR_RESULTS.
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from typing import Callable, Optional

from .snowflake_load import BRONZE_SCHEMA, LANDING_SCHEMA, reconciliation_sql, _rows

SILVER = "CITIBIKE_SILVER"
GOLD = "CITIBIKE_GOLD"
RESULTS_TABLE = f"{LANDING_SCHEMA}.MONITOR_RESULTS"
GOLD_TABLES = ["DAILY_RIDERSHIP", "TOP_STATIONS", "PEAK_HOURS", "MEMBER_VS_CASUAL",
               "WEATHER_IMPACT", "TRIP_DURATION_STATS"]

OK, WARN, FAIL = "OK", "WARN", "FAIL"


@dataclass
class Thresholds:
    trips_warn_days: int = 45
    trips_fail_days: int = 62
    weather_warn_days: int = 10
    weather_fail_days: int = 21
    volume_low_ratio: float = 0.5
    volume_high_ratio: float = 2.0
    quarantine_warn_share: float = 0.02
    quarantine_fail_share: float = 0.05


@dataclass
class CheckResult:
    check: str
    status: str
    value: Optional[float]
    detail: str


@dataclass
class MonitorRun:
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    results: list[CheckResult] = field(default_factory=list)

    @property
    def status(self) -> str:
        statuses = {r.status for r in self.results}
        return FAIL if FAIL in statuses else WARN if WARN in statuses else OK

    def count(self, status: str) -> int:
        return sum(r.status == status for r in self.results)


# --------------------------------------------------------------------------- evaluation (pure)

def by_age(name: str, days: Optional[int], newest, warn: int, fail: int, what: str) -> CheckResult:
    if days is None:
        return CheckResult(name, FAIL, None, f"no {what} found")
    status = FAIL if days > fail else WARN if days > warn else OK
    return CheckResult(name, status, days, f"newest {what} {newest} is {days} days old (warn > {warn}, fail > {fail})")


def must_be_zero(name: str, value: int, detail: str) -> CheckResult:
    return CheckResult(name, OK if value == 0 else FAIL, value, detail)


def volume(month, trips: Optional[int], year_before: Optional[int], t: Thresholds) -> CheckResult:
    name = "latest_month_volume"
    if trips is None:
        return CheckResult(name, FAIL, None, "no months in daily_ridership")
    if not year_before:
        return CheckResult(name, OK, None, f"{month}: {trips:,} trips; no month a year earlier to compare")
    ratio = trips / year_before
    status = WARN if ratio < t.volume_low_ratio or ratio > t.volume_high_ratio else OK
    return CheckResult(name, status, round(ratio, 3),
                       f"{month}: {trips:,} trips vs {year_before:,} a year earlier (ratio {ratio:.2f}; "
                       f"warn below {t.volume_low_ratio} or above {t.volume_high_ratio})")


def quarantine(month, staged: Optional[int], rejected: Optional[int], t: Thresholds) -> CheckResult:
    name = "latest_month_quarantine"
    if not staged:
        return CheckResult(name, FAIL, None, "no staged rows for the newest month")
    share = (rejected or 0) / staged
    status = FAIL if share > t.quarantine_fail_share else WARN if share > t.quarantine_warn_share else OK
    return CheckResult(name, status, round(share, 4),
                       f"{month}: {rejected or 0:,} of {staged:,} rows set aside ({share:.2%}; "
                       f"warn > {t.quarantine_warn_share:.0%}, fail > {t.quarantine_fail_share:.0%})")


# --------------------------------------------------------------------------- queries

def one(cursor, sql: str) -> dict:
    cursor.execute(sql)
    rows = _rows(cursor)
    return rows[0] if rows else {}


def run_checks(cursor, t: Thresholds = Thresholds()) -> MonitorRun:
    run = MonitorRun()
    add = run.results.append

    row = one(cursor, f"""-- check: trips_freshness
        select max(ride_date) as newest, datediff(day, max(ride_date), current_date()) as days_old
        from {GOLD}.DAILY_RIDERSHIP""")
    add(by_age("trips_freshness", row.get("days_old"), row.get("newest"),
               t.trips_warn_days, t.trips_fail_days, "trip day"))

    row = one(cursor, f"""-- check: weather_freshness
        select max(try_to_date(date)) as newest,
               datediff(day, max(try_to_date(date)), current_date()) as days_old
        from {BRONZE_SCHEMA}.WEATHER_DAILY_RAW""")
    add(by_age("weather_freshness", row.get("days_old"), row.get("newest"),
               t.weather_warn_days, t.weather_fail_days, "weather day"))

    cursor.execute("-- check: bronze_matches_landing\n" + reconciliation_sql("000000"))
    months = _rows(cursor)
    bad = [r["month"] for r in months if (r.get("difference") or 0) != 0]
    add(must_be_zero("bronze_matches_landing", len(bad),
                     f"{len(months)} months compared; differing: {', '.join(bad) or 'none'}"))

    row = one(cursor, f"""-- check: staged_rows_accounted
        select (select count(*) from {SILVER}.STG_CITIBIKE__TRIPS) as staged,
               (select count(*) from {SILVER}.FCT_TRIPS) as accepted,
               (select count(*) from {SILVER}.TRIPS_QUARANTINE) as rejected""")
    staged, accepted, rejected = (int(row.get(k) or 0) for k in ("staged", "accepted", "rejected"))
    add(must_be_zero("staged_rows_accounted", staged - accepted - rejected,
                     f"staged {staged:,} = accepted {accepted:,} + quarantined {rejected:,}"
                     f" + unaccounted {staged - accepted - rejected:,}"))

    row = one(cursor, f"""-- check: gold_matches_silver
        select (select sum(trips) from {GOLD}.DAILY_RIDERSHIP) as gold_trips,
               (select count(*) from {SILVER}.FCT_TRIPS) as silver_trips""")
    gold, silver = int(row.get("gold_trips") or 0), int(row.get("silver_trips") or 0)
    add(must_be_zero("gold_matches_silver", gold - silver,
                     f"daily_ridership {gold:,} trips vs fct_trips {silver:,} rows"))

    cursor.execute("-- check: gold_tables_not_empty\n" + " union all ".join(
        f"select '{name}' as table_name, count(*) as row_count from {GOLD}.{name}" for name in GOLD_TABLES))
    counts = {r["table_name"]: int(r["row_count"]) for r in _rows(cursor)}
    empty = [name for name in GOLD_TABLES if counts.get(name, 0) == 0]
    add(must_be_zero("gold_tables_not_empty", len(empty),
                     ", ".join(f"{name.lower()} {counts.get(name, 0):,}" for name in GOLD_TABLES)))

    row = one(cursor, f"""-- check: latest_month_volume
        with months as (
            select date_trunc('month', ride_date) as month, sum(trips) as trips
            from {GOLD}.DAILY_RIDERSHIP group by 1
        )
        select latest.month as month, latest.trips as trips, earlier.trips as year_before
        from months latest
        left join months earlier on earlier.month = dateadd(year, -1, latest.month)
        where latest.month = (select max(month) from months)""")
    add(volume(row.get("month"), row.get("trips"), row.get("year_before"), t))

    row = one(cursor, f"""-- check: latest_month_quarantine
        with newest as (select max(_source_month) as month from {SILVER}.STG_CITIBIKE__TRIPS)
        select newest.month as month,
               (select count(*) from {SILVER}.STG_CITIBIKE__TRIPS s where s._source_month = newest.month) as staged,
               (select count(*) from {SILVER}.TRIPS_QUARANTINE q where q._source_month = newest.month) as rejected
        from newest""")
    add(quarantine(row.get("month"), row.get("staged"), row.get("rejected"), t))
    return run


RESULTS_DDL = f"""
CREATE TABLE IF NOT EXISTS {RESULTS_TABLE} (
    run_id      VARCHAR,
    checked_at  TIMESTAMP_NTZ,
    check_name  VARCHAR,
    status      VARCHAR,
    value       FLOAT,
    detail      VARCHAR
) COMMENT = 'One row per monitor check per run (scripts/monitor_snowflake.py)'
""".strip()


def record(cursor, run: MonitorRun) -> None:
    """Keep every run's results, so freshness and volumes can be followed over time."""
    cursor.execute(RESULTS_DDL)
    for r in run.results:  # eight small rows; one statement each keeps SYSDATE() simple
        cursor.execute(
            f"INSERT INTO {RESULTS_TABLE} (run_id, checked_at, check_name, status, value, detail) "
            "SELECT %s, SYSDATE(), %s, %s, %s, %s",
            (run.run_id, r.check, r.status, r.value, r.detail),
        )


def summary_lines(run: MonitorRun) -> list[str]:
    lines = [f"===== MONITOR SUMMARY (copy this block) =====", f"run_id: {run.run_id}"]
    for r in run.results:
        lines.append(f"{r.status:<5} {r.check:<24} {r.detail}")
    lines.append(f"overall: {run.status} ({run.count(OK)} ok, {run.count(WARN)} warn, {run.count(FAIL)} fail)")
    lines.append("==============================================")
    return lines


def as_dicts(run: MonitorRun) -> list[dict]:
    return [asdict(r) for r in run.results]
