from datetime import UTC, datetime, timedelta

from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token, jwt_required

from buska_core.error_handlers import (
    issued_before_password_change,
    register_error_handlers,
    register_jwt_handlers,
)
from buska_core.exceptions import NotFoundError


def test_not_found_error_returns_404_with_error_contract(client):
    resp = client.get("/not-found")
    assert resp.status_code == 404
    body = resp.get_json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["error"]["message"] == "Rota não encontrada"
    assert "request_id" in body["error"]


def test_validation_error_includes_details(client):
    resp = client.get("/validation")
    assert resp.status_code == 400
    body = resp.get_json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["details"] == {"nome": "obrigatório"}


def test_forbidden_error_returns_403(client):
    resp = client.get("/forbidden")
    assert resp.status_code == 403
    assert resp.get_json()["error"]["code"] == "FORBIDDEN"


def test_unauthorized_error_returns_401(client):
    resp = client.get("/unauthorized")
    assert resp.status_code == 401
    assert resp.get_json()["error"]["code"] == "UNAUTHORIZED"


def test_conflict_error_includes_field(client):
    resp = client.get("/conflict")
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["error"]["code"] == "CONFLICT"
    assert body["error"]["field"] == "sigla"


def test_404_route_returns_http_error_contract(client):
    resp = client.get("/this-route-does-not-exist")
    assert resp.status_code == 404
    body = resp.get_json()
    assert body["error"]["code"] == "HTTP_ERROR"


def test_unhandled_exception_returns_500_without_leaking_details(client):
    resp = client.get("/boom")
    assert resp.status_code == 500
    body = resp.get_json()
    assert body["error"]["code"] == "INTERNAL_ERROR"
    assert "unexpected" not in body["error"]["message"]


def test_request_id_echoes_incoming_header(client):
    resp = client.get("/not-found", headers={"X-Request-ID": "abc-123"})
    assert resp.get_json()["error"]["request_id"] == "abc-123"


def test_jwt_missing_token_returns_401_with_reason(app):
    from flask_jwt_extended import jwt_required

    @app.route("/protected")
    @jwt_required()
    def protected():
        return {"ok": True}

    resp = app.test_client().get("/protected")
    assert resp.status_code == 401
    body = resp.get_json()
    assert body["error"]["code"] == "UNAUTHORIZED"
    assert "reason" in body["error"]["details"]


def test_app_error_5xx_hides_message_and_logs_it(client, caplog):
    resp = client.get("/app-500")
    assert resp.status_code == 503
    body = resp.get_json()
    assert body["error"]["code"] == "DB_DOWN"
    assert body["error"]["message"] == "Erro interno do servidor"
    assert "SELECT secret" in caplog.text


def test_http_exception_5xx_hides_description(client):
    resp = client.get("/abort-500")
    assert resp.status_code == 500
    assert "psycopg2" not in resp.get_json()["error"]["message"]


def _custom_app(**kwargs):
    app = Flask(__name__)
    register_error_handlers(app, **kwargs)

    @app.route("/boom")
    def boom():
        raise RuntimeError("x")

    @app.route("/nf")
    def nf():
        raise NotFoundError()

    return app.test_client()


def test_internal_error_message_is_customizable():
    resp = _custom_app(internal_error_message="Oops").get("/boom")
    assert resp.get_json()["error"]["message"] == "Oops"


def test_payload_hook_rewrites_every_body():
    seen = []

    def hook(payload, err, status):
        seen.append((type(err).__name__, status))
        payload["error"]["extra"] = True
        return payload

    client = _custom_app(payload_hook=hook)
    assert client.get("/nf").get_json()["error"]["extra"] is True
    assert client.get("/boom").get_json()["error"]["extra"] is True
    assert seen == [("NotFoundError", 404), ("RuntimeError", 500)]


def _jwt_app(is_revoked):
    app = Flask(__name__)
    app.config["JWT_SECRET_KEY"] = "test-secret-long-enough-for-hs256-key"
    register_error_handlers(app)
    register_jwt_handlers(JWTManager(app), is_revoked=is_revoked)

    @app.route("/protected")
    @jwt_required()
    def protected():
        return {"ok": True}

    with app.app_context():
        token = create_access_token(identity="user-1")
    return app.test_client(), {"Authorization": f"Bearer {token}"}


def test_jwt_is_revoked_rejects_token():
    client, headers = _jwt_app(lambda header, payload: True)
    resp = client.get("/protected", headers=headers)
    assert resp.status_code == 401
    assert resp.get_json()["error"]["code"] == "TOKEN_REVOKED"


def test_jwt_without_is_revoked_accepts_token():
    client, headers = _jwt_app(None)
    assert client.get("/protected", headers=headers).status_code == 200


def test_issued_before_password_change():
    changed = datetime(2026, 1, 1, 12, 0, 0, 900000, tzinfo=UTC)
    check = issued_before_password_change({"u1": changed, "u2": None}.get)
    ts = int(changed.timestamp())

    assert check({}, {"sub": "u1", "iat": ts - 1}) is True
    assert check({}, {"sub": "u1", "iat": ts}) is False  # same second as the change
    assert check({}, {"sub": "u2", "iat": 0}) is False


def test_issued_before_password_change_through_jwt():
    future = datetime.now(UTC) + timedelta(minutes=5)
    client, headers = _jwt_app(issued_before_password_change(lambda sub: future))
    assert client.get("/protected", headers=headers).status_code == 401


def test_issued_before_password_change_treats_naive_as_utc():
    aware = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    check = issued_before_password_change(lambda sub: aware.replace(tzinfo=None))
    ts = int(aware.timestamp())

    assert check({}, {"sub": "u1", "iat": ts - 1}) is True
    assert check({}, {"sub": "u1", "iat": ts}) is False
