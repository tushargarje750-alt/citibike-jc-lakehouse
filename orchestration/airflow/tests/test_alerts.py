"""Unit tests for the failure e-mail. A fake SMTP server stands in for Gmail."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from include import alerts

ENV = {
    "ALERT_EMAIL_TO": "me@example.com",
    "SMTP_HOST": "smtp.example.com",
    "SMTP_PORT": "587",
    "SMTP_USER": "sender@example.com",
    "SMTP_PASSWORD": "app-password",
}


def failed_context():
    ti = SimpleNamespace(dag_id="citibike_snowflake", task_id="dbt_test", run_id="manual__1",
                         try_number=3, log_url="http://localhost:8080/log")
    return {"task_instance": ti, "run_id": "manual__1", "exception": RuntimeError("2 tests failed")}


class FakeSMTP:
    sent = []
    fail_with = None

    def __init__(self, host, port, timeout):
        self.host, self.port = host, port
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self):
        self.calls.append("starttls")

    def login(self, user, password):
        if FakeSMTP.fail_with:
            raise FakeSMTP.fail_with
        self.calls.append(("login", user))

    def send_message(self, message):
        FakeSMTP.sent.append((self.host, self.port, self.calls, message))


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    FakeSMTP.sent, FakeSMTP.fail_with = [], None
    monkeypatch.setattr(alerts.smtplib, "SMTP", FakeSMTP)


def test_message_names_the_dag_task_run_and_error():
    message = alerts.build_message(failed_context(), "sender@example.com", "me@example.com")
    body = message.get_content()
    assert message["Subject"] == "[Airflow] citibike_snowflake.dbt_test failed"
    assert message["To"] == "me@example.com"
    for text in ("citibike_snowflake", "dbt_test", "manual__1", "Attempt:  3", "2 tests failed",
                 "http://localhost:8080/log"):
        assert text in body


def test_sends_one_email_over_tls():
    assert alerts.notify_failure(failed_context(), env=ENV) is True
    ((host, port, calls, message),) = FakeSMTP.sent
    assert (host, port) == ("smtp.example.com", 587)
    assert calls == ["starttls", ("login", "sender@example.com")]
    assert message["To"] == "me@example.com"


def test_missing_settings_send_nothing_and_do_not_raise():
    env = dict(ENV, SMTP_PASSWORD="")
    assert alerts.notify_failure(failed_context(), env=env) is False
    assert FakeSMTP.sent == []


def test_an_email_error_never_raises():
    FakeSMTP.fail_with = OSError("network down")
    assert alerts.notify_failure(failed_context(), env=ENV) is False


def test_works_with_a_minimal_context():
    assert alerts.notify_failure({}, env=ENV) is True
    message = FakeSMTP.sent[0][3]
    assert "(no exception recorded)" in message.get_content()
