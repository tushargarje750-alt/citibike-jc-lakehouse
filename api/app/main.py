"""Citi Bike Jersey City & Hoboken — read-only metrics API (v2 Phase 3).

Endpoints
    GET /health                  is the service up, and which data source is it using
    GET /metrics/summary         headline numbers over all days
    GET /metrics/daily           one row per day for a date range (at most 366 days)
    GET /metrics/top-stations    busiest start stations, optionally for one area

Data source (DATA_SOURCE): "snowflake", "snapshot", or "auto" (the default): use Snowflake if it
can be reached, otherwise the saved snapshot; if a Snowflake query fails later, answer from the
snapshot instead. Answers are cached for CACHE_TTL_SECONDS (default 900), and /health never
queries Snowflake, so health checks do not wake the warehouse.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta
from enum import Enum
from typing import Any, Callable, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from .sources import SnapshotSource, SnowflakeSource, SourceError

VERSION = "2.0.0"
MAX_DAYS = 366

log = logging.getLogger("citibike.api")


class JsonFormatter(logging.Formatter):
    """One JSON object per line, so the logs can be searched and parsed."""

    converter = time.gmtime  # timestamps in UTC

    def format(self, record: logging.LogRecord) -> str:
        entry = {"ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%SZ"), "level": record.levelname,
                 "logger": record.name, "message": record.getMessage()}
        entry.update(getattr(record, "fields", {}))
        return json.dumps(entry, default=str)


_stdout_handler = logging.StreamHandler(sys.stdout)
_stdout_handler.setFormatter(JsonFormatter())


def configure_logging() -> None:
    """JSON lines to stdout (Docker collects them). Safe to call more than once."""
    if _stdout_handler not in log.handlers:
        log.addHandler(_stdout_handler)
    log.setLevel(os.environ.get("LOG_LEVEL", "INFO"))
    log.propagate = False


class TTLCache:
    """A tiny in-memory cache: the gold tables change once a week, so repeat questions are free."""

    def __init__(self, ttl_seconds: float):
        self.ttl = ttl_seconds
        self._items: dict = {}
        self._lock = threading.Lock()

    def get_or_compute(self, key, compute: Callable[[], Any]) -> tuple[Any, bool]:
        now = time.monotonic()
        with self._lock:
            hit = self._items.get(key)
            if hit and now - hit[0] < self.ttl:
                return hit[1], True
        value = compute()
        with self._lock:
            self._items[key] = (now, value)
        return value, False

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


class DataService:
    """Chooses the data source and answers queries, falling back to the snapshot when allowed."""

    def __init__(self, mode: str = "auto", snowflake_factory=SnowflakeSource,
                 snapshot_factory=SnapshotSource, cache_ttl: float = 900):
        if mode not in ("auto", "snowflake", "snapshot"):
            raise ValueError(f"DATA_SOURCE must be auto, snowflake or snapshot, not {mode!r}")
        self.mode = mode
        self.cache = TTLCache(cache_ttl)
        self.primary = None
        self.snapshot = None
        self.fallbacks = 0
        self.startup_note = None

        notes = []
        if mode in ("auto", "snapshot"):
            try:
                self.snapshot = snapshot_factory()
            except SourceError as error:
                if mode == "snapshot":
                    raise
                notes.append(str(error))  # auto mode can still run on Snowflake alone
        if mode in ("auto", "snowflake"):
            try:
                self.primary = snowflake_factory()
            except SourceError as error:
                if mode == "snowflake" or self.snapshot is None:
                    raise
                notes.append(str(error))
                log.warning("Snowflake not available, using the snapshot",
                            extra={"fields": {"event": "fallback_at_startup", "error": str(error)}})
        self.startup_note = "; ".join(notes) or None

    @property
    def active(self):
        return self.primary or self.snapshot

    def query(self, key, sql: str, params: Optional[dict] = None) -> tuple[list[dict], str, bool]:
        """Rows, the name of the source that answered, and whether the answer came from the cache."""
        def run():
            if self.primary is not None:
                try:
                    return self.primary.query(sql, params), self.primary.name
                except SourceError as error:
                    if self.snapshot is None:
                        raise
                    self.fallbacks += 1
                    log.warning("Snowflake query failed, answered from the snapshot",
                                extra={"fields": {"event": "fallback", "error": str(error)}})
            return self.snapshot.query(sql, params), self.snapshot.name

        (rows, source), cached = self.cache.get_or_compute(key, run)
        return rows, source, cached


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    if getattr(app.state, "data", None) is None:  # tests put their own DataService here
        app.state.data = DataService(
            mode=os.environ.get("DATA_SOURCE", "auto").lower(),
            cache_ttl=float(os.environ.get("CACHE_TTL_SECONDS", "900")),
        )
    log.info("API started", extra={"fields": {"event": "startup", **app.state.data.active.describe()}})
    yield
    primary = getattr(app.state.data, "primary", None)
    if primary is not None and hasattr(primary, "close"):
        primary.close()  # log out of Snowflake cleanly on shutdown


app = FastAPI(
    title="Citi Bike Jersey City & Hoboken — metrics API",
    version=VERSION,
    description="Read-only metrics from the gold tables of the Citi Bike lakehouse.",
    lifespan=lifespan,
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Give every request an id, time it, and write one JSON log line about it."""
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    request.state.cache = None
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
    finally:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        log.info("request", extra={"fields": {
            "event": "request", "request_id": request_id, "method": request.method,
            "path": request.url.path, "query": str(request.url.query), "status": status,
            "duration_ms": duration_ms, "cache": request.state.cache,
            "client": request.client.host if request.client else None,
        }})
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Response-Time-ms"] = str(duration_ms)
    if request.state.cache:
        response.headers["X-Cache"] = request.state.cache
    return response


def answer(request: Request, key, sql: str, params: Optional[dict] = None) -> tuple[list[dict], dict]:
    try:
        rows, source, cached = request.app.state.data.query(key, sql, params)
    except SourceError as error:
        raise HTTPException(status_code=503, detail=f"Data source unavailable: {error}")
    request.state.cache = "HIT" if cached else "MISS"
    return rows, {"source": source, "cached": cached}


@app.get("/health", tags=["service"])
def health(request: Request) -> dict:
    """Liveness and configuration only. Never queries Snowflake, so it is free to call often."""
    data: DataService = request.app.state.data
    return {
        "status": "ok",
        "version": VERSION,
        "mode": data.mode,
        **data.active.describe(),
        "fallbacks_since_start": data.fallbacks,
        "startup_note": data.startup_note,
    }


SUMMARY_SQL = """
select count(*) as days,
       min(ride_date) as first_day,
       max(ride_date) as last_day,
       sum(trips) as total_trips,
       round(sum(member_trips) * 1.0 / sum(trips), 4) as member_share,
       round(sum(electric_trips) * 1.0 / sum(trips), 4) as electric_share,
       round(sum(trips) * 1.0 / count(*), 1) as avg_trips_per_day
from {daily_ridership}
"""

BUSIEST_DAY_SQL = """
select ride_date, trips from {daily_ridership} order by trips desc, ride_date limit 1
"""


@app.get("/metrics/summary", tags=["metrics"])
def summary(request: Request) -> dict:
    """Headline numbers over every day in the gold table."""
    (totals,), meta = answer(request, "summary", SUMMARY_SQL)
    (busiest,), _ = answer(request, "busiest_day", BUSIEST_DAY_SQL)
    return {"data": {**totals, "busiest_day": busiest}, "meta": meta}


DAILY_SQL = """
select ride_date, trips, member_trips, casual_trips, member_share, electric_share,
       median_duration_minutes, temperature_mean_c, weather_category, is_wet_day, is_weekend
from {daily_ridership}
where ride_date >= :start and ride_date <= :end
order by ride_date
"""

LAST_DAY_SQL = "select max(ride_date) as last_day from {daily_ridership}"


@app.get("/metrics/daily", tags=["metrics"])
def daily(
    request: Request,
    start: Optional[date] = Query(None, description="First day (YYYY-MM-DD). Default: 29 days before `end`."),
    end: Optional[date] = Query(None, description="Last day (YYYY-MM-DD). Default: the last day with data."),
) -> dict:
    """Trips, rider mix and weather for each day in a range of at most 366 days."""
    if end is None:
        (row,), _ = answer(request, "last_day", LAST_DAY_SQL)
        end = date.fromisoformat(row["last_day"])
    if start is None:
        start = end - timedelta(days=29)
    if start > end:
        raise HTTPException(status_code=422, detail="start must be on or before end")
    if (end - start).days + 1 > MAX_DAYS:
        raise HTTPException(status_code=422, detail=f"at most {MAX_DAYS} days per request")
    params = {"start": start.isoformat(), "end": end.isoformat()}
    rows, meta = answer(request, ("daily", params["start"], params["end"]), DAILY_SQL, params)
    return {"data": rows, "meta": {**meta, "start": params["start"], "end": params["end"], "days": len(rows)}}


class Area(str, Enum):
    jersey_city = "Jersey City"
    hoboken = "Hoboken"
    outside = "Outside JC/Hoboken"


TOP_STATIONS_SQL = """
select station_id, station_name, area, trips_started, trips_ended, net_departures,
       member_share_of_starts, avg_starts_per_active_day, start_rank
from {top_stations}
where (:area is null or area = :area) and trips_started > 0
order by trips_started desc, station_id
limit :limit
"""


@app.get("/metrics/top-stations", tags=["metrics"])
def top_stations(
    request: Request,
    limit: int = Query(10, ge=1, le=50, description="How many stations (1 to 50)."),
    area: Optional[Area] = Query(None, description="Only stations in this area."),
) -> dict:
    """The busiest start stations over all days."""
    params = {"limit": limit, "area": area.value if area else None}
    rows, meta = answer(request, ("top_stations", limit, params["area"]), TOP_STATIONS_SQL, params)
    return {"data": rows, "meta": {**meta, "limit": limit, "area": params["area"]}}


@app.exception_handler(SourceError)
async def source_error(_request: Request, error: SourceError):
    return JSONResponse(status_code=503, content={"detail": str(error)})
