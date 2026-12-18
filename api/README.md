# Metrics API (v2 Phase 3)

A small **read-only FastAPI service** that serves numbers from the gold tables, packaged as a
Docker container.

| Endpoint | What it returns |
|---|---|
| `GET /health` | Status, version, which data source is in use. Never queries Snowflake. |
| `GET /metrics/summary` | Days, first and last day, total trips, member and electric share, trips per day, busiest day |
| `GET /metrics/daily?start=&end=` | One row per day (at most 366 days; default: the last 30 days with data) |
| `GET /metrics/top-stations?limit=&area=` | Busiest start stations (1–50), optionally for `Jersey City`, `Hoboken` or `Outside JC/Hoboken` |

Interactive docs: `http://localhost:8000/docs`.

## Where the data comes from

- **Snowflake**, through a read-only service user (`CITIBIKE_API_SVC`, role `CITIBIKE_API_READER`:
  `SELECT` on `CITIBIKE_GOLD` only; defined in `infra/terraform-snowflake/api_reader.tf`).
- **A saved snapshot** of the same tables (`snapshot/`, made by `python -m app.export_snapshot`).

`DATA_SOURCE=auto` (the default) uses Snowflake when it can be reached and the snapshot otherwise,
including when a Snowflake query fails mid-run. Answers are cached for 15 minutes, because the gold
tables change once a week; `/health` never touches Snowflake, so Docker's health check is free.

## Logging

Every request is one JSON line on stdout (`docker compose logs api`) with a request id, method,
path, query, status, duration and cache hit or miss. Responses carry `X-Request-ID`,
`X-Response-Time-ms` and `X-Cache` headers.

## Run

```bash
cd api
cp .env.example .env                                  # fill in; git-ignored
docker compose build
docker compose run --rm api python -m app.export_snapshot   # refresh the snapshot
docker compose up -d                                  # http://localhost:8000/docs
python3 ../scripts/api_benchmark.py                   # response times
docker compose down
```

Tests (no Snowflake needed): `docker run --rm -v "$PWD":/app -w /app python:3.13-slim sh -c "pip install -q -r requirements-dev.txt && pytest"`
