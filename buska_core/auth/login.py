"""Generic e-mail + password login. App-specific gates (approval, consent...) go in pre_login_checks."""

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cache
from typing import Any

from flask_jwt_extended import create_access_token
from sqlalchemy.orm import Session

from buska_core.auth import lockout
from buska_core.auth.models import AuthUser, LoginAttempt
from buska_core.auth.passwords import hash_password, verify_password
from buska_core.auth.settings import AuthSettings
from buska_core.exceptions import RateLimitError, UnauthorizedError, ValidationError
from buska_core.validation import validate_email

logger = logging.getLogger(__name__)

MSG_INVALID_CREDENTIALS = "Credenciais inválidas"


@dataclass
class LoginResult:
    token: str
    user: Any


@cache
def _dummy_hash() -> str:
    return hash_password("buska-core-timing-equalizer")


def _audit(audit_logger: logging.Logger, success: bool, reason: str, user_id: Any = None) -> None:
    # Never the e-mail: it's personal data and the login key an attacker is probing.
    uid = str(user_id) if user_id is not None else None
    audit_logger.log(
        logging.INFO if success else logging.WARNING,
        "login success=%s reason=%s user_id=%s",
        success,
        reason,
        uid,
        extra={"action": "login", "success": success, "reason": reason, "user_id": uid},
    )


def login(
    session: Session,
    *,
    email: str | None,
    password: str | None,
    user_loader: Callable[[str], AuthUser | None],
    attempt_model: type[LoginAttempt],
    claims: Callable[[Any], dict[str, Any]] = lambda user: {},
    pre_login_checks: Iterable[Callable[[Any], None]] = (),
    audit_logger: logging.Logger = logger,
    settings: AuthSettings | None = None,
) -> LoginResult:
    """Check credentials and issue a JWT (identity = str(user.id), extra claims = claims(user)).

    Every credential failure raises the same UnauthorizedError. Each pre-login check runs only
    after the password matched and raises the app's own error to refuse the login.
    """
    settings = settings or AuthSettings()
    email = (email or "").strip()
    if not email or not password:
        _audit(audit_logger, False, "missing_credentials")
        raise UnauthorizedError(MSG_INVALID_CREDENTIALS)
    try:
        email = validate_email(email)
    except ValidationError:
        _audit(audit_logger, False, "invalid_email_format")
        raise UnauthorizedError(MSG_INVALID_CREDENTIALS)

    try:
        lockout.ensure_not_locked(session, attempt_model, email, settings)
    except RateLimitError:
        _audit(audit_logger, False, "locked")
        raise

    user = user_loader(email)
    if user is None:
        # Hash anyway so response time doesn't reveal whether the account exists.
        verify_password(_dummy_hash(), password)
        lockout.register_failure(session, attempt_model, email, settings)
        _audit(audit_logger, False, "user_not_found")
        raise UnauthorizedError(MSG_INVALID_CREDENTIALS)

    if not user.senha_hash:
        verify_password(_dummy_hash(), password)  # same timing as a real hash check
    if not verify_password(user.senha_hash, password):
        lockout.register_failure(session, attempt_model, email, settings)
        _audit(audit_logger, False, "invalid_password", user.id)
        raise UnauthorizedError(MSG_INVALID_CREDENTIALS)

    for check in pre_login_checks:
        try:
            check(user)
        except Exception as exc:
            _audit(audit_logger, False, f"pre_login_check:{type(exc).__name__}", user.id)
            raise

    lockout.clear_failures(session, attempt_model, email, settings)
    token = create_access_token(identity=str(user.id), additional_claims=claims(user))
    _audit(audit_logger, True, "ok", user.id)
    return LoginResult(token=token, user=user)
