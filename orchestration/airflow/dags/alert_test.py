"""
## Alert test

Fails on purpose, once, so you can check that the failure e-mail arrives. Never scheduled;
start it by hand with the ▶ button. It touches no data and uses no Snowflake credits.
"""
from __future__ import annotations

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

from include.alerts import notify_failure

with DAG(
    dag_id="alert_test",
    description="Fails on purpose to test the failure e-mail",
    schedule=None,
    start_date=pendulum.datetime(2026, 12, 1, tz="America/New_York"),
    catchup=False,
    default_args={"owner": "citibike", "retries": 0, "on_failure_callback": notify_failure},
    tags=["citibike", "test"],
    doc_md=__doc__,
) as dag:
    BashOperator(
        task_id="fail_on_purpose",
        bash_command="echo 'This task fails on purpose to test the alert e-mail.'; exit 1",
    )
