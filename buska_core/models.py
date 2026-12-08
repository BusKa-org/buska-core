"""Declarative mixins for the models every BusKá backend shares.

Plain SQLAlchemy, no metadata or tables: each app keeps its concrete classes
(``class User(UserMixin, db.Model)``) with ``__tablename__``, the tenant FK,
polymorphic args and subclasses. Columns match municipal-backend's DDL so
adopting them needs no migration (except ``PasswordResetTokenMixin.token_hash``).
"""

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any, ClassVar

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, declared_attr, mapped_column
from sqlalchemy.types import TypeEngine


class UUIDPkMixin:
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class CreatedAtMixin:
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class TimestampMixin(CreatedAtMixin):
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class UserMixin(UUIDPkMixin, TimestampMixin):
    # Postgres ENUM types stay app-owned, e.g. ``Enum(UserRole, name="user_role")``.
    __role_type__: ClassVar[TypeEngine[Any]]
    __status_type__: ClassVar[TypeEngine[Any]]
    __role_default__: ClassVar[Any] = None
    __status_default__: ClassVar[Any] = None

    nome = Column(String(100), nullable=False)
    email = Column(String(120), unique=True, nullable=False)
    senha_hash = Column(String(255), nullable=False)
    telefone = Column(String(20))
    cpf = Column(String(14), unique=True, nullable=False)
    receber_notificacoes = Column(Boolean, default=True, nullable=False)
    fcm_token = Column(String(255), nullable=True)
    signup_completed_at = Column(DateTime(timezone=True))
    # Tokens issued before this instant are rejected (password change/reset).
    senha_alterada_em = Column(DateTime(timezone=True), nullable=True)
    falhas_troca_senha = Column(Integer, nullable=False, server_default="0")
    troca_senha_bloqueada_ate = Column(DateTime(timezone=True), nullable=True)

    @declared_attr
    def role(cls) -> Mapped[Any]:
        return mapped_column(cls.__role_type__, nullable=False, default=cls.__role_default__)

    @declared_attr
    def status(cls) -> Mapped[Any]:
        return mapped_column(cls.__status_type__, nullable=False, default=cls.__status_default__)


class TenantMixin(UUIDPkMixin, CreatedAtMixin):
    nome = Column(String(150), nullable=False)
    estado = Column(String(2), nullable=False)
    ativo = Column(Boolean, server_default="true")


class OnibusMixin(UUIDPkMixin, CreatedAtMixin):
    placa = Column(String(10), unique=True, nullable=False)
    modelo = Column(String(50))
    capacidade = Column(Integer, nullable=False)


class PontoMixin(UUIDPkMixin, CreatedAtMixin):
    # The PostGIS ``geom`` column is GENERATED in the DB and deliberately not mapped.
    latitude = Column(Numeric(10, 8), nullable=False)
    longitude = Column(Numeric(11, 8), nullable=False)
    apelido = Column(String(100))


class EnderecoMixin(UUIDPkMixin):
    __ponto_table__: ClassVar[str] = "ponto"

    logradouro = Column(String(150))
    numero = Column(String(20))
    bairro = Column(String(100))
    cidade = Column(String(100))
    cep = Column(String(10))
    estado = Column(String(2))
    complemento = Column(String(100))

    @declared_attr
    def ponto_id(cls) -> Mapped[Any]:
        return mapped_column(
            UUID(as_uuid=True),
            ForeignKey(f"{cls.__ponto_table__}.id", ondelete="SET NULL"),
            nullable=True,
        )


class NotificacaoMixin(UUIDPkMixin, TimestampMixin):
    __user_table__: ClassVar[str] = "usuario"

    titulo = Column(String(120), nullable=False)
    mensagem = Column(Text, nullable=False)
    enviada = Column(Boolean, server_default="false")
    data_envio = Column(DateTime(timezone=True))

    @declared_attr
    def usuario_id(cls) -> Mapped[Any]:
        return mapped_column(
            UUID(as_uuid=True),
            ForeignKey(f"{cls.__user_table__}.id", ondelete="CASCADE"),
            nullable=False,
        )

    # A subclass defining its own __table_args__ must re-add this index.
    @declared_attr.directive
    def __table_args__(cls) -> tuple[Any, ...]:
        return (Index(f"idx_{cls.__tablename__}_usuario", "usuario_id"),)  # type: ignore[attr-defined]


class PasswordResetTokenMixin:
    __user_table__: ClassVar[str] = "usuario"

    id = Column(Integer, primary_key=True, autoincrement=True)
    # Only the SHA-256 of the emailed token is stored, so a DB leak can't reset passwords.
    token_hash = Column(String(64), unique=True, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)

    @declared_attr
    def user_id(cls) -> Mapped[Any]:
        return mapped_column(
            UUID(as_uuid=True),
            ForeignKey(f"{cls.__user_table__}.id", ondelete="CASCADE"),
            nullable=False,
        )

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def is_expired(self) -> bool:
        expires_at = self.expires_at
        if expires_at.tzinfo is None:  # SQLite and unflushed objects give naive datetimes
            expires_at = expires_at.replace(tzinfo=UTC)
        return bool(datetime.now(UTC) >= expires_at)


PENDENTE = "PENDENTE"  # queued: the send job still has to issue link + PIN and e-mail them
ENVIADO = "ENVIADO"
ACEITO = "ACEITO"
CANCELADO = "CANCELADO"
EXPIRADO = "EXPIRADO"
CONVITE_STATUS = (PENDENTE, ENVIADO, ACEITO, CANCELADO, EXPIRADO)


class ConviteMixin(UUIDPkMixin, TimestampMixin):
    """Invite mechanics only; the tenant FK, pre-filled fields and accept payload stay in the app.

    Token and PIN exist only as hashes (see buska_core.invites).
    """

    nome = Column(String(100), nullable=False)
    email = Column(String(120), nullable=False)
    status = Column(String(20), nullable=False, default=PENDENTE)
    token_hash = Column(String(64), unique=True)
    pin_hash = Column(String(64))
    expira_em = Column(DateTime(timezone=True))
    pin_tentativas = Column(Integer, nullable=False, default=0)
    envio_tentativas = Column(Integer, nullable=False, default=0)
    enviado_em = Column(DateTime(timezone=True))
    aceito_em = Column(DateTime(timezone=True))


class LoginTentativaMixin:
    # Lower-cased e-mail, also for e-mails that don't exist so responses look the same.
    chave = Column(String(160), primary_key=True)
    falhas = Column(Integer, nullable=False, default=0)
    bloqueado_ate = Column(DateTime(timezone=True), nullable=True)
    atualizado_em = Column(DateTime(timezone=True), nullable=False)
