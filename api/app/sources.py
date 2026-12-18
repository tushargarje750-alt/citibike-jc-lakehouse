"""Where the API gets its numbers from.

Two sources answer the same small SQL queries:

- SnowflakeSource reads the gold tables in Snowflake with a read-only service user.
- SnapshotSource reads a saved copy of the same gold tables (CSV files in api/snapshot/),
  loaded into an in-memory SQLite database at start-up. It needs no account and costs nothing.

Queries are written once, with :name parameters and {table} placeholders, using only SQL that
both engines understand (SELECT, WHERE, ORDER BY, LIMIT, simple aggregates).
"""
from __future__ import annotations

import csv
import json
import os
import re
import sqlite3
import threading
import warnings
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping, Optional

# The gold tables (and the columns) the API serves. The snapshot export writes exactly these.
TABLES = {
    "daily_ridership": [
        "ride_date", "trips", "member_trips", "casual_trips", "member_share", "electric_trips",
        "electric_share", "median_duration_minutes", "temperature_mean_c", "weather_category",
        "is_wet_day", "is_weekend",
    ],
    "top_stations": [
        "station_id", "station_name", "area", "trips_started", "trips_ended", "net_departures",
        "member_share_of_starts", "avg_starts_per_active_day", "start_rank",
    ],
}
INTEGER_COLUMNS = {"trips", "member_trips", "casual_trips", "electric_trips", "trips_started",
                   "trips_ended", "net_departures", "start_rank"}
FLOAT_COLUMNS = {"member_share", "electric_share", "median_duration_minutes", "temperature_mean_c",
                 "member_share_of_starts", "avg_starts_per_active_day"}
BOOLEAN_COLUMNS = {"is_wet_day", "is_weekend"}

SNAPSHOT_DIR = Path(os.environ.get("SNAPSHOT_DIR") or Path(__file__).resolve().parent.parent / "snapshot")


class SourceError(RuntimeError):
    """The data source could not answer."""


def clean_value(value: Any) -> Any:
    """Make database values JSON-friendly: dates as ISO text, decimals as floats."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def clean_row(row: Mapping[str, Any]) -> dict:
    out = {}
    for key, value in row.items():
        key = key.lower()
        value = clean_value(value)
        if key in BOOLEAN_COLUMNS and value is not None:
            value = bool(value)
        out[key] = value
    return out


class SnapshotSource:
    """Gold tables from CSV files, served by an in-memory SQLite database."""

    name = "snapshot"

    def __init__(self, folder: Path = SNAPSHOT_DIR):
        self.folder = Path(folder)
        manifest_path = self.folder / "manifest.json"
        if not manifest_path.exists():
            raise SourceError(f"No snapshot found in {self.folder}")
        self.manifest = json.loads(manifest_path.read_text())
        self._lock = threading.Lock()
        self._db = sqlite3.connect(":memory:", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        for table, columns in TABLES.items():
            self._load(table, columns)

    def _load(self, table: str, columns: list[str]) -> None:
        def column_type(name):
            if name in INTEGER_COLUMNS or name in BOOLEAN_COLUMNS:
                return "INTEGER"
            return "REAL" if name in FLOAT_COLUMNS else "TEXT"

        def convert(name, text):
            if text == "":
                return None
            if name in BOOLEAN_COLUMNS:
                return 1 if text.lower() in ("true", "1") else 0
            if name in INTEGER_COLUMNS:
                return int(text)
            if name in FLOAT_COLUMNS:
                return float(text)
            return text

        self._db.execute(f"CREATE TABLE {table} ({', '.join(f'{c} {column_type(c)}' for c in columns)})")
        with open(self.folder / f"{table}.csv", newline="") as handle:
            reader = csv.DictReader(handle)
            missing = set(columns) - set(reader.fieldnames or [])
            if missing:
                raise SourceError(f"{table}.csv is missing columns: {sorted(missing)}")
            rows = [tuple(convert(c, record[c]) for c in columns) for record in reader]
        self._db.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(columns))})", rows)

    def query(self, sql: str, params: Optional[Mapping[str, Any]] = None) -> list[dict]:
        sql = sql.format(**{table: table for table in TABLES})
        with self._lock:
            cursor = self._db.execute(sql, dict(params or {}))
            return [clean_row(dict(row)) for row in cursor.fetchall()]

    def describe(self) -> dict:
        return {"source": self.name, "snapshot_exported_at": self.manifest.get("exported_at"),
                "snapshot_rows": self.manifest.get("rows")}


SNOWFLAKE_SETTINGS = {
    "account": "API_SNOWFLAKE_ACCOUNT",
    "user": "API_SNOWFLAKE_USER",
    "private_key_file": "API_SNOWFLAKE_PRIVATE_KEY_PATH",
    "role": "API_SNOWFLAKE_ROLE",
    "warehouse": "API_SNOWFLAKE_WAREHOUSE",
    "database": "API_SNOWFLAKE_DATABASE",
    "schema": "API_SNOWFLAKE_SCHEMA",
}


def snowflake_settings(env: Optional[Mapping[str, str]] = None) -> dict:
    env = os.environ if env is None else env
    missing = [name for name in SNOWFLAKE_SETTINGS.values() if not env.get(name)]
    if missing:
        raise SourceError(f"Snowflake settings missing: {', '.join(missing)}")
    settings = {key: env[name] for key, name in SNOWFLAKE_SETTINGS.items()}
    settings["private_key_file"] = os.path.expanduser(settings["private_key_file"])
    return settings


class SnowflakeSource:
    """Gold tables in Snowflake, read with the read-only API service user."""

    name = "snowflake"

    def __init__(self, env: Optional[Mapping[str, str]] = None, connect=None):
        self.settings = snowflake_settings(env)
        if connect is None:
            import snowflake.connector  # only needed when Snowflake is actually used

            connect = snowflake.connector.connect
        # The driver warns about upcoming default changes on every connection; nothing to act on.
        warnings.filterwarnings("ignore", category=FutureWarning, module=r"snowflake\..*")
        try:
            self._conn = connect(
                authenticator="SNOWFLAKE_JWT",
                login_timeout=20,
                network_timeout=60,
                session_parameters={"QUERY_TAG": "citibike:api", "TIMEZONE": "UTC"},
                **self.settings,
            )
            # SELECT CURRENT_ROLE() is answered without starting the warehouse, so it costs nothing.
            cursor = self._conn.cursor()
            cursor.execute("SELECT CURRENT_ROLE()")
            cursor.fetchall()
        except Exception as error:  # wrong key, expired trial, no network, ...
            raise SourceError(f"Snowflake is not reachable: {error}") from error
        self._lock = threading.Lock()

    def _table(self, name: str) -> str:
        return f"{self.settings['database']}.{self.settings['schema']}.{name}".upper()

    def query(self, sql: str, params: Optional[Mapping[str, Any]] = None) -> list[dict]:
        sql = sql.format(**{table: self._table(table) for table in TABLES})
        sql = re.sub(r":([a-z_]+)", r"%(\1)s", sql)  # :name -> %(name)s for the connector
        try:
            with self._lock:
                cursor = self._conn.cursor()
                cursor.execute(sql, dict(params or {}))
                names = [column[0] for column in cursor.description]
                return [clean_row(dict(zip(names, row))) for row in cursor.fetchall()]
        except Exception as error:
            raise SourceError(f"Snowflake query failed: {error}") from error

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass

    def describe(self) -> dict:
        return {"source": self.name, "database": self.settings["database"],
                "schema": self.settings["schema"], "role": self.settings["role"]}
