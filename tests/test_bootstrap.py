import json
from datetime import timedelta

import pytest
from flask import Flask
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from buska_core.bootstrap import (
    configure_base,
    init_cors,
    register_health_routes,
    register_openapi_routes,
)
from buska_core.config import Settings
from buska_core.responses import list_envelope


@pytest.fixture()
def settings(monkeypatch):
    monkeypatch.delenv("FLASK_ENV", raising=False)
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    return Settings.load()


def test_configure_base_headers_only_by_default(settings):
    app = Flask(__name__)
    configure_base(app, settings)
    assert app.config["PROPAGATE_EXCEPTIONS"] is True
    assert app.config["JWT_ACCESS_TOKEN_EXPIRES"] == timedelta(hours=settings.JWT_EXPIRES_HOURS)
    assert app.config["MAX_CONTENT_LENGTH"] == 16 * 1024 * 1024
    assert app.config["SQLALCHEMY_DATABASE_URI"] == settings.SQLALCHEMY_DATABASE_URI
    assert "JWT_TOKEN_LOCATION" not in app.config
    assert app.config["RATELIMIT_DEFAULT"] == settings.RATELIMIT_DEFAULT
    assert app.config["RATELIMIT_KEY_SECRET"] == settings.RATELIMIT_KEY_SECRET
    assert app.config["RATELIMIT_HEADERS_ENABLED"] is True
    assert app.config["MAIL_SENDER_NAME"] == settings.MAIL_SENDER_NAME


def test_redis_socket_timeouts_only_for_redis_storage(settings):
    app = Flask(__name__)
    configure_base(app, settings)
    assert "RATELIMIT_STORAGE_OPTIONS" not in app.config  # memory:// by default

    settings.RATELIMIT_STORAGE_URI = "redis://localhost:6379/0"
    configure_base(app, settings)
    assert app.config["RATELIMIT_STORAGE_OPTIONS"]["socket_timeout"] == 1


def test_configure_base_cookie_mode(settings):
    app = Flask(__name__)
    configure_base(app, settings, jwt_cookies=True, max_content_length=1024)
    assert app.config["JWT_TOKEN_LOCATION"] == ["headers", "cookies"]
    assert app.config["JWT_COOKIE_CSRF_PROTECT"] is True
    assert app.config["JWT_COOKIE_SAMESITE"] == "Strict"
    assert app.config["JWT_COOKIE_SECURE"] is False  # development
    assert app.config["MAX_CONTENT_LENGTH"] == 1024


def test_init_cors_headers(settings):
    app = Flask(__name__)
    init_cors(
        app, settings, allow_headers=["Authorization", "X-Custom"], expose_headers=["X-Request-ID"]
    )

    @app.get("/x")
    def x():
        return "ok"

    client = app.test_client()
    pre = client.options(
        "/x",
        headers={
            "Origin": "http://a.test",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "X-Custom",
        },
    )
    assert "x-custom" in pre.headers["Access-Control-Allow-Headers"].lower()
    resp = client.get("/x", headers={"Origin": "http://a.test"})
    assert resp.headers["Access-Control-Expose-Headers"] == "X-Request-ID"


@pytest.mark.parametrize(
    ("origins", "credentials"),
    [("*", None), (["https://a.test", "*"], None), (["https://a.test"], "true")],
)
def test_init_cors_never_sends_credentials_with_wildcard(settings, origins, credentials):
    settings.CORS_ORIGINS = origins
    app = Flask(__name__)
    init_cors(app, settings)

    @app.get("/x")
    def x():
        return "ok"

    resp = app.test_client().get("/x", headers={"Origin": "https://a.test"})
    assert resp.headers.get("Access-Control-Allow-Origin") is not None
    assert resp.headers.get("Access-Control-Allow-Credentials") == credentials


def _health_client(ready_check):
    app = Flask(__name__)
    register_health_routes(app, service_name="svc", ready_check=ready_check, environment="test")
    return app.test_client()


def test_health():
    resp = _health_client(lambda: None).get("/health")
    assert resp.json == {"status": "ok", "service": "svc", "environment": "test"}


def test_ready_with_session_factory():
    engine = create_engine("sqlite://")
    resp = _health_client(lambda: Session(engine)).get("/ready")
    assert resp.status_code == 200
    assert resp.json == {"status": "ok", "ready": True}


def test_ready_failing_check_returns_503():
    def check():
        raise RuntimeError("db down")

    resp = _health_client(check).get("/ready")
    assert resp.status_code == 503
    assert resp.json == {"status": "error", "ready": False}


class _FakeApi:
    __schema__ = {"openapi": "3.0", "info": {"title": "Ação"}}


def test_openapi_route_and_cli(tmp_path):
    app = Flask(__name__)
    out = tmp_path / "openapi.json"
    register_openapi_routes(app, _FakeApi(), output_path=str(out))
    assert app.test_client().get("/openapi.json").json == _FakeApi.__schema__

    result = app.test_cli_runner().invoke(args=["export-openapi"])
    assert result.exit_code == 0, result.output
    assert json.loads(out.read_text(encoding="utf-8")) == _FakeApi.__schema__


def test_list_envelope():
    assert list_envelope([1, 2]) == {"items": [1, 2], "total": 2}
    assert list_envelope([]) == {"items": [], "total": 0}
