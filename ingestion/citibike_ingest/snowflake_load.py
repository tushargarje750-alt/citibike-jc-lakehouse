"""Load the landed Citi Bike files into Snowflake bronze (v2).

Reuses the Databricks landing logic unchanged: the same bucket listing, the same
"only new or republished months" rule and the same CSV inspection. The difference is
where things go:

    Databricks                         Snowflake
    ----------                         ---------
    Unity Catalog volume               local folder data/snowflake_landing/  ->  internal stage
    Auto Loader                        PUT + one COPY INTO per run
    Delta manifest table               CITIBIKE_LANDING.TRIPDATA_MANIFEST
    bronze.trips_raw                   CITIBIKE_BRONZE.TRIPS_RAW (same columns)
    bronze.weather_daily_raw           CITIBIKE_BRONZE.WEATHER_DAILY_RAW (same columns)

A month is recorded in the manifest only after its rows are in bronze, so a failed
run is simply retried next time. After every run, rows per month in bronze are
compared with the rows counted at landing; any difference fails the run.

snowflake.connector is imported only inside connect_from_env(), so this module
(and its unit tests) work without the Snowflake driver installed.
"""
from __future__ import annotations

import json
import os
import time
import warnings
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Callable, Optional

from . import landing, weather
from .bronze import CURRENT_COLUMNS, CURRENT_HEADER_SIGNATURE, METADATA_COLUMNS

LANDING_SCHEMA = "CITIBIKE_LANDING"
BRONZE_SCHEMA = "CITIBIKE_BRONZE"
STAGE = f"{LANDING_SCHEMA}.RAW_STAGE"
FILE_FORMAT = f"{LANDING_SCHEMA}.TRIPDATA_CSV"
MANIFEST = f"{LANDING_SCHEMA}.TRIPDATA_MANIFEST"
TRIPS_TABLE = f"{BRONZE_SCHEMA}.TRIPS_RAW"
WEATHER_TABLE = f"{BRONZE_SCHEMA}.WEATHER_DAILY_RAW"
TRIPS_STAGE_PATH = "tripdata/current/"

# The current file format starts in February 2021 (found during the Phase 1 data discovery).
FIRST_CURRENT_MONTH = "202102"
FIRST_WEATHER_DAY = date(2015, 9, 1)

REQUIRED_ENV = (
    "SNOWFLAKE_ACCOUNT",
    "SNOWFLAKE_USER",
    "SNOWFLAKE_PRIVATE_KEY_PATH",
    "SNOWFLAKE_ROLE",
    "SNOWFLAKE_WAREHOUSE",
    "SNOWFLAKE_DATABASE",
)

Log = Callable[[str], None]

# --------------------------------------------------------------------------- connection


def settings_from_env(env: Optional[dict] = None) -> dict:
    """Read the Snowflake settings from the environment (loaded from .env by scripts/activate.sh)."""
    env = os.environ if env is None else env
    missing = [name for name in REQUIRED_ENV if not env.get(name)]
    if missing:
        raise RuntimeError(
            f"Missing settings: {', '.join(missing)}. Add them to .env "
            "(see .env.example) and run `source scripts/activate.sh` again."
        )
    return {
        "account": env["SNOWFLAKE_ACCOUNT"],
        "user": env["SNOWFLAKE_USER"],
        "private_key_file": os.path.expanduser(env["SNOWFLAKE_PRIVATE_KEY_PATH"]),
        "role": env["SNOWFLAKE_ROLE"],
        "warehouse": env["SNOWFLAKE_WAREHOUSE"],
        "database": env["SNOWFLAKE_DATABASE"],
    }


def connect_from_env(query_tag: str = "citibike:loader", env: Optional[dict] = None):
    """Open a key-pair connection as the service user. Needs snowflake-connector-python."""
    import snowflake.connector  # imported here so the rest of the module needs no driver

    warnings.filterwarnings("ignore", category=FutureWarning, module=r"snowflake\..*")
    settings = settings_from_env(env)
    if not os.path.exists(settings["private_key_file"]):
        raise RuntimeError(f"Private key not found: {settings['private_key_file']}")
    return snowflake.connector.connect(
        authenticator="SNOWFLAKE_JWT",
        session_parameters={"QUERY_TAG": query_tag, "TIMEZONE": "UTC"},
        **settings,
    )


def _rows(cursor) -> list[dict]:
    """Fetch the remaining rows of a cursor as dicts keyed by lower-case column name."""
    names = [d[0].lower() for d in (cursor.description or [])]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


# --------------------------------------------------------------------------- objects

MANIFEST_DDL = f"""
CREATE TABLE IF NOT EXISTS {MANIFEST} (
    source_key            VARCHAR,
    month                 VARCHAR,
    source_size_bytes     NUMBER,
    source_etag           VARCHAR,
    source_last_modified  TIMESTAMP_NTZ,
    name_issue            VARCHAR,
    zip_path              VARCHAR,
    zip_sha256            VARCHAR,
    csv_paths             VARCHAR COMMENT 'JSON list',
    csv_member_names      VARCHAR COMMENT 'JSON list',
    csv_bytes             NUMBER,
    schema_version        VARCHAR,
    column_count          NUMBER,
    header_signature      VARCHAR,
    data_rows             NUMBER,
    landed_at             TIMESTAMP_NTZ,
    run_id                VARCHAR
) COMMENT = 'One row per trip file loaded into bronze. Drives incremental loading.'
""".strip()

MANIFEST_COLUMNS = [
    "source_key", "month", "source_size_bytes", "source_etag", "source_last_modified",
    "name_issue", "zip_path", "zip_sha256", "csv_paths", "csv_member_names", "csv_bytes",
    "schema_version", "column_count", "header_signature", "data_rows", "landed_at", "run_id",
]

_METADATA_TYPES = {"STRING": "VARCHAR", "TIMESTAMP": "TIMESTAMP_NTZ"}

TRIPS_DDL = (
    f"CREATE TABLE IF NOT EXISTS {TRIPS_TABLE} (\n    "
    + ",\n    ".join(
        [f"{name} VARCHAR" for name in CURRENT_COLUMNS]
        + [f"{name} {_METADATA_TYPES[dtype]} COMMENT '{comment}'" for name, dtype, comment in METADATA_COLUMNS]
    )
    + "\n) COMMENT = 'Citi Bike JC trips exactly as published (all text), plus ingestion metadata'"
)

WEATHER_DDL = f"""
CREATE TABLE IF NOT EXISTS {WEATHER_TABLE} (
    date                 VARCHAR,
    weather_code         NUMBER,
    temperature_2m_max   FLOAT,
    temperature_2m_min   FLOAT,
    temperature_2m_mean  FLOAT,
    precipitation_sum    FLOAT,
    rain_sum             FLOAT,
    snowfall_sum         FLOAT,
    precipitation_hours  FLOAT,
    wind_speed_10m_max   FLOAT,
    wind_gusts_10m_max   FLOAT,
    grid_latitude        FLOAT,
    grid_longitude       FLOAT,
    grid_elevation_m     FLOAT,
    _source_file         VARCHAR,
    _ingested_at         TIMESTAMP_NTZ
) COMMENT = 'Daily weather from the Open-Meteo archive, one row per day, values and units as delivered'
""".strip()

SETUP_STATEMENTS = [
    f"CREATE STAGE IF NOT EXISTS {STAGE} COMMENT = 'Raw trip CSVs uploaded by the loader'",
    f"""CREATE FILE FORMAT IF NOT EXISTS {FILE_FORMAT}
        TYPE = CSV
        SKIP_HEADER = 1
        FIELD_OPTIONALLY_ENCLOSED_BY = '"'
        SKIP_BLANK_LINES = TRUE
        ERROR_ON_COLUMN_COUNT_MISMATCH = TRUE
        COMPRESSION = AUTO
        ENCODING = 'UTF8'""",
    MANIFEST_DDL,
    TRIPS_DDL,
    WEATHER_DDL,
]


def ensure_objects(cursor) -> None:
    """Create the stage, file format and tables if they do not exist yet (safe to repeat)."""
    for statement in SETUP_STATEMENTS:
        cursor.execute(statement)


# --------------------------------------------------------------------------- trips


def staged_name(csv_path: str) -> str:
    """Name a local CSV gets in the stage: PUT gzips it and adds .gz."""
    return os.path.basename(csv_path) + ".gz"


def put_sql(csv_path: str) -> str:
    """PUT one local file into the stage. The path is quoted because the folder name has a space."""
    absolute = os.path.abspath(csv_path).replace("\\", "/").replace("'", "\\'")
    return (
        f"PUT 'file://{absolute}' @{STAGE}/{TRIPS_STAGE_PATH} "
        "AUTO_COMPRESS = TRUE OVERWRITE = TRUE PARALLEL = 4"
    )


def copy_sql(staged_files: list[str], run_id: str) -> str:
    """One COPY INTO for every file of this run, adding the same six metadata columns as Databricks.

    Only functions Snowflake allows inside a COPY transformation are used (REGEXP_SUBSTR and the
    METADATA$ columns); the load time comes from METADATA$START_SCAN_TIME, as Snowflake recommends.
    """
    if not staged_files:
        raise ValueError("copy_sql needs at least one file")
    data_columns = ", ".join(f"${i}" for i in range(1, len(CURRENT_COLUMNS) + 1))
    target_columns = ", ".join(CURRENT_COLUMNS + [name for name, _, _ in METADATA_COLUMNS])
    files = ", ".join(f"'{name}'" for name in staged_files)
    return f"""COPY INTO {TRIPS_TABLE} ({target_columns})
FROM (
    SELECT
        {data_columns},
        NULL,
        METADATA$FILENAME,
        REGEXP_SUBSTR(METADATA$FILENAME, 'JC-([0-9]{{6}})', 1, 1, 'e', 1),
        METADATA$FILE_LAST_MODIFIED,
        METADATA$START_SCAN_TIME,
        '{run_id}'
    FROM @{STAGE}/{TRIPS_STAGE_PATH}
)
FILES = ({files})
FILE_FORMAT = (FORMAT_NAME = '{FILE_FORMAT}')
ON_ERROR = ABORT_STATEMENT"""


def reconciliation_sql(min_month: str) -> str:
    """Rows per month in bronze (newest version of each file) against rows counted at landing."""
    return f"""
WITH versions AS (
    SELECT _source_month AS month, _source_file, _source_file_modified_at,
           MAX(_source_file_modified_at) OVER (PARTITION BY _source_file) AS newest
    FROM {TRIPS_TABLE}
),
bronze AS (
    SELECT month, COUNT(*) AS bronze_rows
    FROM versions
    WHERE _source_file_modified_at = newest
    GROUP BY month
),
landed AS (
    SELECT month, data_rows AS landed_rows
    FROM {MANIFEST}
    WHERE schema_version = 'current' AND month >= '{min_month}'
)
SELECT COALESCE(l.month, b.month) AS month,
       l.landed_rows,
       b.bronze_rows,
       COALESCE(b.bronze_rows, 0) - COALESCE(l.landed_rows, 0) AS difference
FROM landed l
FULL OUTER JOIN bronze b ON l.month = b.month
ORDER BY 1
""".strip()


def manifest_values(record: dict) -> tuple:
    """Turn a landing record into manifest row values (lists as JSON text, times as UTC strings)."""
    out = []
    for column in MANIFEST_COLUMNS:
        value = record[column]
        if isinstance(value, list):
            value = json.dumps(value)
        elif isinstance(value, datetime):
            value = value.astimezone(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")
        out.append(value)
    return tuple(out)


def record_in_manifest(cursor, records: list[dict]) -> None:
    """Insert or replace (by source_key) the manifest rows of the files loaded in this run."""
    placeholders = ", ".join(["%s"] * len(MANIFEST_COLUMNS))
    cursor.execute("BEGIN")
    try:
        for record in records:
            cursor.execute(f"DELETE FROM {MANIFEST} WHERE source_key = %s", (record["source_key"],))
            cursor.execute(
                f"INSERT INTO {MANIFEST} ({', '.join(MANIFEST_COLUMNS)}) VALUES ({placeholders})",
                manifest_values(record),
            )
        cursor.execute("COMMIT")
    except Exception:
        cursor.execute("ROLLBACK")
        raise


@dataclass
class TripLoadResult:
    run_id: str = ""
    files_in_bucket: int = 0
    already_loaded: int = 0
    landed: int = 0
    loaded: int = 0
    failures: list[tuple[str, str]] = field(default_factory=list)
    rows_loaded: int = 0
    zip_bytes: int = 0
    csv_bytes: int = 0
    seconds_download: float = 0.0
    seconds_upload: float = 0.0
    seconds_copy: float = 0.0
    reconciliation: list[dict] = field(default_factory=list)

    @property
    def months_mismatched(self) -> list[dict]:
        return [row for row in self.reconciliation if row["difference"] != 0]


def load_trips(
    cursor,
    landing_root: str,
    min_month: str = FIRST_CURRENT_MONTH,
    max_files: int = 0,
    keep_csv: bool = False,
    fetch=None,
    log: Log = print,
) -> TripLoadResult:
    """Download new or republished months, upload them, COPY them into bronze and reconcile."""
    ensure_objects(cursor)
    cursor.execute(f"SELECT source_key, source_etag FROM {MANIFEST}")
    already = {row["source_key"]: row["source_etag"] for row in _rows(cursor)}

    started = time.time()
    landed = landing.land_new_files(
        volume_root=landing_root,
        already_landed=already,
        min_month=min_month,
        max_files=max_files,
        log=log,
        **({"fetch": fetch} if fetch else {}),
    )
    result = TripLoadResult(
        run_id=landed.run_id,
        files_in_bucket=landed.files_in_bucket,
        already_loaded=landed.already_landed,
        landed=len(landed.records),
        failures=list(landed.failures),
        seconds_download=round(time.time() - started, 1),
    )

    # Only files with exactly the expected 13-column header may go into this table.
    good = []
    for record in landed.records:
        if record["schema_version"] != "current" or record["header_signature"] != CURRENT_HEADER_SIGNATURE:
            result.failures.append((record["source_key"], f"unexpected header: {record['header_signature']}"))
        else:
            good.append(record)

    if good:
        started = time.time()
        staged = []
        for record in good:
            for path in record["csv_paths"]:
                cursor.execute(put_sql(path))
                staged.append(staged_name(path))
        result.seconds_upload = round(time.time() - started, 1)

        started = time.time()
        cursor.execute(copy_sql(staged, result.run_id))
        copy_rows = _rows(cursor)
        result.seconds_copy = round(time.time() - started, 1)
        result.rows_loaded = sum(int(row.get("rows_loaded") or 0) for row in copy_rows)
        log(f"COPY INTO {TRIPS_TABLE}: {len(copy_rows)} file(s), {result.rows_loaded:,} rows, {result.seconds_copy} s")

        record_in_manifest(cursor, good)
        result.loaded = len(good)
        result.zip_bytes = sum(r["source_size_bytes"] for r in good)
        result.csv_bytes = sum(r["csv_bytes"] for r in good)

        if not keep_csv:
            for record in good:
                for path in record["csv_paths"]:
                    if os.path.exists(path):
                        os.remove(path)

    cursor.execute(reconciliation_sql(min_month))
    result.reconciliation = _rows(cursor)
    return result


def bronze_totals(cursor) -> dict:
    cursor.execute(f"""
        SELECT COUNT(*) AS rows_total,
               COUNT(DISTINCT _source_file) AS files,
               COUNT(DISTINCT _source_month) AS months,
               MIN(_source_month) AS first_month,
               MAX(_source_month) AS last_month,
               SUM(IFF(ride_id IS NULL OR ride_id = '', 1, 0)) AS blank_ride_id
        FROM {TRIPS_TABLE}
    """)
    return _rows(cursor)[0]


# --------------------------------------------------------------------------- weather


@dataclass
class WeatherLoadResult:
    years_fetched: int = 0
    failures: list[tuple[int, str]] = field(default_factory=list)
    rows: int = 0
    first_day: Optional[str] = None
    last_day: Optional[str] = None
    seconds: float = 0.0


def weather_rows(weather_dir: str) -> list[tuple]:
    """All landed year files flattened to one row per day (file name only, no local path)."""
    rows: list[tuple] = []
    for name in sorted(os.listdir(weather_dir)):
        if name.endswith(".json"):
            with open(os.path.join(weather_dir, name), "rb") as handle:
                rows.extend(weather.flatten_daily(json.load(handle), name))
    days = [row[0] for row in rows]
    if len(days) != len(set(days)):
        raise RuntimeError("The landed weather files contain the same day more than once")
    return rows


def load_weather(
    cursor,
    landing_root: str,
    first_day: date = FIRST_WEATHER_DAY,
    fetch=None,
    batch_size: int = 1000,
    log: Log = print,
) -> WeatherLoadResult:
    """Fetch missing weather years, then rebuild the bronze weather table from all landed files."""
    started = time.time()
    ensure_objects(cursor)
    landed = weather.land_weather(
        volume_root=landing_root, first_day=first_day, log=log, **({"fetch": fetch} if fetch else {})
    )
    rows = weather_rows(os.path.join(landing_root, "weather"))
    if not rows:
        raise RuntimeError("No weather files were landed")

    columns = ", ".join(weather.WEATHER_ROW_COLUMNS)
    placeholders = ", ".join(["%s"] * len(weather.WEATHER_ROW_COLUMNS))
    cursor.execute("BEGIN")
    try:
        cursor.execute(f"DELETE FROM {WEATHER_TABLE}")
        for start in range(0, len(rows), batch_size):
            cursor.executemany(
                f"INSERT INTO {WEATHER_TABLE} ({columns}) VALUES ({placeholders})",
                rows[start:start + batch_size],
            )
        cursor.execute(f"UPDATE {WEATHER_TABLE} SET _ingested_at = SYSDATE()")
        cursor.execute("COMMIT")
    except Exception:
        cursor.execute("ROLLBACK")
        raise

    return WeatherLoadResult(
        years_fetched=len(landed.records),
        failures=list(landed.failures),
        rows=len(rows),
        first_day=rows[0][0],
        last_day=rows[-1][0],
        seconds=round(time.time() - started, 1),
    )
