"""Generic helpers an app factory calls. The factory itself stays in each app."""

import json
import logging
import os
from collections.abc import Callable, Sequence
from datetime import timedelta
from typing import Any

import click
from flask import Flask, Response, jsonify
from flask_cors import CORS
from sqlalchemy import text
from sqlalchemy.orm import Session, scoped_session

from buska_core.config import Settings

logger = logging.getLogger(__name__)

DEFAULT_MAX_CONTENT_LENGTH = 16 * 1024 * 1024
DEFAULT_CORS_ALLOW_HEADERS = ("Content-Type", "Authorization", "X-CSRF-TOKEN")
DEFAULT_CORS_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")


def configure_base(
    app: Flask,
    settings: Settings,
    *,
    jwt_cookies: bool = False,
    max_content_length: int | None = DEFAULT_MAX_CONTENT_LENGTH,
) -> None:
    """Apply the app.config keys every BusKá app sets the same way.

    jwt_cookies=True accepts the JWT from an httpOnly cookie as well as the
    Authorization header, with double-submit CSRF and SameSite=Strict.
    """
    app.config["SQLALCHEMY_DATABASE_URI"] = settings.SQLALCHEMY_DATABASE_URI
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["JWT_SECRET_KEY"] = settings.JWT_SECRET_KEY
    app.config["JWT_ACCESS_TOKEN_EXPIRES"] = timedelta(hours=settings.JWT_EXPIRES_HOURS)
    app.config["DEBUG"] = settings.DEBUG

    if jwt_cookies:
        app.config["JWT_TOKEN_LOCATION"] = ["headers", "cookies"]
        app.config["JWT_COOKIE_SECURE"] = not settings.DEBUG
        app.config["JWT_COOKIE_SAMESITE"] = "Strict"
        app.config["JWT_COOKIE_CSRF_PROTECT"] = True

    # flask-restx answers a generic 500 for exceptions raised in Resources
    # unless PROPAGATE_EXCEPTIONS is true; only then do the app's
    # errorhandlers (register_error_handlers) see them.
    app.config["PROPAGATE_EXCEPTIONS"] = True

    app.config["MAIL_SERVER"] = settings.MAIL_SERVER
    app.config["MAIL_PORT"] = settings.MAIL_PORT
    app.config["MAIL_USERNAME"] = settings.MAIL_USERNAME
    app.config["MAIL_SENDER_NAME"] = settings.MAIL_SENDER_NAME
    app.config["MAIL_PASSWORD"] = settings.MAIL_PASSWORD
    app.config["MAIL_USE_TLS"] = settings.MAIL_USE_TLS
    app.config["FRONTEND_URL"] = settings.FRONTEND_URL
    app.config["MAX_CONTENT_LENGTH"] = max_content_length

    app.config["RATELIMIT_ENABLED"] = settings.RATELIMIT_ENABLED
    app.config["RATELIMIT_STORAGE_URI"] = settings.RATELIMIT_STORAGE_URI
    app.config["RATELIMIT_DEFAULT"] = settings.RATELIMIT_DEFAULT
    app.config["RATELIMIT_AUTH"] = settings.RATELIMIT_AUTH
    app.config["RATELIMIT_SENSITIVE"] = settings.RATELIMIT_SENSITIVE
    app.config["RATELIMIT_REALTIME"] = settings.RATELIMIT_REALTIME
    app.config["RATELIMIT_KEY_SECRET"] = settings.RATELIMIT_KEY_SECRET
    app.config["RATELIMIT_HEADERS_ENABLED"] = True
    # If Redis goes down, each worker counts in memory (logged) until it answers again.
    app.config["RATELIMIT_IN_MEMORY_FALLBACK_ENABLED"] = True
    app.config["RATELIMIT_SWALLOW_ERRORS"] = True
    if "redis" in settings.RATELIMIT_STORAGE_URI.split("://", 1)[0]:
        # redis-py kwargs: memcached/mongodb clients reject them.
        app.config["RATELIMIT_STORAGE_OPTIONS"] = {
            "socket_connect_timeout": 1,
            "socket_timeout": 1,
        }


def init_cors(
    app: Flask,
    settings: Settings,
    *,
    allow_headers: Sequence[str] = DEFAULT_CORS_ALLOW_HEADERS,
    expose_headers: Sequence[str] = (),
    methods: Sequence[str] = DEFAULT_CORS_METHODS,
    max_age: int = 86400,
) -> None:
    # Browsers reject credentials with a wildcard origin; headers-only (Bearer) auth still works.
    CORS(
        app,
        origins=settings.CORS_ORIGINS,
        supports_credentials="*" not in settings.CORS_ORIGINS,
        allow_headers=list(allow_headers),
        expose_headers=list(expose_headers),
        methods=list(methods),
        max_age=max_age,
    )


def register_health_routes(
    app: Flask,
    *,
    service_name: str,
    ready_check: Callable[[], Any],
    environment: str | None = None,
) -> None:
    """/health (liveness) and /ready (readiness).

    ready_check is either a session factory (e.g. Flask-SQLAlchemy's
    ``db.session``), in which case /ready runs ``SELECT 1`` on the session it
    returns, or any callable that raises when the app isn't ready.
    """

    @app.get("/health")
    def health() -> tuple[Response, int]:
        body: dict[str, Any] = {"status": "ok", "service": service_name}
        if environment is not None:
            body["environment"] = environment
        return jsonify(body), 200

    @app.get("/ready")
    def ready() -> tuple[Response, int]:
        try:
            result = ready_check()
            if isinstance(result, (Session, scoped_session)):
                result.execute(text("SELECT 1"))
            return jsonify(status="ok", ready=True), 200
        except Exception:
            logger.error("Readiness check failed", exc_info=True)
            return jsonify(status="error", ready=False), 503


def register_openapi_routes(
    app: Flask, api: Any, *, output_path: str = "docs/openapi.json"
) -> None:
    """GET /openapi.json and the ``flask export-openapi`` command for a flask-restx Api."""

    @app.route("/openapi.json")
    def openapi_spec() -> Response:
        return jsonify(api.__schema__)

    @app.cli.command("export-openapi")
    def export_openapi() -> None:
        """Export the OpenAPI specification to a JSON file."""
        with app.test_request_context():
            spec = api.__schema__
        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(spec, f, indent=2, ensure_ascii=False)
        click.echo(f"OpenAPI spec exported to {output_path}")
