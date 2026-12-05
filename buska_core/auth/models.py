"""Attributes buska_core.auth reads/writes on the app's models. Any mapped class with these fits."""

from datetime import UTC, datetime
from typing import Any, Protocol


class AuthUser(Protocol):
    id: Any
    email: str
    nome: str
    senha_hash: str | None
    senha_alterada_em: datetime | None
    falhas_troca_senha: int | None
    troca_senha_bloqueada_ate: datetime | None


class LoginAttempt(Protocol):
    chave: str
    falhas: int
    bloqueado_ate: datetime | None
    atualizado_em: datetime


class PasswordResetToken(Protocol):
    user_id: Any
    token_hash: str
    expires_at: datetime


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    # Backends without tz support (SQLite) hand back naive datetimes; they were stored as UTC.
    return value if value.tzinfo else value.replace(tzinfo=UTC)
