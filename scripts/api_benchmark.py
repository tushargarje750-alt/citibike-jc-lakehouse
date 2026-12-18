#!/usr/bin/env python3
"""Measure the metrics API's response times. Standard library only.

    python3 scripts/api_benchmark.py                       # http://localhost:8000, 200 requests per endpoint
    python3 scripts/api_benchmark.py --requests 500 --base-url http://localhost:8001

For each endpoint, the first request is timed on its own (a cache miss: the API asks its data
source), then N repeat requests (answered from the API's cache). Prints a summary block.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.request

ENDPOINTS = [
    "/health",
    "/metrics/summary",
    "/metrics/daily?start=2026-11-01&end=2026-11-30",
    "/metrics/top-stations?limit=10",
]


def fetch(url: str) -> tuple[float, int, dict, dict]:
    started = time.perf_counter()
    with urllib.request.urlopen(url, timeout=60) as response:
        body = json.loads(response.read())
        status, headers = response.status, {k.lower(): v for k, v in response.headers.items()}
    return (time.perf_counter() - started) * 1000, status, headers, body


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1))))]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--requests", type=int, default=200)
    args = parser.parse_args(argv)

    _, _, _, health = fetch(args.base_url + "/health")
    lines = ["===== API BENCHMARK (copy this block) =====",
             f"data source: {health.get('source')} (mode {health.get('mode')})",
             f"repeat requests per endpoint: {args.requests}",
             f"{'endpoint':<48}{'first ms':>10}{'cache':>7}{'p50':>8}{'p95':>8}{'p99':>8}{'max':>8}{'errors':>8}"]
    failed = 0
    for path in ENDPOINTS:
        first_ms, status, headers, _ = fetch(args.base_url + path)
        timings, errors = [], 0 if status == 200 else 1
        for _ in range(args.requests):
            try:
                ms, status, _, _ = fetch(args.base_url + path)
                timings.append(ms)
                errors += status != 200
            except Exception:
                errors += 1
        failed += errors
        lines.append(f"{path:<48}{first_ms:>10.1f}{headers.get('x-cache', '-'):>7}"
                     f"{statistics.median(timings):>8.1f}{percentile(timings, 0.95):>8.1f}"
                     f"{percentile(timings, 0.99):>8.1f}{max(timings):>8.1f}{errors:>8}")
    lines.append("(times in milliseconds, measured by this script, including the network hop to the container)")
    lines.append("===========================================")
    print("\n".join(lines))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
