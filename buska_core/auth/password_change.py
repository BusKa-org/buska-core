"""Change password while logged in."""

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from buska_core.auth.models import AuthUser, PasswordResetToken, as_utc, utcnow
from buska_core.auth.passwords import hash_password, validate_new_password, verify_password
from buska_core.auth.settings import AuthSettings
from buska_core.exceptions import RateLimitError, ValidationError
from buska_core.transaction import transactional

logger = logging.getLogger(__name__)

MSG_LOCKED = "Muitas tentativas. Tente de novo em {minutes} minutos."
MSG_SAME_PASSWORD = "Nova senha deve ser diferente da senha atual"
MSG_WRONG_CURRENT = "A senha atual está incorreta"
MSG_MISMATCH = "As senhas não coincidem"


def change_password(
    session: Session,
    *,
    user: AuthUser,
    current_password: str,
    new_password: str,
    confirmation: str,
    token_model: type[PasswordResetToken] | None = None,
    on_changed: Callable[[Any, datetime], None] | None = None,
    audit_logger: logging.Logger = logger,
    settings: AuthSettings | None = None,
) -> None:
    """Asks for the current password, so an unlocked phone isn't enough to take the account.

    Locks further tries for `password_change_lockout` after `password_change_max_failures`
    wrong current passwords in a row. Sets `senha_alterada_em` so the app can reject JWTs issued
    before it, deletes pending reset tokens when `token_model` is given, then calls
    `on_changed(user, changed_at)` (UTC). A failing callback is logged, not raised: the change
    already happened. Issue the caller's fresh token afterwards.
    """
    settings = settings or AuthSettings()
    now = utcnow()
    if user.troca_senha_bloqueada_ate and as_utc(user.troca_senha_bloqueada_ate) > now:
        remaining = (as_utc(user.troca_senha_bloqueada_ate) - now).total_seconds()
        raise RateLimitError(MSG_LOCKED.format(minutes=max(1, int(remaining // 60) + 1)))

    # Before checking the current password: comparing the two typed values reveals nothing.
    if new_password and new_password == current_password:
        raise ValidationError(MSG_SAME_PASSWORD)
    if not verify_password(user.senha_hash, current_password):
        _register_failure(session, user, now, audit_logger, settings)
        raise ValidationError(MSG_WRONG_CURRENT)

    if not new_password or new_password != confirmation:
        raise ValidationError(MSG_MISMATCH)
    validate_new_password(new_password, email=user.email, name=user.nome, settings=settings)

    with transactional(session):
        user.senha_hash = hash_password(new_password)
        user.senha_alterada_em = now
        user.falhas_troca_senha = 0
        user.troca_senha_bloqueada_ate = None
        if token_model is not None:
            m: Any = token_model
            session.execute(delete(m).where(m.user_id == user.id))

    audit_logger.info(
        "password_change success user_id=%s",
        user.id,
        extra={"action": "password_change", "user_id": str(user.id), "success": True},
    )
    if on_changed is not None:
        try:
            on_changed(user, now)
        except Exception:
            logger.exception("Password-changed notification failed for user %s", user.id)


def _register_failure(
    session: Session,
    user: AuthUser,
    now: datetime,
    audit_logger: logging.Logger,
    settings: AuthSettings,
) -> None:
    # shortcut: read-modify-write, so concurrent wrong guesses can undercount; fine for a
    # logged-in-only endpoint, switch to an atomic UPDATE if it's ever exposed more widely.
    with transactional(session):
        user.falhas_troca_senha = (user.falhas_troca_senha or 0) + 1
        if user.falhas_troca_senha >= settings.password_change_max_failures:
            user.troca_senha_bloqueada_ate = now + settings.password_change_lockout
            user.falhas_troca_senha = 0
    audit_logger.warning(
        "password_change failed user_id=%s reason=invalid_current_password",
        user.id,
        extra={
            "action": "password_change",
            "user_id": str(user.id),
            "success": False,
            "reason": "invalid_current_password",
        },
    )
