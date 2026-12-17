"""Failure e-mail for Airflow tasks.

Uses plain smtplib, so it needs no Airflow provider and no Airflow connection. Settings come
from environment variables (orchestration/airflow/.env, git-ignored):

    ALERT_EMAIL_TO, SMTP_HOST, SMTP_PORT (default 587), SMTP_USER, SMTP_PASSWORD

Airflow calls notify_failure(context) when a task has failed for the last time (after all
retries). A problem with the e-mail itself is logged and never raised, so it cannot hide the
original task failure.
"""
from __future__ import annotations

import logging
import os
import smtplib
from email.message import EmailMessage
from typing import Mapping, Optional

log = logging.getLogger(__name__)

REQUIRED = ("ALERT_EMAIL_TO", "SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD")


def _get(obj, name: str, default="?"):
    value = getattr(obj, name, None)
    return default if value is None else value


def build_message(context: Mapping, sender: str, recipient: str) -> EmailMessage:
    """Subject and body describing which task failed, in which run, and why."""
    ti = context.get("task_instance") or context.get("ti")
    dag_id = _get(ti, "dag_id")
    task_id = _get(ti, "task_id")
    run_id = context.get("run_id") or _get(ti, "run_id")
    try_number = _get(ti, "try_number")
    log_url = _get(ti, "log_url", default="(not available)")
    exception = context.get("exception")

    message = EmailMessage()
    message["Subject"] = f"[Airflow] {dag_id}.{task_id} failed"
    message["From"] = sender
    message["To"] = recipient
    message.set_content(
        "\n".join(
            [
                "An Airflow task failed after all of its retries.",
                "",
                f"DAG:      {dag_id}",
                f"Task:     {task_id}",
                f"Run:      {run_id}",
                f"Attempt:  {try_number}",
                f"Error:    {exception!r}" if exception is not None else "Error:    (no exception recorded)",
                f"Log:      {log_url}",
            ]
        )
    )
    return message


def notify_failure(context: Mapping, env: Optional[Mapping[str, str]] = None) -> bool:
    """Send the failure e-mail. Returns True if it was sent; never raises."""
    env = os.environ if env is None else env
    missing = [name for name in REQUIRED if not env.get(name)]
    if missing:
        log.warning("Failure e-mail not sent: %s not set", ", ".join(missing))
        return False

    message = build_message(context, sender=env["SMTP_USER"], recipient=env["ALERT_EMAIL_TO"])
    try:
        with smtplib.SMTP(env["SMTP_HOST"], int(env.get("SMTP_PORT") or 587), timeout=30) as smtp:
            smtp.starttls()
            smtp.login(env["SMTP_USER"], env["SMTP_PASSWORD"])
            smtp.send_message(message)
    except Exception:  # an e-mail problem must not mask the task failure
        log.exception("Failure e-mail could not be sent")
        return False
    log.info("Failure e-mail sent: %s", message["Subject"])
    return True
