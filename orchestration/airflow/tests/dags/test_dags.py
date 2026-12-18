"""DAG tests: every file imports, and the pipeline DAG has the shape, retries, time limits and
alert it is supposed to have. Run with `astro dev pytest` (inside the Airflow image)."""
from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from datetime import timedelta

import pytest
from airflow.models import DagBag

from include.alerts import notify_failure


@contextmanager
def suppress_logging(namespace):
    logger = logging.getLogger(namespace)
    old_value = logger.disabled
    logger.disabled = True
    try:
        yield
    finally:
        logger.disabled = old_value


@pytest.fixture(scope="module")
def dag_bag():
    with suppress_logging("airflow"):
        return DagBag(dag_folder=os.path.join(os.path.dirname(__file__), "..", "..", "dags"))


def test_no_import_errors(dag_bag):
    assert dag_bag.import_errors == {}


def test_expected_dags(dag_bag):
    assert set(dag_bag.dag_ids) == {"citibike_snowflake", "alert_test"}


def test_pipeline_order(dag_bag):
    dag = dag_bag.dags["citibike_snowflake"]
    assert [t.task_id for t in dag.topological_sort()] == ["load_bronze", "dbt_run", "dbt_test", "monitor"]
    assert dag.get_task("load_bronze").downstream_task_ids == {"dbt_run"}
    assert dag.get_task("dbt_run").downstream_task_ids == {"dbt_test"}
    assert dag.get_task("dbt_test").downstream_task_ids == {"monitor"}


def test_pipeline_retries_timeouts_and_alert(dag_bag):
    dag = dag_bag.dags["citibike_snowflake"]
    assert dag.dagrun_timeout == timedelta(hours=1)
    assert dag.max_active_runs == 1
    assert dag.catchup is False
    for task in dag.tasks:
        if task.task_id == "monitor":
            assert task.retries == 0          # the checks give the same answer every time
        else:
            assert task.retries == 2, task.task_id
            assert task.retry_delay == timedelta(minutes=5), task.task_id
        assert task.execution_timeout is not None, task.task_id
        assert task.execution_timeout <= timedelta(minutes=30), task.task_id
        callbacks = task.on_failure_callback
        callbacks = callbacks if isinstance(callbacks, list) else [callbacks]
        assert notify_failure in callbacks, task.task_id


def test_pipeline_commands(dag_bag):
    dag = dag_bag.dags["citibike_snowflake"]
    load = dag.get_task("load_bronze").bash_command
    run = dag.get_task("dbt_run").bash_command
    test = dag.get_task("dbt_test").bash_command
    check = dag.get_task("monitor").bash_command
    assert "scripts/load_snowflake.py" in load
    assert "/bin/dbt run " in run and "--target snowflake" in run
    assert "/bin/dbt test " in test and "--target snowflake" in test
    for command in (load, run, test, check):
        assert command.startswith("set -euo pipefail;")   # any failing step fails the task
        assert "/usr/local/airflow/dbt_venv/bin/" in command


def test_monitor_takes_its_thresholds_from_run_parameters(dag_bag):
    dag = dag_bag.dags["citibike_snowflake"]
    command = dag.get_task("monitor").bash_command
    assert "scripts/monitor_snowflake.py" in command
    assert "{{ params.trips_fail_days }}" in command and "{{ params.weather_fail_days }}" in command
    assert dag.params["trips_fail_days"] == 62 and dag.params["weather_fail_days"] == 21


def test_every_dag_has_tags_and_an_owner(dag_bag):
    for dag_id, dag in dag_bag.dags.items():
        assert dag.tags, dag_id
        assert dag.default_args.get("owner") == "citibike", dag_id


def test_alert_test_dag_fails_once_without_retries(dag_bag):
    dag = dag_bag.dags["alert_test"]
    assert dag.schedule is None or str(dag.timetable.summary) in ("None", "Never")
    (task,) = dag.tasks
    assert task.retries == 0
    assert "exit 1" in task.bash_command
