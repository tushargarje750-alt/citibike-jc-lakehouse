"""
## Citi Bike JC — Snowflake pipeline

Loads new Citi Bike Jersey City trip files and the daily weather into Snowflake bronze, then
builds and tests the dbt project on the Snowflake target:

    load_bronze  >>  dbt_run  >>  dbt_test  >>  monitor

- **load_bronze** runs `scripts/load_snowflake.py`. It loads only months that are new or were
  republished, and fails if any month's row count in bronze differs from the downloaded file.
- **dbt_run** builds the 13 models (silver and gold) with `--target snowflake`.
- **dbt_test** runs the 73 data tests and the unit test.
- **monitor** runs `scripts/monitor_snowflake.py`: data freshness and row-count checks. It fails
  (and so sends the alert e-mail) when a check fails. It is not retried: the checks give the same
  answer every time. The thresholds are run parameters, so a run started with, for example,
  `trips_fail_days = 5` fails on purpose to test the alert.

Every other task is retried twice, five minutes apart, and has its own time limit; the whole run is
limited to one hour. When a task fails for the last time an e-mail is sent (`include/alerts.py`).

The repo is mounted at `/usr/local/airflow/repo` and the Snowflake key folder at
`/usr/local/airflow/snowflake_keys` (see `docker-compose.override.yml`).
"""
from __future__ import annotations

from datetime import timedelta

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Param

from include.alerts import notify_failure

REPO = "/usr/local/airflow/repo"
VENV_BIN = "/usr/local/airflow/dbt_venv/bin"

# dbt keeps its run files in /tmp so a run inside Airflow never touches dbt/target on the Mac.
DBT_FLAGS = "--target snowflake --profiles-dir . --target-path /tmp/dbt/target --log-path /tmp/dbt/logs"

default_args = {
    "owner": "citibike",
    "retries": 2,
    "retry_delay": timedelta(minutes=5),
    "on_failure_callback": notify_failure,
}

with DAG(
    dag_id="citibike_snowflake",
    description="Load Citi Bike JC trips and weather into Snowflake, then dbt run and dbt test",
    schedule="0 7 * * 1",  # Mondays 07:00 New York time, an hour after the Databricks job
    start_date=pendulum.datetime(2026, 12, 1, tz="America/New_York"),
    catchup=False,
    max_active_runs=1,
    dagrun_timeout=timedelta(hours=1),
    default_args=default_args,
    tags=["citibike", "snowflake", "dbt"],
    doc_md=__doc__,
    params={
        "trips_fail_days": Param(62, type="integer", minimum=1,
                                 description="Fail when the newest trip day is older than this many days."),
        "weather_fail_days": Param(21, type="integer", minimum=1,
                                   description="Fail when the newest weather day is older than this many days."),
    },
) as dag:
    load_bronze = BashOperator(
        task_id="load_bronze",
        bash_command=f"set -euo pipefail; cd {REPO} && {VENV_BIN}/python scripts/load_snowflake.py",
        execution_timeout=timedelta(minutes=30),
    )

    dbt_run = BashOperator(
        task_id="dbt_run",
        bash_command=f"set -euo pipefail; cd {REPO}/dbt && {VENV_BIN}/dbt run {DBT_FLAGS}",
        execution_timeout=timedelta(minutes=20),
    )

    dbt_test = BashOperator(
        task_id="dbt_test",
        bash_command=f"set -euo pipefail; cd {REPO}/dbt && {VENV_BIN}/dbt test {DBT_FLAGS}",
        execution_timeout=timedelta(minutes=15),
    )

    monitor = BashOperator(
        task_id="monitor",
        bash_command=(
            f"set -euo pipefail; cd {REPO} && {VENV_BIN}/python scripts/monitor_snowflake.py"
            " --trips-fail-days {{ params.trips_fail_days }}"
            " --weather-fail-days {{ params.weather_fail_days }}"
        ),
        retries=0,
        execution_timeout=timedelta(minutes=10),
    )

    load_bronze >> dbt_run >> dbt_test >> monitor
