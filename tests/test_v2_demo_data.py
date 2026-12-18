"""Checks for the v2 demo page's data file and the script that builds it."""
from __future__ import annotations

import json
import os

import pytest

import build_v2_demo_data as builder

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V2_JSON = os.path.join(REPO, "site", "data", "v2.json")


@pytest.fixture(scope="module")
def page_data():
    with open(V2_JSON) as handle:
        return json.load(handle)


def test_committed_page_data_adds_up(page_data):
    builder.check(page_data)  # raises SystemExit if anything does not add up
    comp = page_data["comparison"]
    assert comp["identical"] == sum(m["same"] for m in comp["metrics"])
    assert comp["total"] == len(comp["metrics"])
    assert page_data["cost"]["total"] == round(sum(v for _, v in page_data["cost"]["warehouses"]), 4)
    assert page_data["api"]["errors"] == 0


def test_page_and_data_file_exist_together():
    for name in ("v2.html", "v2.js"):
        assert os.path.exists(os.path.join(REPO, "site", name))
    with open(os.path.join(REPO, "site", "v2.js")) as handle:
        assert "data/v2.json" in handle.read()


FP = """09:59:45  ===== ENGINE FINGERPRINT (x) =====
09:59:45  FP|staged_rows|{staged}
09:59:45  FP|accepted_rows|90
09:59:45  FP|rejected_rows|10
09:59:45  FP|rejected_duration_too_short|10
09:59:45  FP|trips_in_2026|90
09:59:45  FP|weather_temperature_sum|{temp}
"""

DBT = """===== DBT RUN SUMMARY (copy this block) =====
steps:          87 (87 ok, 0 warn, 0 failed, 0 skipped)
total elapsed:  {s} s
"""

BENCH = """===== API BENCHMARK (copy this block) =====
data source: {source} (mode auto)
repeat requests per endpoint: 200
endpoint                                          first ms  cache     p50     p95     p99     max  errors
/health                                                2.6      -     0.8     1.4     1.8     2.9       0
/metrics/summary                                    1174.9   MISS     0.9     1.7     2.3     3.6       0
/metrics/daily?start=2026-11-01&end=2026-11-30       934.4   MISS     1.0     1.9     2.6     3.6       0
/metrics/top-stations?limit=10                       866.8   MISS     1.0     1.7     2.4     3.3       0
"""

MONITOR = "run_id: abc123\n" + "".join(f"OK    check_{i}          detail {i}\n" for i in range(8))


def write_runs(folder, staged=100, temp_db="51935.4", temp_sf="52006.9"):
    files = {
        "fp_databricks.txt": FP.format(staged=staged, temp=temp_db),
        "fp_snowflake.txt": FP.format(staged=staged, temp=temp_sf),
        "step4.txt": "noise\n" + DBT.format(s="43.1"),
        "step4_databricks.txt": DBT.format(s="91.0"),
        "phase3_bench_snowflake.txt": BENCH.format(source="snowflake"),
        "phase3_fallback.txt": BENCH.format(source="snapshot"),
        "phase4_monitor_local.txt": MONITOR,
    }
    for name, text in files.items():
        (folder / name).write_text(text)


def test_builder_parses_the_saved_outputs(tmp_path):
    write_runs(tmp_path)
    data = builder.build(str(tmp_path))
    comp = data["comparison"]
    assert (comp["identical"], comp["total"]) == (5, 6)
    assert [m["label"] for m in comp["metrics"] if not m["same"]] == ["Sum of daily mean temperature (°C)"]
    assert data["builds"]["snowflake"]["seconds"] == 43.1 and data["builds"]["databricks"]["seconds"] == 91.0
    assert data["api"]["requests"] == 1600 and data["api"]["snapshot"]["endpoints"][1]["first_ms"] == 1174.9
    assert len(data["monitor"]["checks"]) == 8 and data["monitor"]["run_id"] == "abc123"


def test_builder_refuses_numbers_that_do_not_add_up(tmp_path):
    write_runs(tmp_path, staged=101)          # accepted 90 + rejected 10 != 101
    with pytest.raises(SystemExit):
        builder.build(str(tmp_path))
