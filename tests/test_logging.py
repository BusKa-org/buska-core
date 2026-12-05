import json
import logging

import pytest
from flask import Flask, g

from buska_core.logging import (
    AuditLogger,
    JsonFormatter,
    RequestIdFilter,
    setup_logging,
    setup_request_id_middleware,
)


def _format(*, log_pii=False):
    record = logging.LogRecord("app.test", logging.INFO, __file__, 1, "hello", None, None)
    RequestIdFilter(log_pii=log_pii).filter(record)
    return json.loads(JsonFormatter().format(record))


def test_json_timestamp_is_utc_with_single_z():
    out = _format()
    assert out["timestamp"].endswith("Z")
    assert "+00:00" not in out["timestamp"]
    assert out["level"] == "INFO"
    assert out["logger"] == "app.test"
    assert out["request_id"] == "no-request-id"


@pytest.mark.parametrize("log_pii", [False, True])
def test_remote_addr_only_with_log_pii(log_pii):
    app = Flask(__name__)
    with app.test_request_context("/x", environ_base={"REMOTE_ADDR": "10.0.0.1"}):
        g.request_id = "rid-1"
        out = _format(log_pii=log_pii)
    assert out["request_id"] == "rid-1"
    assert out["path"] == "/x"
    assert out["method"] == "GET"
    assert ("remote_addr" in out) is log_pii


@pytest.fixture()
def client():
    app = Flask(__name__)
    setup_request_id_middleware(app)

    @app.get("/rid")
    def rid():
        return g.request_id

    return app.test_client()


def test_request_id_is_propagated(client):
    resp = client.get("/rid", headers={"X-Request-ID": "abc"})
    assert resp.text == "abc"
    assert resp.headers["X-Request-ID"] == "abc"


@pytest.mark.parametrize("header", [None, "x" * 500])
def test_request_id_generated_when_missing_or_oversized(client, header):
    headers = {"X-Request-ID": header} if header else {}
    resp = client.get("/rid", headers=headers)
    assert len(resp.text) == 36
    assert resp.headers["X-Request-ID"] == resp.text


def test_setup_logging_levels():
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    try:
        app = Flask(__name__)
        app.config["DEBUG"] = False
        setup_logging(app, app_logger_name="myapp", noisy_loggers=["noisy.lib"])
        assert isinstance(root.handlers[0].formatter, JsonFormatter)
        assert logging.getLogger("myapp").level == logging.INFO
        assert logging.getLogger("noisy.lib").level == logging.WARNING
    finally:
        root.handlers[:] = saved[0]
        root.setLevel(saved[1])


@pytest.mark.parametrize("log_pii", [False, True])
def test_audit_auth_email_is_opt_in(caplog, log_pii):
    audit = AuditLogger("test.audit", log_pii=log_pii)
    with caplog.at_level(logging.INFO, logger="test.audit"):
        audit.log_auth("login", user_id="u1", email="a@b.com")
    record = caplog.records[-1]
    assert record.user_id == "u1"
    assert hasattr(record, "email") is log_pii


@pytest.mark.parametrize(
    ("severity", "level"),
    [("critical", logging.ERROR), ("medium", logging.WARNING), ("low", logging.INFO)],
)
def test_audit_security_event_level(caplog, severity, level):
    with caplog.at_level(logging.INFO, logger="test.audit"):
        AuditLogger("test.audit").log_security_event("brute_force", severity)
    assert caplog.records[-1].levelno == level
