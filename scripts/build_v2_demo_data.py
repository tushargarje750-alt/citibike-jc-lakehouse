#!/usr/bin/env python3
"""Build site/data/v2.json, the data behind the demo site's v2 page.

    python scripts/build_v2_demo_data.py            # reads the run outputs saved in data/

Most numbers are parsed from the outputs saved while v2 was built (all in the git-ignored data/
folder): the engine fingerprints, the two dbt build summaries, the API benchmarks and a monitor
run. A few come from runs whose output was not saved to a file (the Snowflake load, the Airflow
task times, the credit totals); those are in RECORDED below, copied from docs/metrics_log.md.
The script stops with an error if a number it parses does not add up.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

RECORDED = {
    "recorded_on": "2026-12-17 to 2026-12-18",
    "load": {"rows": 5511121, "months": 70, "first_month": "2021-02", "last_month": "2026-11",
             "mismatched_months": 0, "copy_seconds": 9.0, "rerun_seconds": 7.5, "csv_mb": 1150.0},
    "airflow": {"tasks": [["load_bronze", 16.4], ["dbt_run", 33.1], ["dbt_test", 16.3]],
                "run_seconds": 67, "monitor_seconds": 12, "retries": 2, "retry_minutes": 5,
                "time_limits_minutes": {"load_bronze": 30, "dbt_run": 20, "dbt_test": 15, "monitor": 10},
                "run_limit_minutes": 60},
    "alerts": ["A DAG that fails on purpose: e-mail received",
               "The monitor forced to fail (trip freshness limit 5 days): e-mail received"],
    "credits": {"period": "2026-12-09 to 2026-12-18",
                "warehouses": [["CITIBIKE_WH", 0.4742],
                               ["COMPUTE_WH", 0.2568],
                               ["Cloud services", 0.0023]],
                "usd_per_credit": 2.0},
    "tests": {"python_unit": 111, "api": 26, "airflow_dag": 13},
    "api_sample": {"days": 2127, "first_day": "2021-02-01", "last_day": "2026-11-30",
                   "total_trips": 5443601, "member_share": 0.7218, "electric_share": 0.4339,
                   "avg_trips_per_day": 2559.3, "busiest_day": {"ride_date": "2026-09-12", "trips": 4815}},
}

FP_LABELS = {
    "staged_rows": "Rows in bronze", "accepted_rows": "Trips accepted", "rejected_rows": "Rows set aside",
    "distinct_ride_ids": "Distinct ride ids", "distinct_start_stations": "Start stations",
    "total_duration_seconds": "Total trip seconds", "min_duration_seconds": "Shortest trip (s)",
    "max_duration_seconds": "Longest trip (s)", "sum_started_hour": "Sum of start hours",
    "sum_day_of_week": "Sum of weekdays", "weekend_trips": "Weekend trips", "monday_trips": "Monday trips",
    "sunday_trips": "Sunday trips", "member_trips": "Member trips", "casual_trips": "Casual trips",
    "electric_trips": "Electric-bike trips", "round_trips": "Round trips",
    "trips_without_end_station": "Trips without end station", "trips_without_weather": "Trips without weather",
    "weather_days": "Weather days", "weather_wet_days": "Wet days", "weather_precipitation_mm": "Precipitation (mm)",
    "weather_temperature_sum": "Sum of daily mean temperature (°C)",
    "approx_median_seconds": "Median trip (s)", "approx_p90_seconds": "90th percentile trip (s)",
}


def fingerprint(path: str) -> dict:
    values = {}
    with open(path) as handle:
        for line in handle:
            match = re.search(r"FP\|([a-z0-9_]+)\|(\S+)", line)
            if match:
                values[match.group(1)] = match.group(2)
    if not values:
        raise SystemExit(f"No FP| lines in {path}")
    return values


def label(key: str) -> str:
    if key in FP_LABELS:
        return FP_LABELS[key]
    if key.startswith("rejected_"):
        return "Set aside: " + key[len("rejected_"):].replace("_", " ")
    if key.startswith("trips_in_"):
        return "Trips in " + key[len("trips_in_"):]
    return key.replace("_", " ")


def number(text: str):
    return float(text) if "." in text else int(text)


def dbt_summary(path: str) -> dict:
    text = open(path, errors="replace").read()
    for block in text.split("===== DBT RUN SUMMARY")[1:]:
        steps = re.search(r"steps:\s+(\d+) \((\d+) ok, (\d+) warn, (\d+) failed", block)
        elapsed = re.search(r"total elapsed:\s+([\d.]+) s", block)
        if steps and elapsed and int(steps.group(1)) == 87:
            return {"steps": 87, "ok": int(steps.group(2)), "warn": int(steps.group(3)),
                    "failed": int(steps.group(4)), "seconds": float(elapsed.group(1))}
    raise SystemExit(f"No 87-step dbt run summary in {path}")


def benchmark(path: str) -> dict:
    text = open(path).read()
    source = re.search(r"data source: (\w+)", text).group(1)
    rows = []
    for match in re.finditer(r"^(/\S+)\s+([\d.]+)\s+(\S+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+(\d+)$",
                             text, re.M):
        path_, first, cache, p50, p95, p99, mx, errors = match.groups()
        rows.append({"endpoint": path_, "first_ms": float(first), "p50_ms": float(p50), "p95_ms": float(p95),
                     "p99_ms": float(p99), "max_ms": float(mx), "errors": int(errors)})
    requests = int(re.search(r"repeat requests per endpoint: (\d+)", text).group(1))
    return {"source": source, "requests_per_endpoint": requests, "endpoints": rows}


def monitor_run(path: str) -> dict:
    text = open(path).read()
    checks = [{"status": s, "check": c, "detail": d.strip()}
              for s, c, d in re.findall(r"^(OK|WARN|FAIL)\s+(\w+)\s+(.+)$", text, re.M)]
    run_id = re.search(r"run_id: (\w+)", text).group(1)
    return {"run_id": run_id, "checks": checks}


def build(folder: str) -> dict:
    databricks = fingerprint(os.path.join(folder, "fp_databricks.txt"))
    snowflake = fingerprint(os.path.join(folder, "fp_snowflake.txt"))
    if set(databricks) != set(snowflake):
        raise SystemExit("The two fingerprints do not have the same checks")
    metrics = [{"key": key, "label": label(key), "databricks": number(databricks[key]),
                "snowflake": number(snowflake[key]), "same": databricks[key] == snowflake[key]}
               for key in sorted(databricks)]

    builds = {"snowflake": dbt_summary(os.path.join(folder, "step4.txt")),
              "databricks": dbt_summary(os.path.join(folder, "step4_databricks.txt"))}
    api = {"snowflake": benchmark(os.path.join(folder, "phase3_bench_snowflake.txt")),
           "snapshot": benchmark(os.path.join(folder, "phase3_fallback.txt"))}
    monitor = monitor_run(os.path.join(folder, "phase4_monitor_local.txt"))

    credits = RECORDED["credits"]
    total_credits = round(sum(v for _, v in credits["warehouses"]), 4)
    api_requests = sum(b["requests_per_endpoint"] * len(b["endpoints"]) for b in api.values())
    api_errors = sum(r["errors"] for b in api.values() for r in b["endpoints"])

    data = {
        "built_on": datetime.now(timezone.utc).date().isoformat(),
        "recorded_on": RECORDED["recorded_on"],
        "comparison": {"months": "2021-02 to 2026-10", "metrics": metrics,
                       "identical": sum(m["same"] for m in metrics), "total": len(metrics)},
        "builds": builds,
        "load": RECORDED["load"],
        "airflow": RECORDED["airflow"],
        "alerts": RECORDED["alerts"],
        "monitor": monitor,
        "api": {**api, "requests": api_requests, "errors": api_errors, "sample": RECORDED["api_sample"]},
        "cost": {**credits, "total": total_credits, "usd": round(total_credits * credits["usd_per_credit"], 2)},
        "tests": RECORDED["tests"],
    }
    check(data)
    return data


def check(data: dict) -> None:
    """Stop if the numbers do not add up."""
    comp = data["comparison"]
    by_key = {m["key"]: m for m in comp["metrics"]}
    for engine in ("databricks", "snowflake"):
        staged = by_key["staged_rows"][engine]
        if by_key["accepted_rows"][engine] + by_key["rejected_rows"][engine] != staged:
            raise SystemExit(f"{engine}: accepted + rejected != staged")
    for engine, build_ in data["builds"].items():
        if build_["ok"] != 87 or build_["failed"] != 0:
            raise SystemExit(f"{engine} dbt build was not 87 of 87")
    if len(data["monitor"]["checks"]) != 8:
        raise SystemExit("Expected 8 monitor checks")
    for source, bench in data["api"].items():
        if isinstance(bench, dict) and "endpoints" in bench and len(bench["endpoints"]) != 4:
            raise SystemExit(f"Expected 4 endpoints in the {source} benchmark")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", default=os.path.join(REPO_ROOT, "data"), help="folder with the saved outputs")
    parser.add_argument("--out", default=os.path.join(REPO_ROOT, "site", "data", "v2.json"))
    args = parser.parse_args(argv)
    data = build(args.runs)
    with open(args.out, "w") as handle:
        json.dump(data, handle, indent=1)
        handle.write("\n")
    c = data["comparison"]
    print(f"wrote {args.out}: {c['identical']} of {c['total']} comparison metrics identical, "
          f"{data['api']['requests']} API requests, {data['cost']['total']} credits")
    return 0


if __name__ == "__main__":
    sys.exit(main())
