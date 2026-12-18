#!/usr/bin/env python3
"""Run the freshness and row-count checks against Snowflake and print a summary.

    python scripts/monitor_snowflake.py                       # default thresholds
    python scripts/monitor_snowflake.py --trips-fail-days 5   # force a failure (to test the alert)
    python scripts/monitor_snowflake.py --no-record           # do not store the results

Exit status: 0 when every check is OK or WARN, 1 when any check FAILs (so Airflow marks the task
failed and sends the alert e-mail), 2 with --fail-on-warn when there are warnings.
Uses the same SNOWFLAKE_* settings as the loader.
"""
from __future__ import annotations

import argparse
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "ingestion"))

from citibike_ingest import monitor  # noqa: E402
from citibike_ingest.snowflake_load import connect_from_env  # noqa: E402


def parse_args(argv=None):
    defaults = monitor.Thresholds()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("trips_warn_days", "trips_fail_days", "weather_warn_days", "weather_fail_days"):
        parser.add_argument("--" + name.replace("_", "-"), type=int, default=getattr(defaults, name))
    parser.add_argument("--no-record", action="store_true", help="do not store the results in Snowflake")
    parser.add_argument("--fail-on-warn", action="store_true", help="exit 2 when any check warns")
    return parser.parse_args(argv)


def exit_code(run: monitor.MonitorRun, fail_on_warn: bool) -> int:
    if run.status == monitor.FAIL:
        return 1
    if run.status == monitor.WARN and fail_on_warn:
        return 2
    return 0


def main(argv=None, connect=connect_from_env) -> int:
    args = parse_args(argv)
    thresholds = monitor.Thresholds(
        trips_warn_days=args.trips_warn_days, trips_fail_days=args.trips_fail_days,
        weather_warn_days=args.weather_warn_days, weather_fail_days=args.weather_fail_days,
    )
    with connect(query_tag="citibike:monitor") as connection:
        cursor = connection.cursor()
        run = monitor.run_checks(cursor, thresholds)
        if not args.no_record:
            monitor.record(cursor, run)
    print("\n".join(monitor.summary_lines(run)))
    return exit_code(run, args.fail_on_warn)


if __name__ == "__main__":
    sys.exit(main())
