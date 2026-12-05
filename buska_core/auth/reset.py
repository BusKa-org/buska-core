"""Forgot-password flow: single-use, expiring tokens stored only as a SHA-256 hash."""

import hashlib
import logging
import secrets
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from buska_core.auth import lockout
from buska_core.auth.models import AuthUser, LoginAttempt, PasswordResetToken, as_utc, utcnow
from buska_core.auth.passwords import hash_password, validate_new_password
from buska_core.auth.settings import AuthSettings
from buska_core.exceptions import ValidationError
from buska_core.transaction import transactional
from buska_core.validation import validate_email

logger = logging.getLogger(__name__)

MSG_INVALID_EMAIL = "Formato de email inválido"
MSG_INVALID_LINK = "Link inválido ou expirado"
MSG_EXPIRED_LINK = "Link expirado. Solicite uma nova recuperação de senha."

# (user, link, expires_at) -> None. Renders and sends the e-mail; raising aborts the request.
SendResetEmail = Callable[[Any, str, datetime], None]


def hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def request_password_reset(
    session: Session,
    *,
    email: str,
    base_url: str,
    user_loader: Callable[[str], AuthUser | None],
    token_model: type[PasswordResetToken],
    send_email: SendResetEmail,
    settings: AuthSettings | None = None,
) -> None:
    """Create a reset token and e-mail its link if the user exists.

    Returns silently for unknown e-mails so the response doesn't reveal which accounts exist.
    A new request replaces the user's earlier tokens. Rate-limit the endpoint in the app, and
    make `send_email` enqueue rather than send inline, or response time reveals known e-mails.
    """
    settings = settings or AuthSettings()
    try:
        email = validate_email(email)
    except ValidationError:
        raise ValidationError(MSG_INVALID_EMAIL)

    user = user_loader(email)
    if user is None:
        logger.info("Password reset requested for an unknown e-mail")
        return

    token = secrets.token_urlsafe(32)
    expires_at = utcnow() + settings.reset_token_ttl
    m: Any = token_model
    with transactional(session):
        session.execute(delete(m).where(m.user_id == user.id))
        session.add(m(user_id=user.id, token_hash=hash_reset_token(token), expires_at=expires_at))

    link = f"{base_url.rstrip('/')}/{settings.reset_link_path.strip('/')}/{token}"
    send_email(user, link, expires_at)


def reset_password(
    session: Session,
    *,
    token: str,
    new_password: str,
    user_model: type[AuthUser],
    token_model: type[PasswordResetToken],
    attempt_model: type[LoginAttempt] | None = None,
    settings: AuthSettings | None = None,
) -> AuthUser:
    """Set a new password from a reset token. The token works exactly once.

    The token row is locked (SELECT ... FOR UPDATE) until commit, so two concurrent requests
    with the same token can't both succeed: the second sees the row already gone.
    All of the user's pending reset tokens are deleted on success.
    """
    settings = settings or AuthSettings()
    m: Any = token_model
    record = session.execute(
        select(m).where(m.token_hash == hash_reset_token(token)).with_for_update()
    ).scalar_one_or_none()
    if record is None:
        session.rollback()
        raise ValidationError(MSG_INVALID_LINK)

    if as_utc(record.expires_at) <= utcnow():
        with transactional(session):
            session.delete(record)
        raise ValidationError(MSG_EXPIRED_LINK)

    user = session.get(user_model, record.user_id)
    if user is None:
        with transactional(session):
            session.delete(record)
        raise ValidationError(MSG_INVALID_LINK)

    try:
        validate_new_password(new_password, email=user.email, name=user.nome, settings=settings)
    except ValidationError:
        # Release the row lock; the token stays usable for a better password.
        session.rollback()
        raise

    with transactional(session):
        user.senha_hash = hash_password(new_password)
        user.senha_alterada_em = utcnow()
        user.falhas_troca_senha = 0
        user.troca_senha_bloqueada_ate = None
        session.execute(delete(m).where(m.user_id == user.id))
    if attempt_model is not None:
        lockout.clear_failures(session, attempt_model, user.email, settings)
    logger.info("Password reset completed for user %s", user.id)
    return user
