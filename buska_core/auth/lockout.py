"""Per-e-mail login lockout with exponential backoff.

The first `login_free_failures` consecutive failures don't lock. The next one locks for
`login_base_delay_seconds`, and each further failure doubles the wait up to
`login_max_delay_seconds`. While locked even the right password is refused, and attempts made
during the lock don't count. A successful login clears the streak.

The key is the e-mail whether or not an account exists, so both cases answer the same.

Requires PostgreSQL: register_failure() uses INSERT ... ON CONFLICT so two concurrent failures
can't be lost. The model needs a primary key `chave` plus `falhas`, `bloqueado_ate` and
`atualizado_em` (timezone-aware) columns.
"""

import math
from datetime import timedelta
from typing import Any

from sqlalchemy import case, delete, or_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from buska_core.auth.models import LoginAttempt, as_utc, utcnow
from buska_core.auth.settings import AuthSettings
from buska_core.exceptions import RateLimitError
from buska_core.transaction import transactional

MSG_LOCKED = "Muitas tentativas. Tente de novo em {wait}."


def lockout_delay_seconds(failures: int, settings: AuthSettings) -> int:
    """How long the lock lasts after failure number `failures`."""
    excess = failures - settings.login_free_failures
    if excess <= 0:
        return 0
    # Capped exponent: no point growing the number past the ceiling.
    exponent = min(excess - 1, 30)
    return int(
        min(settings.login_base_delay_seconds * 2**exponent, settings.login_max_delay_seconds)
    )


def wait_text(seconds: float) -> str:
    """pt-BR, rounded up: "30 segundos", "1 minuto", "4 minutos"."""
    seconds = max(1, math.ceil(seconds))
    if seconds < 60:
        return f"{seconds} segundos" if seconds > 1 else "1 segundo"
    minutes = (seconds + 59) // 60
    return f"{minutes} minutos" if minutes > 1 else "1 minuto"


def _key(email: str, settings: AuthSettings) -> str:
    return email.strip().lower()[: settings.login_key_max_length]


def ensure_not_locked(
    session: Session,
    model: type[LoginAttempt],
    email: str,
    settings: AuthSettings | None = None,
) -> None:
    """Raise RateLimitError (429) if this e-mail is locked. Doesn't count as an attempt."""
    settings = settings or AuthSettings()
    record = session.get(model, _key(email, settings), populate_existing=True)
    if record is None or record.bloqueado_ate is None:
        return
    remaining = (as_utc(record.bloqueado_ate) - utcnow()).total_seconds()
    if remaining > 0:
        raise RateLimitError(MSG_LOCKED.format(wait=wait_text(remaining)))


def register_failure(
    session: Session,
    model: type[LoginAttempt],
    email: str,
    settings: AuthSettings | None = None,
) -> int:
    """Count one failure and lock if past the threshold. Returns the lock applied, in seconds.

    Commits, so the failure sticks even though the caller raises right after.
    """
    settings = settings or AuthSettings()
    m: Any = model
    key = _key(email, settings)
    now = utcnow()
    stale_before = now - settings.login_failure_window

    with transactional(session):
        failures = session.execute(
            insert(m)
            .values(chave=key, falhas=1, atualizado_em=now)
            .on_conflict_do_update(
                index_elements=["chave"],
                set_={
                    "falhas": case((m.atualizado_em < stale_before, 1), else_=m.falhas + 1),
                    "atualizado_em": now,
                },
            )
            .returning(m.falhas)
        ).scalar_one()

        wait = lockout_delay_seconds(failures, settings)
        if wait > 0:
            session.execute(
                update(m).where(m.chave == key).values(bloqueado_ate=now + timedelta(seconds=wait))
            )

        # Drop stale rows so made-up e-mails don't grow the table forever.
        session.execute(
            delete(m).where(
                m.atualizado_em < stale_before,
                or_(m.bloqueado_ate.is_(None), m.bloqueado_ate < now),
            )
        )
    return wait


def clear_failures(
    session: Session,
    model: type[LoginAttempt],
    email: str,
    settings: AuthSettings | None = None,
) -> None:
    """Reset the streak after a successful login or a password reset."""
    settings = settings or AuthSettings()
    m: Any = model
    with transactional(session):
        session.execute(delete(m).where(m.chave == _key(email, settings)))
