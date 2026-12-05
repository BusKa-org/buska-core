"""Structured logging with request-id tracking and audit logging.

Personal data (client IP, e-mail) is left out of log records unless the
consumer opts in with ``log_pii=True`` (LGPD).
"""

import logging
import re
import sys
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from flask import Flask, Response, g, has_request_context, request
from flask.logging import default_handler
from pythonjsonlogger.json import JsonFormatter as _BaseJsonFormatter

NO_REQUEST_ID = "no-request-id"
MAX_REQUEST_ID_LENGTH = 128
_REQUEST_ID_RE = re.compile(rf"[A-Za-z0-9._:-]{{1,{MAX_REQUEST_ID_LENGTH}}}")


class RequestIdFilter(logging.Filter):
    def __init__(self, *, log_pii: bool = False) -> None:
        super().__init__()
        self.log_pii = log_pii

    def filter(self, record: logging.LogRecord) -> bool:
        in_request = has_request_context()
        record.request_id = getattr(g, "request_id", NO_REQUEST_ID) if in_request else NO_REQUEST_ID
        record.method = request.method if in_request else ""
        record.path = request.path if in_request else ""
        if self.log_pii:
            record.remote_addr = request.remote_addr if in_request else ""
        return True


class JsonFormatter(_BaseJsonFormatter):
    """Attributes set by RequestIdFilter or ``extra=`` are emitted by the base class."""

    def add_fields(
        self,
        log_record: dict[str, Any],
        record: logging.LogRecord,
        message_dict: dict[str, Any],
    ) -> None:
        super().add_fields(log_record, record, message_dict)

        log_record["timestamp"] = (
            datetime.fromtimestamp(record.created, UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        log_record["level"] = record.levelname
        log_record["logger"] = record.name


def setup_logging(
    app: Flask,
    *,
    app_logger_name: str = "app",
    noisy_loggers: Iterable[str] = ("werkzeug", "urllib3"),
    log_pii: bool = False,
) -> None:
    """Human-readable logs when app.config["DEBUG"] is set, JSON otherwise."""
    is_debug = app.config.get("DEBUG", False)
    log_level = logging.DEBUG if is_debug else logging.INFO

    formatter: logging.Formatter
    if is_debug:
        formatter = logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] %(name)s [%(request_id)s] %(method)s %(path)s - %(message)s",
            datefmt="%H:%M:%S",
        )
    else:
        formatter = JsonFormatter()

    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(log_level)
    console_handler.setFormatter(formatter)
    console_handler.addFilter(RequestIdFilter(log_pii=log_pii))
    root_logger.addHandler(console_handler)

    # Flask attaches default_handler if app.logger was touched before this; it
    # would print every app.logger line a second time next to the root handler.
    app.logger.removeHandler(default_handler)
    logging.getLogger(app_logger_name).setLevel(log_level)
    for name in noisy_loggers:
        logging.getLogger(name).setLevel(logging.WARNING)

    mode = "development (readable)" if is_debug else "production (JSON)"
    app.logger.info("Logging configured: %s", mode)


def setup_request_id_middleware(app: Flask) -> None:
    """Set g.request_id from X-Request-ID (or a new UUID) and echo it back."""

    @app.before_request
    def add_request_id() -> None:
        incoming = request.headers.get("X-Request-ID", "")
        # Client-controlled value that ends up in logs: bound size and charset.
        valid = _REQUEST_ID_RE.fullmatch(incoming) is not None
        g.request_id = incoming if valid else str(uuid.uuid4())

    @app.after_request
    def add_request_id_header(response: Response) -> Response:
        request_id = getattr(g, "request_id", None)
        if request_id:
            response.headers["X-Request-ID"] = request_id
        return response


class AuditLogger:
    def __init__(self, logger_name: str = "app.audit", *, log_pii: bool = False) -> None:
        self.logger = logging.getLogger(logger_name)
        self.log_pii = log_pii

    def log_auth(
        self,
        action: str,
        user_id: str | None = None,
        email: str | None = None,
        success: bool = True,
        details: dict[str, Any] | None = None,
    ) -> None:
        extra: dict[str, Any] = {
            "audit_type": "authentication",
            "action": action,
            "user_id": user_id,
            "success": success,
            "details": details or {},
        }
        if self.log_pii:
            extra["email"] = email

        if success:
            self.logger.info("Auth: %s", action, extra=extra)
        else:
            self.logger.warning("Auth failed: %s", action, extra=extra)

    def log_user_action(
        self,
        action: str,
        user_id: str,
        resource_type: str,
        resource_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        extra = {
            "audit_type": "user_action",
            "action": action,
            "user_id": user_id,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "details": details or {},
        }
        self.logger.info("%s %s", action.capitalize(), resource_type, extra=extra)

    def log_security_event(
        self,
        event_type: str,
        severity: str,
        user_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        extra = {
            "audit_type": "security",
            "event_type": event_type,
            "severity": severity,
            "user_id": user_id,
            "details": details or {},
        }
        if severity in ("high", "critical"):
            level = logging.ERROR
        elif severity == "medium":
            level = logging.WARNING
        else:
            level = logging.INFO
        self.logger.log(level, "Security: %s", event_type, extra=extra)
