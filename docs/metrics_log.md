# Metrics log

Every number here was copied from real terminal, notebook or Databricks output on the date
shown. Nothing is estimated. Where a number was not captured, the log says so.

## Phase 0 — setup (2026-11-14)

### Environment

| Item | Value | Source |
|---|---|---|
| Databricks edition | Free Edition, serverless only | workspace |
| SQL warehouse | Serverless Starter Warehouse, 2X-Small | `databricks warehouses list` |
| Catalog | `workspace` | `databricks catalogs list` |
| Databricks CLI | 1.26.0 | `databricks -v` |
| Python | 3.12.16 | Homebrew install log |
| dbt Core | 1.12.6 | `dbt --version` |
| dbt-databricks adapter | 1.13.0 | `dbt --version` |
| `dbt debug` | All checks passed (2026-11-14, 23:40 ET) | `dbt debug` |

### Outbound network test from Databricks serverless compute

Run in a notebook before LinkedIn verification.

| Target | Result |
|---|---|
| `s3.amazonaws.com/tripdata` (Citi Bike zip) | HTTP 200, zip header `PK` |
| `archive-api.open-meteo.com` (weather JSON) | HTTP 200, JSON |
| `pypi.org` (control) | HTTP 200 |

### Source inventory (public bucket listing)

To be re-verified by the landing notebook in Phase 1.

| Item | Value |
|---|---|
| Files with the `JC-` prefix | 134 |
| First month | 2015-09 (`JC-201509-citibike-tripdata.csv.zip`) |
| Latest month | 2026-10 (`JC-202610-citibike-tripdata.zip`) |
| Missing months between first and latest | 0 |
| File names that break the usual pattern | 6 |
| — space instead of hyphen | 1 (`JC-201708 citibike-tripdata.csv.zip`) |
| — misspelled "citbike" | 1 (`JC-202207-citbike-tripdata.csv.zip`) |
| — `.zip` without `.csv` | 4 (2025-10, 2026-01, 2026-04, 2026-10) |

## Phase 1 — landing and data discovery (2026-11-15)

### Trip files (notebook 01, run summary)

| Item | Value |
|---|---|
| JC files found in the bucket | 134 |
| Files landed / failed | 134 / 0 |
| Months covered | 2015-09 to 2026-10, 0 missing |
| Data rows landed | 7,129,105 |
| Zip size / extracted CSV size | 223.4 MB / 1,441.0 MB |
| File names that break the usual pattern | 6 (matches the Phase 0 inventory) |
| Immediate second run | 0 files landed, 134 skipped, 0.1 s |
| First-run duration | 98 s from the first to the last file (read from the manifest in Phase 2) |

### Data discovery: two incompatible file formats

| Format | Months | Range | Rows | Columns |
|---|---|---|---|---|
| legacy (`tripduration`, `usertype`, `birth year`, …) | 65 | 2015-09 to 2021-01 | 1,702,660 | 15 |
| current (`ride_id`, `member_casual`, …) | 69 | 2021-02 to 2026-10 | 5,426,445 | 13 |

- The format switches in **February 2021**.
- 3 distinct header variants in total: 2 spellings of the legacy header
  (`tripduration` and `Trip Duration` style) and 1 current header.

### Weather (notebook 02, run summary)

| Item | Value |
|---|---|
| Year files landed | 12 (2015 to 2026) |
| Days covered | 4,088 (2015-09-01 to 2026-11-09) |
| Days without a temperature value | 0 |
| Daily variables | 10 |
| Size | 249.8 kB |
| First-run duration | 87.3 s |

### Code quality

| Item | Value | Source |
|---|---|---|
| Unit tests passing (Phase 1 code) | 33 of 33 | `pytest` on the Mac |

## Phase 2 — bronze (Delta Lake) (2026-11-15)

### Trips: Auto Loader into `citibike_bronze.trips_raw` (notebook 03, run summary)

| Item | Value |
|---|---|
| Rows loaded, first run | 5,426,445 |
| Files loaded | 69 (2021-02 to 2026-10) |
| First-load duration | 25.3 s |
| Rows counted at landing vs rows in bronze | 5,426,445 vs 5,426,445 |
| Months where the two counts differ | 0 of 69 |
| Rows with rescued (unexpected) data | 0 |
| Rows with a blank ride_id | 0 |
| Rows added on a repeat run | 0. Not read from a second manual run; the scheduled job re-ran this load in Phase 5 and its reconciliation check, which fails on any extra or missing row, passed |

### Landing first run, measured from the manifest

| Item | Value |
|---|---|
| Files landed in the first run | 134 |
| Time from first to last file | 98 s |

### Weather: `citibike_bronze.weather_daily_raw` (notebook 04, run summary)

| Item | Value |
|---|---|
| Rows written | 4,088 (2015-09-01 to 2026-11-09), all distinct days |
| Days without temperature / precipitation | 0 / 0 |
| Coldest / warmest value | -20.5 °C / 40.7 °C |
| Days with precipitation / snowfall | 2,124 / 256 |
| Duration | 14.1 s |

### Code quality

| Item | Value | Source |
|---|---|---|
| Unit tests in the suite | 37 | `pytest` |
| Unit tests passing on the Mac | Not captured at this point (37 in the suite); the full suite passed with 53 of 53 in Phase 8 | `pytest` on the Mac |

## Phase 3 — silver (dbt) (2026-11-15)

### Build (`dbt build`, first full run)

| Item | Value |
|---|---|
| Models built | 7 (2 views, 4 tables, 1 incremental) |
| Tests run | 39 data tests + 1 unit test |
| Result | PASS=47, WARN=0, ERROR=0 |
| Duration | 34.52 s |

### Data quality (`dbt run-operation silver_summary`)

| Item | Value |
|---|---|
| Bronze rows staged | 5,426,445 |
| Accepted into `fct_trips` | 5,358,983 (98.76%) |
| Rejected into `trips_quarantine` | 67,462 (1.24%) |
| Rows unaccounted for | 0 |

| Rejection reason | Rows |
|---|---|
| Trip shorter than 60 seconds | 61,579 |
| Trip longer than 24 hours | 5,408 |
| End time not after start time | 234 |
| No start station | 201 |
| Duplicate ride_id | 40 |
| Missing ride_id, unreadable time, invalid rider type, start outside area | 0 each |

### What is in silver

| Item | Value |
|---|---|
| Trip days covered | 2021-02-01 to 2026-10-31 |
| Member / casual trips | 3,864,146 (72.1%) / 1,494,837 (27.9%) |
| Classic / electric / docked bike trips | 2,912,142 / 2,306,592 / 140,249 |
| Trips with no end station (kept, flagged) | 16,695 |
| Trips without a matching weather day | 0 |
| Median trip length | 6.6 minutes |
| Stations in `dim_stations` | 979 (86 Jersey City, 39 Hoboken, 854 outside) |

## Phase 4 — gold (dbt) and docs (2026-11-15)

### Build (`dbt build`, silver incremental + gold)

| Item | Value |
|---|---|
| Models in the project | 13 (7 silver, 6 gold) |
| Tests run | 73 data tests + 1 unit test |
| Result | PASS=87, WARN=0, ERROR=0 |
| Duration | Not captured for the laptop run; the same build took 121.8 s as a job task in Phase 5 (includes installing dbt) |

### Gold tables (`dbt run-operation gold_summary`)

| Table | Rows | Grain |
|---|---|---|
| `daily_ridership` | 2,097 | day |
| `top_stations` | 979 | station |
| `peak_hours` | 336 | weekday x hour x rider type |
| `member_vs_casual` | 138 | month x rider type |
| `weather_impact` | 20 | temperature band x wet/dry x weekend/weekday |
| `trip_duration_stats` | 28 | year x rider type x bike type |

### Headline analytics

| Item | Value |
|---|---|
| Total accepted trips | 5,358,983 (2021-02-01 to 2026-10-31) |
| Average trips per day | 2,556 |
| Busiest day | 2026-09-12, 4,815 trips |
| Member share / electric-bike share | 72.1% / 43.0% |
| Busiest hour, weekdays / weekends | 17:00 / 12:00 |
| Median trip, members / casual riders | 5.9 min / 9.3 min |
| Weekend share of trips, members / casual riders | 23.1% / 36.0% |
| Calendar days in the period with no trips at all | 2 of 2,099 |

| Year | Trips | Per day |
|---|---|---|
| 2021 (from February) | 618,101 | 1,856 |
| 2022 | 874,991 | 2,397 |
| 2023 | 965,200 | 2,644 |
| 2024 | 1,044,742 | 2,854 |
| 2025 | 1,002,341 | 2,746 |
| 2026 (to October) | 853,608 | 2,817 |

| Top start stations | Trips started |
|---|---|
| 1. Grove St PATH (Jersey City) | 175,616 |
| 2. Hoboken Terminal - River St & Hudson Pl (Hoboken) | 164,190 |
| 3. Hoboken Terminal - Hudson St & Hudson Pl (Hoboken) | 146,566 |
| 4. South Waterfront Walkway - Sinatra Dr & 1 St (Hoboken) | 145,388 |
| 5. Hamilton Park (Jersey City) | 121,934 |

| Area | Stations | Trips started | Trips ended |
|---|---|---|---|
| Jersey City | 86 | 2,987,874 | 2,957,511 |
| Hoboken | 39 | 2,370,625 | 2,372,613 |
| Outside JC/Hoboken | 854 | 484 | 12,164 |

### Weather impact (ridership index: 1.0 = a normal day for that month)

| Group | Days | Index |
|---|---|---|
| Dry days | 1,363 | 1.07 |
| Wet days (1 mm or more) | 736 | 0.87 |
| Dry and freezing | 163 | 0.88 |
| Dry and cold | 398 | 1.093 |
| Dry and mild | 409 | 1.113 |
| Dry and warm | 342 | 1.088 |
| Dry and hot | 51 | 1.042 |

## Phase 5 — orchestration (Databricks Job defined in Terraform) (2026-11-15)

### Infrastructure as code (`terraform apply`)

| Item | Value |
|---|---|
| Terraform resources created | 1 (the job), 0 changed, 0 destroyed |
| Databricks provider version | 1.142.0 |
| Job tasks | 5 (2 landing, 2 bronze, 1 dbt build), all on serverless compute |
| Schedule | Mondays 06:00 America/New_York |
| Code source | GitHub `main`, checked out on every run |

### First job run, triggered manually (`python scripts/job_run_summary.py`)

| Item | Value |
|---|---|
| Result | SUCCESS, 5 of 5 tasks |
| Total duration | 201.0 s (3 min 21 s) |

| Task | Result | Duration |
|---|---|---|
| `land_tripdata` | SUCCESS | 43.3 s |
| `land_weather` | SUCCESS | 33.5 s |
| `bronze_trips` | SUCCESS | 34.6 s |
| `bronze_weather` | SUCCESS | 16.6 s |
| `dbt_build` (13 models, 73 data tests, 1 unit test) | SUCCESS | 121.8 s |

Nothing new had been published, so this run measured the steady state: no files
landed, no rows added to bronze, silver processed incrementally, gold rebuilt.

## Phase 6 — CI (GitHub Actions) (2026-11-15)

### First CI run on GitHub (`gh run list`)

| Workflow | Result | Duration |
|---|---|---|
| CI (unit tests, Terraform fmt + validate, dbt build) | success | 2 min 18 s |
| Publish dbt docs (GitHub Pages) | success | 1 min 14 s |

### dbt build inside CI (`scripts/dbt_run_summary.py` on the CI artifact)

| Item | Value |
|---|---|
| Data used | one month of bronze (2026-10), built into `ci_` schemas |
| Steps | 87 (87 ok, 0 warn, 0 failed, 0 skipped) |
| Models / data tests / unit tests | 13 / 73 / 1, all passing |
| dbt elapsed time | 71.1 s |
| Slowest model | `fct_trips`, 24.1 s |

### Other

| Item | Value |
|---|---|
| Python unit tests run in CI | 46 |
| dbt docs site | live at https://tushargarje750-alt.github.io/citibike-jc-lakehouse/ |

## Phase 7 — dashboard (AI/BI dashboard defined in Terraform) (2026-11-15)

| Item | Value | Source |
|---|---|---|
| Dashboard content | 4 KPI tiles + 6 charts, 7 datasets, all reading gold tables | `dashboards/citibike_ridership.lvdash.json` |
| Terraform apply | 2 added (workspace folder, dashboard), 1 changed in place (the job), 0 destroyed | `terraform apply` |
| Cause of the job "change" | task order only (Terraform listed tasks in a different order than Databricks returns them); fixed by declaring tasks alphabetically | `terraform plan` |
| `terraform plan` after the fix | No changes; infrastructure matches the configuration | `terraform plan` |
| Terraform-managed resources in total | 3 (job, folder, dashboard) | `infra/terraform` |
| Charts rendering without errors | 6 of 6, plus 4 of 4 tiles | published dashboard, screenshots in `docs/screenshots` |
| Tile values match the gold summary | total trips 5.36M, 2.56K per day, 72.1% members, 43% electric | published dashboard |
| Unit tests in the suite | 53 (7 check the dashboard definition) | `pytest` |

## Phase 8 — write-up

| Item | Value |
|---|---|
| README | architecture diagram, results, data quality, orchestration, CI, screenshots, setup, limits |
| Resume bullets and portfolio card | `docs/PORTFOLIO.md`, every number traceable to this log |

## Phase 9 — demo website (2026-11-24)

| Item | Value | Source |
|---|---|---|
| Before the export | For several hours the SQL warehouse could not start ("Cannot create the resource, please try again later"); the scheduled run of 2026-11-23 did not happen | Databricks API |
| Job run just before the export | SUCCESS, 5 of 5 tasks, started manually 2026-11-24 23:29 New York time; `dbt_build` 125.2 s | Databricks API |
| Export | 2026-11-25 04:33 UTC (2026-11-24 23:33 New York time), read-only SELECTs | `python scripts/export_demo_data.py` |
| Exported data | 7 dashboard datasets plus data-quality and per-year counts, 89,933 bytes | `site/data/demo.json` |
| Trips in the export | 5,358,983, from 2021-02-01 to 2026-10-31 | `site/data/demo.json` |
| Bronze = accepted + quarantined | 5,426,445 = 5,358,983 + 67,462 (checked by the export script) | `site/data/demo.json` |
| Same as the Phase 3 and 4 numbers above | yes: totals, KPI tiles, trips per year, top 5 stations, rejection reasons, peak hours, dry-day weather indexes, busiest day | comparison against this log |
| Unit tests in the suite | 69, all passing on the Mac | `pytest` |
| Website | demo page at the root of GitHub Pages, dbt docs moved to `/dbt-docs/` | `.github/workflows/deploy-demo.yml` |

## v2 Phase 1 — Snowflake (2026-12-09 to 2026-12-17)

### Setup and infrastructure

| Item | Value | Source |
|---|---|---|
| Account | Snowflake trial, Standard edition, AWS US East (N. Virginia), signed up 2026-12-09 | Snowflake sign-up |
| Tools | dbt Core 1.12.6 with dbt-databricks 1.13.0 and dbt-snowflake 1.12.6 in one virtualenv; Terraform provider `snowflakedb/snowflake` v2.25.0 | `dbt --version`, `terraform init` |
| Terraform apply | 13 added, 0 changed, 0 destroyed (warehouse, database, 2 schemas, role, service user, resource monitor, grants) | `terraform apply` |
| Service-user login check | `CITIBIKE_SVC`, role `CITIBIKE_TRANSFORMER`, warehouse `CITIBIKE_WH`, database `CITIBIKE` | Python connector |

### Loading bronze (`scripts/load_snowflake.py`)

| Item | Value | Source |
|---|---|---|
| Test run | 2 months (202102, 202103) | full run below reports them as already loaded |
| Full run | 68 files loaded, 0 failed; 135 JC files in the bucket | load summary, run `83c1c1e0ed01` |
| Rows loaded in the full run | 5,489,117 | load summary |
| Data size of the full run | 185.2 MB zipped, 1,150.0 MB as CSV | load summary |
| Time of the full run | download 208.8 s, upload 120.0 s, `COPY INTO` 9.0 s, weather 28.4 s; 459.5 s in total | load summary |
| Bronze after the full run | 5,511,121 rows in 70 months (202102 to 202611); 0 rows with a blank ride_id | load summary |
| Rows counted at landing vs rows in bronze | 5,511,121 vs 5,511,121; 0 of 70 months with a mismatch | load summary |
| Same months as Databricks bronze (202102 to 202610) | 5,426,445 rows, the same as Databricks | load summary minus the 84,676 rows of 202611 |
| Weather | 4,120 days (2015-09-01 to 2026-12-11), 12 yearly files, 0 failures | load summary |
| Repeat run | 0 loaded, 70 skipped, 0 mismatches, 7.5 s | load summary, run `a3bacb38ff50` |
| Unit tests in the suite | 85 (16 new for the loader, all with a fake Snowflake connection); GitHub Actions green | `pytest`, Actions tab |

### dbt on both engines (same 13 models)

| Item | Snowflake | Databricks | Source |
|---|---|---|---|
| `dbt build` | 87 of 87 passed (13 models, 73 data tests, 1 unit test), 0 warnings | 87 of 87 passed, 0 warnings | `dbt build`, `dbt_run_summary.py` |
| Build time (laptop, total elapsed) | 43.1 s on X-Small | 91.0 s on the serverless 2X-Small SQL warehouse | `dbt_run_summary.py` |
| Slowest models | `int_trips__checked` 11.5 s, `fct_trips` 8.2 s | `fct_trips` 16.9 s, `int_trips__checked` 12.1 s | `dbt_run_summary.py` |
| Bronze rows staged | 5,511,121 (70 months) | 5,426,445 (69 months; November not loaded in Databricks yet) | `silver_summary` |
| Accepted / rejected / unaccounted | 5,443,601 / 67,520 / 0 | 5,358,983 / 67,462 / 0 | `silver_summary` |

The Databricks warehouse first refused the connection ("Cannot create the resource, please try again later", as in Phase 9) and ran normally four minutes later.

### Engine fingerprint (source months 202102 to 202610 on both engines)

| Item | Value | Source |
|---|---|---|
| Metrics compared | 33 | `dbt run-operation compare_engines` |
| Identical on both engines | 32, including staged 5,426,445, accepted 5,358,983, rejected 67,462 (every reason the same), total trip seconds 3,719,684,347, weekend trips 1,429,680, Monday trips 717,290, median 396 s, 90th percentile 1,189 s, trips per year 2021 to 2026 | `diff` of the two outputs |
| Different | sum of daily mean temperature: 51,935.4 (Databricks) vs 52,006.9 (Snowflake) | `diff` |
| Where the difference is | 2015 and 2016 identical; every year from 2017 differs by 5.9 to 8.2 degrees C (weather source data, see D40) | `dbt show`, per year |

### Cost

| Item | Value | Source |
|---|---|---|
| Credits used, 2026-12-09 to 2026-12-17 | 0.2437 in total: `CITIBIKE_WH` 0.2403, cloud services 0.0018, `COMPUTE_WH` 0.0016 | `INFORMATION_SCHEMA.WAREHOUSE_METERING_HISTORY` |
| In dollars | about $0.49 at the Standard edition price of $2 per credit | |

## v2 Phase 2 — Airflow (2026-12-17)

| Item | Value | Source |
|---|---|---|
| Tools | Docker Desktop 4.103.0 (Engine 29.10.2, linux/arm64), Astro CLI 1.48.1, Astro Runtime 3.4-2 (Airflow 3.4.1, Python 3.14.10); dbt 1.12.6 with dbt-snowflake 1.12.6 in the image | `docker version`, `astro version`, `astro dev pytest`, `dbt --version` in the container |
| DAG and alert tests | 12 passed (7 for the DAGs, 5 for the e-mail) | `astro dev pytest` |
| Manual pipeline run | Success on the first try; 1 min 7 s in total: `load_bronze` 16.4 s, `dbt_run` 33.1 s, `dbt_test` 16.3 s | Airflow UI, run `manual__2026-12-17T15:05:27` |
| Scheduled run created when the DAG was switched on | Success on the first try | Airflow task logs, run `scheduled__2026-12-14T12:00:00` |
| `load_bronze` (both runs) | 0 files loaded, 70 skipped; 5,511,121 rows in bronze; 0 of 70 months with a mismatch; 4,120 weather days | load summary in the task log |
| `dbt_run` (both runs) | 13 of 13 models; 30.03 s and 33.32 s inside dbt | task log |
| `dbt_test` (manual run) | 74 of 74 (73 data tests, 1 unit test) in 13.98 s inside dbt; 0 warnings | task log |
| Failure e-mail | Received about a minute after triggering `alert_test`; names the DAG, task, run, attempt and error | Gmail |

## v2 Phase 3 — metrics API (2026-12-18)

| Item | Value | Source |
|---|---|---|
| Read-only role and user | Terraform apply: 9 added, 1 changed (a comment), 0 destroyed; `CITIBIKE_API_READER`, `CITIBIKE_API_SVC` | `terraform apply` |
| Image | `citibike-api:2.0.0` on `python:3.13-slim` (FastAPI 0.168.3, uvicorn 0.58.0, snowflake-connector-python 5.4.0); first build 37.6 s; health check `healthy` | `docker compose build`, `docker compose ps` |
| Snapshot export (as `CITIBIKE_API_READER`) | `daily_ridership` 2,127 rows, `top_stations` 981 rows; about 214 KB on disk | `python -m app.export_snapshot` |
| `/metrics/summary` from Snowflake | 2,127 days (2021-02-01 to 2026-11-30), 5,443,601 trips, member share 0.7218, electric share 0.4339, 2,559.3 trips a day, busiest day 2026-09-12 with 4,815 trips — the same as the dbt gold summary | `curl` |
| Response times from Snowflake (first request, cache miss) | summary 1,174.9 ms, daily 934.4 ms, top stations 866.8 ms | `scripts/api_benchmark.py` |
| Response times, repeat requests (200 per endpoint, cached) | p50 0.9–1.0 ms, p95 1.7–1.9 ms, max 3.6 ms; `/health` p50 0.8 ms; 0 errors in 800 requests | `scripts/api_benchmark.py` |
| Time spent inside the API for a cached answer | 0.17–0.20 ms | request log |
| Fallback test (key file that does not exist) | Started on the snapshot by itself; first requests 1.1–1.4 ms, p50 0.8–0.9 ms, p95 0.9–1.5 ms; 0 errors in 800 requests | `/health` and `scripts/api_benchmark.py` on port 8001 |
| Tests | 26 passed (inside `python:3.13-slim`) | `pytest` in Docker |

## v2 Phase 4 — monitoring and CI (2026-12-18)

| Item | Value | Source |
|---|---|---|
| Monitor, run from the laptop | 8 of 8 OK: newest trip day 2026-11-30 (18 days old), newest weather day 2026-12-11 (7 days), 70 months compared with 0 differing, staged 5,511,121 = accepted 5,443,601 + quarantined 67,520 + 0, gold 5,443,601 = silver 5,443,601, no empty gold table, November 2026 84,618 trips vs 76,679 a year earlier (ratio 1.10), 58 of 84,676 rows set aside (0.07%) | `scripts/monitor_snowflake.py`, run `259a1ff18068` |
| Monitor as the 4th Airflow task | 8 of 8 OK (newest weather day now 2026-12-12); about 12 s | task log, run `manual__2026-12-18T02:45:27` |
| Alert test | Run triggered with `trips_fail_days = 5`: `monitor` failed (18 days > 5) and the failure e-mail was sent. It first went to the template's placeholder address; after the recipient was corrected, the test alert arrived in the inbox. | Gmail, run `manual__2026-12-18T02:59:42` |
| Tests | 107 Python unit tests (22 new for the monitor), 26 API tests, 13 Airflow DAG and alert tests | `pytest`, GitHub Actions run for commit `1fda4ee` |

### v2 Snowflake cost (trial account, Standard edition)

| Warehouse | Credits, 2026-12-09 to 2026-12-18 |
|---|---|
| `CITIBIKE_WH` (loader, dbt, Airflow, API, monitor) | 0.4742 |
| `COMPUTE_WH` (Snowsight worksheets) | 0.2568 |
| Cloud services | 0.0023 |
| **Total** | **0.7333 credits, about $1.47** at $2 per credit |

`COMPUTE_WH` used about 0.23 credits for a handful of worksheet queries before its auto-suspend was
set to 60 seconds on 2026-12-17; afterwards it added only 0.03.

## Notes on numbers that were measured at different times

- The CI run measured in Phase 6 executed 46 Python unit tests. The suite grew to 53 in Phase 7;
  every CI run from the Phase 7 commit onward executes all 53.
- The first full `dbt build` of silver alone took 34.52 s on a laptop connection (47 steps).
  The same project with gold (87 steps) took 121.8 s as a job task, which includes installing
  dbt on serverless compute, and 71.1 s of dbt time in CI on one month of data.
