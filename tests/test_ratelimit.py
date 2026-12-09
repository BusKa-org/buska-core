import pytest
from flask import Flask, request
from flask_jwt_extended import JWTManager, create_access_token
from flask_restx import Api, Resource

from buska_core.bootstrap import configure_base, register_health_routes
from buska_core.config import Settings
from buska_core.error_handlers import register_api_error_handlers, register_error_handlers
from buska_core.ratelimit import (
    RateLimiter,
    client_key,
    config_limit,
    email_key,
    email_or_token_key,
    hash_key,
    ip_key,
    token_key,
)


@pytest.fixture()
def app(monkeypatch):
    monkeypatch.delenv("FLASK_ENV", raising=False)
    monkeypatch.delenv("RATELIMIT_KEY_SECRET", raising=False)
    app = Flask(__name__)
    configure_base(app, Settings.load())
    app.config.update(
        JWT_SECRET_KEY="j" * 32, RATELIMIT_DEFAULT="3 per minute", RATELIMIT_AUTH="2 per minute"
    )
    JWTManager(app)
    register_error_handlers(app)
    register_health_routes(app, service_name="test", ready_check=lambda: None)
    limiter = RateLimiter()
    auth_limit = config_limit("RATELIMIT_AUTH")

    @app.route("/plain", methods=["GET", "OPTIONS"])
    def plain():
        return "ok"

    @app.post("/login")
    @limiter.limit(auth_limit, key_func=email_key, per_method=True)
    def login():
        return "ok"

    @app.post("/login-ip")
    @limiter.limit(auth_limit, key_func=email_key, per_method=True)
    @limiter.limit(auth_limit, key_func=ip_key, per_method=True)
    def login_ip():
        return "ok"

    api = Api(app, doc=False)
    register_api_error_handlers(api)

    @api.route("/api/consent/<token>")
    class Consent(Resource):
        decorators = [limiter.limit(auth_limit, key_func=token_key, per_method=True)]

        def get(self, token):
            return {"ok": True}

    limiter.init_app(app)
    return app


@pytest.fixture()
def client(app):
    return app.test_client()


def assert_429(resp):
    assert resp.status_code == 429
    body = resp.get_json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == "RATE_LIMITED"
    assert body["error"]["details"]["limit"]
    assert int(resp.headers["Retry-After"]) > 0


def test_default_limit_answers_429_in_error_contract(client):
    for _ in range(3):
        assert client.get("/plain").status_code == 200
    assert_429(client.get("/plain"))


def test_restx_resource_answers_the_same_429(client):
    for _ in range(2):
        assert client.get("/api/consent/abc").status_code == 200
    assert_429(client.get("/api/consent/abc"))
    assert client.get("/api/consent/other").status_code == 200


def test_payload_hook_applies_to_429():
    app = Flask(__name__)
    app.config.update(RATELIMIT_DEFAULT="1 per minute", RATELIMIT_STORAGE_URI="memory://")
    app.config["JWT_SECRET_KEY"] = "k"

    def hook(payload, err, status):
        return {**payload, "status": status}

    register_error_handlers(app, payload_hook=hook)
    RateLimiter(app=app)
    app.add_url_rule("/x", "x", lambda: "ok")
    client = app.test_client()
    client.get("/x")
    assert client.get("/x").get_json()["status"] == 429


def test_login_counts_per_normalized_email_not_ip(client):
    for ip in ("10.0.0.1", "10.0.0.2"):
        client.post("/login", json={"email": "A@x.com"}, environ_base={"REMOTE_ADDR": ip})
    blocked = client.post(
        "/login", json={"email": " a@X.com "}, environ_base={"REMOTE_ADDR": "10.0.0.3"}
    )
    other = client.post(
        "/login", json={"email": "b@x.com"}, environ_base={"REMOTE_ADDR": "10.0.0.1"}
    )
    assert_429(blocked)
    assert other.status_code == 200


def test_stacked_ip_limit_stops_email_rotation(client):
    ip = {"REMOTE_ADDR": "10.0.0.7"}
    for n in range(2):
        assert (
            client.post("/login-ip", json={"email": f"{n}@x.com"}, environ_base=ip).status_code
            == 200
        )
    assert_429(client.post("/login-ip", json={"email": "new@x.com"}, environ_base=ip))


def test_disabled_flag_preflight_and_health_are_exempt(app, client):
    for _ in range(5):
        assert client.get("/health").status_code == 200
        assert client.options("/plain").status_code == 200
    assert client.get("/plain").status_code == 200

    app.config["RATELIMIT_ENABLED"] = False
    for _ in range(5):
        assert client.get("/plain").status_code == 200


@pytest.mark.parametrize(
    "kwargs",
    [
        {"data": "not json", "content_type": "application/json"},
        {"data": "email=a@x.com", "content_type": "text/plain"},
        {"json": ["a@x.com"]},
        {"json": {"email": 123}},
        {"json": {"email": "no-at-sign"}},
        {"json": {"email": "a" * 300 + "@x.com"}},
    ],
)
def test_body_without_valid_email_shares_one_bucket(app, kwargs):
    with app.test_request_context("/login", method="POST", **kwargs):
        assert email_key() == "no-email"


def test_email_key_is_hmac_and_keeps_the_body(app):
    with app.test_request_context("/login", method="POST", json={"email": " A@X.com "}):
        key = email_key()
        assert key == f"email:{hash_key('a@x.com')}"
        assert "a@x.com" not in key.lower()
        assert request.get_json() == {"email": " A@X.com "}


def test_token_key_reads_path_then_body_never_query(app):
    with app.test_request_context("/api/consent/secret-token"):
        path_key = token_key()
        assert path_key == f"token:{hash_key('secret-token')}"
    assert "secret-token" not in path_key
    with app.test_request_context("/reset", method="POST", json={"token": "secret-token"}):
        assert token_key() == path_key
        assert email_or_token_key() == path_key
    with app.test_request_context("/reset?token=abc", method="POST", json={}):
        assert email_or_token_key() == "no-token"
    with app.test_request_context("/reset", method="POST", json={"token": "x" * 513}):
        assert token_key() == "no-token"


def test_email_or_token_prefers_email(app):
    with app.test_request_context("/reset", method="POST", json={"email": "a@x.com", "token": "t"}):
        assert email_or_token_key() == f"email:{hash_key('a@x.com')}"


def test_client_key_uses_jwt_identity_else_hashed_ip(app):
    with app.app_context():
        token = create_access_token(identity="user-1")
    with app.test_request_context("/plain", headers={"Authorization": f"Bearer {token}"}):
        assert client_key() == "user:user-1"
    with app.test_request_context(
        "/plain",
        headers={"Authorization": "Bearer not-a-jwt"},
        environ_base={"REMOTE_ADDR": "10.0.0.9"},
    ):
        key = client_key()
    assert key == f"ip:{hash_key_in(app, '10.0.0.9')}"
    assert "10.0.0.9" not in key


def hash_key_in(app, value):
    with app.app_context():
        return hash_key(value)


def test_hash_key_uses_own_secret_falling_back_to_jwt_secret(app):
    app.config["RATELIMIT_KEY_SECRET"] = app.config["JWT_SECRET_KEY"]
    with_jwt_secret = hash_key_in(app, "a@x.com")
    app.config["RATELIMIT_KEY_SECRET"] = "another-secret"
    assert hash_key_in(app, "a@x.com") != with_jwt_secret
    del app.config["RATELIMIT_KEY_SECRET"]
    assert hash_key_in(app, "a@x.com") == with_jwt_secret


@pytest.mark.parametrize("revoked", [True, False])
def test_client_key_keys_revoked_token_by_ip(app, revoked):
    with app.app_context():
        token = create_access_token(identity="user-1")
    seen = []

    def is_revoked(header, payload):
        seen.append(payload["sub"])
        return revoked

    with app.test_request_context(
        "/plain",
        headers={"Authorization": f"Bearer {token}"},
        environ_base={"REMOTE_ADDR": "10.0.0.9"},
    ):
        key = client_key(is_revoked)
        assert client_key(is_revoked) == key  # second limit, same request: no second check
    assert seen == ["user-1"]
    assert key == (f"ip:{hash_key_in(app, '10.0.0.9')}" if revoked else "user:user-1")


def test_rate_limiter_passes_is_revoked_to_default_key(app):
    with app.app_context():
        token = create_access_token(identity="user-1")
    limiter = RateLimiter(is_revoked=lambda h, p: True)
    with app.test_request_context(
        "/plain",
        headers={"Authorization": f"Bearer {token}"},
        environ_base={"REMOTE_ADDR": "10.0.0.9"},
    ):
        assert limiter._key_func() == f"ip:{hash_key_in(app, '10.0.0.9')}"
    assert RateLimiter()._key_func is client_key
