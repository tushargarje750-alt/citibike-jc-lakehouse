#!/usr/bin/env python3
"""Load Citi Bike trips and weather into Snowflake bronze.

Run from the repo root after `source scripts/activate.sh`:

    python scripts/load_snowflake.py                 # trips + weather
    python scripts/load_snowflake.py --max-files 2   # only the first 2 new months (a cheap test)
    python scripts/load_snowflake.py --only trips    # or --only weather

Running it again loads only months that are new or were republished. It prints a
summary block at the end and exits with status 1 if anything failed or if bronze
does not match the row counts taken at landing.
"""
from __future__ import annotations

import argparse
import os
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "ingestion"))

from citibike_ingest import snowflake_load as sl  # noqa: E402

DEFAULT_LANDING = os.path.join(REPO_ROOT, "data", "snowflake_landing")


def summary_lines(trips, totals, weather_result, seconds_total) -> list[str]:
    mb = lambda b: f"{(b or 0) / 1_000_000:,.1f} MB"  # noqa: E731
    lines = ["===== SNOWFLAKE LOAD SUMMARY (copy this block) ====="]
    if trips is not None:
        mismatched = trips.months_mismatched
        lines += [
            f"run_id:                      {trips.run_id}",
            f"JC files in bucket:          {trips.files_in_bucket}",
            f"already loaded (skipped):    {trips.already_loaded}",
            f"loaded this run:             {trips.loaded}",
            f"failed this run:             {len(trips.failures)}",
            f"rows loaded this run:        {trips.rows_loaded:,}",
            f"zip / csv size this run:     {mb(trips.zip_bytes)} / {mb(trips.csv_bytes)}",
            f"download / upload / COPY:    {trips.seconds_download} s / {trips.seconds_upload} s / {trips.seconds_copy} s",
            "----- bronze totals -----",
            f"months in bronze:            {totals['months']} ({totals['first_month']}..{totals['last_month']})",
            f"rows in bronze:              {int(totals['rows_total'] or 0):,}",
            f"rows counted at landing:     {sum(int(r['landed_rows'] or 0) for r in trips.reconciliation):,}",
            f"months with a row mismatch:  {len(mismatched)} of {len(trips.reconciliation)}",
            f"rows with blank ride_id:     {int(totals['blank_ride_id'] or 0):,}",
        ]
        for key, error in trips.failures:
            lines.append(f"FAILED {key}: {error}")
        for row in mismatched:
            lines.append(f"MISMATCH {row['month']}: landed {row['landed_rows']}, bronze {row['bronze_rows']}")
    if weather_result is not None:
        lines += [
            "----- weather -----",
            f"years fetched this run:      {weather_result.years_fetched}",
            f"weather rows in bronze:      {weather_result.rows:,} ({weather_result.first_day}..{weather_result.last_day})",
            f"weather failures:            {len(weather_result.failures)}",
            f"weather duration:            {weather_result.seconds} s",
        ]
    lines.append(f"total duration:              {seconds_total} s")
    lines.append("=====================================================")
    return lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", choices=["trips", "weather"], help="load just one of the two")
    parser.add_argument("--max-files", type=int, default=0, help="at most this many new months (0 = all)")
    parser.add_argument("--min-month", default=sl.FIRST_CURRENT_MONTH, help="first month to load (yyyymm)")
    parser.add_argument("--landing-dir", default=DEFAULT_LANDING, help="local folder for downloads")
    parser.add_argument("--keep-csv", action="store_true", help="keep the extracted CSVs after loading")
    args = parser.parse_args(argv)

    started = time.time()
    trips = totals = weather_result = None
    with sl.connect_from_env() as connection:
        cursor = connection.cursor()
        if args.only in (None, "trips"):
            trips = sl.load_trips(cursor, args.landing_dir, args.min_month, args.max_files, args.keep_csv)
            totals = sl.bronze_totals(cursor)
        if args.only in (None, "weather"):
            weather_result = sl.load_weather(cursor, args.landing_dir)

    print("\n".join(summary_lines(trips, totals, weather_result, round(time.time() - started, 1))))

    failed = bool(
        (trips and (trips.failures or trips.months_mismatched))
        or (weather_result and weather_result.failures)
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
