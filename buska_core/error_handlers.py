import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from flask import g, jsonify, request
from flask_jwt_extended import JWTManager
from flask_limiter.errors import RateLimitExceeded
from marshmallow.exceptions import ValidationError as MarshmallowValidationError
from werkzeug.exceptions import HTTPException

from buska_core.exceptions import AppError, ValidationError

logger = logging.getLogger(__name__)

INTERNAL_ERROR_MESSAGE = "Erro interno do servidor"
RATE_LIMITED_MESSAGE = "Muitas requisições. Tente novamente em instantes."

PayloadHook = Callable[[dict[str, Any], Exception, int], dict[str, Any]]
IsRevoked = Callable[[dict[str, Any], dict[str, Any]], bool]


def _request_id() -> str | None:
    rid = getattr(g, "request_id", None)
    if isinstance(rid, str):
        return rid

    header = request.headers.get("X-Request-ID")
    if isinstance(header, str):
        return header

    return None


def _error_payload(*, code: str, message: str, details: Any | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
            "request_id": _request_id(),
        }
    }
    if details is not None:
        payload["error"]["details"] = details
    return payload


def _rate_limited_payload(err: RateLimitExceeded, payload_hook: PayloadHook | None):
    # Flask-Limiter adds Retry-After later, in after_request.
    payload = _error_payload(
        code="RATE_LIMITED", message=RATE_LIMITED_MESSAGE, details={"limit": err.description}
    )
    if payload_hook is not None:
        payload = payload_hook(payload, err, 429)
    return payload


def register_api_error_handlers(api, *, payload_hook: PayloadHook | None = None) -> None:
    """Register the 429 on a flask-restx `Api`: it answers HTTPExceptions raised in
    Resources itself, so per-route limits never reach the app's handler.
    """

    @api.errorhandler(RateLimitExceeded)
    def handle_rate_limited(err: RateLimitExceeded):
        payload = _rate_limited_payload(err, payload_hook)
        # restx sends err.data as the body when set and adds a top-level "message"
        # to the returned dict; returning a copy keeps one shape.
        err.data = payload  # type: ignore[attr-defined]
        return dict(payload), 429


def register_error_handlers(
    app,
    *,
    internal_error_message: str = INTERNAL_ERROR_MESSAGE,
    payload_hook: PayloadHook | None = None,
) -> None:
    """
    Registers a single, consistent error contract for the whole API.
    Do NOT duplicate handlers in create_app.

    Any error with status >= 500 answers with `internal_error_message` instead
    of its own text (which may carry SQL or other internals); the detail is logged.
    `payload_hook(payload, err, status)` may rewrite every body before it is sent.

    With Flask-RESTX, set `PROPAGATE_EXCEPTIONS = True`: otherwise RESTX answers
    errors raised inside Resources with its own 500 and these handlers never run.
    """

    def respond(payload: dict[str, Any], err: Exception, status: int):
        if payload_hook is not None:
            payload = payload_hook(payload, err, status)
        return jsonify(payload), status

    @app.errorhandler(AppError)
    def handle_app_error(err: AppError):
        if err.status_code >= 500:
            logger.error(
                "Application error code=%s status=%s path=%s method=%s request_id=%s: %s",
                err.code,
                err.status_code,
                request.path,
                request.method,
                _request_id(),
                err.message,
                exc_info=err,
            )
            payload = _error_payload(code=err.code, message=internal_error_message)
            return respond(payload, err, err.status_code)

        logger.warning(
            "Application error code=%s status=%s path=%s method=%s request_id=%s",
            err.code,
            err.status_code,
            request.path,
            request.method,
            _request_id(),
            extra={
                "code": err.code,
                "status": err.status_code,
                "path": request.path,
                "method": request.method,
                "request_id": _request_id(),
                "details": getattr(err, "details", None),
            },
        )

        details = None
        if isinstance(err, ValidationError):
            details = err.details or None

        payload = _error_payload(code=err.code, message=err.message, details=details)
        if getattr(err, "field", None):
            payload["error"]["field"] = err.field

        return respond(payload, err, err.status_code)

    @app.errorhandler(MarshmallowValidationError)
    def handle_marshmallow_validation_error(err: MarshmallowValidationError):
        # Marshmallow puts field errors in err.messages (dict) and optional info in err.valid_data
        details = err.messages if hasattr(err, "messages") else None

        logger.warning(
            "Marshmallow validation error path=%s method=%s request_id=%s",
            request.path,
            request.method,
            _request_id(),
            extra={
                "code": "VALIDATION_ERROR",
                "status": 400,
                "path": request.path,
                "method": request.method,
                "request_id": _request_id(),
                "details": details,
            },
        )

        payload = _error_payload(
            code="VALIDATION_ERROR", message="Erro de validação", details=details
        )
        return respond(payload, err, 400)

    @app.errorhandler(RateLimitExceeded)
    def handle_rate_limited(err: RateLimitExceeded):
        return jsonify(_rate_limited_payload(err, payload_hook)), 429

    @app.errorhandler(HTTPException)
    def handle_http_exception(err: HTTPException):
        code = "HTTP_ERROR"
        status = err.code or 500
        message = err.description or "Erro HTTP"
        if status >= 500:
            logger.error(
                "HTTP exception status=%s path=%s method=%s request_id=%s: %s",
                status,
                request.path,
                request.method,
                _request_id(),
                message,
            )
            message = internal_error_message
        else:
            logger.warning(
                "HTTP exception",
                extra={
                    "code": code,
                    "status": status,
                    "path": request.path,
                    "method": request.method,
                    "request_id": _request_id(),
                },
            )

        return respond(_error_payload(code=code, message=message), err, status)

    @app.errorhandler(Exception)
    def handle_unexpected_error(err: Exception):
        logger.exception(
            "Unhandled exception path=%s method=%s request_id=%s",
            request.path,
            request.method,
            _request_id(),
            extra={
                "path": request.path,
                "method": request.method,
                "request_id": _request_id(),
            },
        )

        payload = _error_payload(code="INTERNAL_ERROR", message=internal_error_message)
        return respond(payload, err, 500)


def issued_before_password_change(
    password_changed_at: Callable[[Any], datetime | None],
) -> IsRevoked:
    """Build an `is_revoked` check that rejects tokens issued before the user's last
    password change. `password_changed_at(sub)` returns that (timezone-aware) moment,
    or None. Compose it with app-specific rules, e.g. `lambda h, p: check(h, p) or ...`.
    """

    def is_revoked(jwt_header: dict[str, Any], jwt_payload: dict[str, Any]) -> bool:
        changed_at = password_changed_at(jwt_payload["sub"])
        if changed_at is None:
            return False
        if changed_at.tzinfo is None:  # naive DB columns hold UTC; .timestamp() would assume local
            changed_at = changed_at.replace(tzinfo=UTC)
        # Whole seconds: the token issued in the same request as the change stays valid.
        return int(jwt_payload.get("iat", 0)) < int(changed_at.timestamp())

    return is_revoked


def register_jwt_handlers(jwt: JWTManager, *, is_revoked: IsRevoked | None = None) -> None:
    if is_revoked is not None:
        jwt.token_in_blocklist_loader(is_revoked)

    @jwt.unauthorized_loader
    def missing_token(reason: str):
        return (
            jsonify(
                _error_payload(
                    code="UNAUTHORIZED", message="Não autenticado", details={"reason": reason}
                )
            ),
            401,
        )

    @jwt.invalid_token_loader
    def invalid_token(reason: str):
        return (
            jsonify(
                _error_payload(
                    code="INVALID_TOKEN", message="Token inválido", details={"reason": reason}
                )
            ),
            422,
        )

    @jwt.expired_token_loader
    def expired_token(jwt_header, jwt_payload):
        return jsonify(_error_payload(code="TOKEN_EXPIRED", message="Token expirado")), 401

    @jwt.revoked_token_loader
    def revoked_token(jwt_header, jwt_payload):
        return jsonify(_error_payload(code="TOKEN_REVOKED", message="Token revogado")), 401
