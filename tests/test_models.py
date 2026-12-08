"""The mixins must reproduce municipal-backend's DDL so adopting them needs no migration.

``MUNICIPAL`` below is copied from municipal-backend ``app/models/*`` (origin/dev),
minus app-owned columns (tenant FKs, ``codigo_ibge``, ``Endereco.aluno_id``...).
"""

import enum
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    func,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, configure_mappers
from sqlalchemy.schema import CreateIndex, CreateTable

from buska_core.models import (
    ConviteMixin,
    EnderecoMixin,
    LoginTentativaMixin,
    NotificacaoMixin,
    OnibusMixin,
    PasswordResetTokenMixin,
    PontoMixin,
    TenantMixin,
    UserMixin,
)


class UserRole(enum.Enum):
    USER = "USER"
    ALUNO = "ALUNO"
    MOTORISTA = "MOTORISTA"


class UserStatus(enum.Enum):
    PENDING_SIGNUP = "PENDING_SIGNUP"
    ACTIVE = "ACTIVE"


def _pk():
    return Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _created():
    return Column("created_at", DateTime(timezone=True), server_default=func.now())


def _updated():
    return Column(
        "updated_at", DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


ref = MetaData()
Table("usuario", ref, _pk())  # FK target only
Table("ponto_ref", ref, _pk())  # FK target only
MUNICIPAL = {
    "usuario": Table(
        "usuario_ref",
        ref,
        _pk(),
        Column("nome", String(100), nullable=False),
        Column("email", String(120), unique=True, nullable=False),
        Column("senha_hash", String(255), nullable=False),
        Column("telefone", String(20)),
        Column("cpf", String(14), unique=True, nullable=False),
        Column("receber_notificacoes", Boolean, default=True, nullable=False),
        Column("fcm_token", String(255), nullable=True),
        Column(
            "role",
            Enum(UserRole, name="user_role"),
            nullable=False,
            default=UserRole.ALUNO,
        ),
        Column(
            "status",
            Enum(UserStatus, name="user_status"),
            nullable=False,
            default=UserStatus.PENDING_SIGNUP,
        ),
        Column("signup_completed_at", DateTime(timezone=True)),
        Column("senha_alterada_em", DateTime(timezone=True), nullable=True),
        Column("falhas_troca_senha", Integer, nullable=False, server_default="0"),
        Column("troca_senha_bloqueada_ate", DateTime(timezone=True), nullable=True),
        _created(),
        _updated(),
    ),
    "prefeitura": Table(
        "prefeitura",
        ref,
        _pk(),
        Column("nome", String(150), nullable=False),
        Column("estado", String(2), nullable=False),
        Column("ativo", Boolean, server_default="true"),
        _created(),
    ),
    "onibus": Table(
        "onibus",
        ref,
        _pk(),
        Column("placa", String(10), unique=True, nullable=False),
        Column("modelo", String(50)),
        Column("capacidade", Integer, nullable=False),
        _created(),
    ),
    "ponto": Table(
        "ponto",
        ref,
        _pk(),
        Column("latitude", Numeric(10, 8), nullable=False),
        Column("longitude", Numeric(11, 8), nullable=False),
        Column("apelido", String(100)),
        _created(),
    ),
    "endereco": Table(
        "endereco",
        ref,
        _pk(),
        Column("logradouro", String(150)),
        Column("numero", String(20)),
        Column("bairro", String(100)),
        Column("cidade", String(100)),
        Column("cep", String(10)),
        Column("estado", String(2)),
        Column("complemento", String(100)),
        Column(
            "ponto_id",
            UUID(as_uuid=True),
            ForeignKey("ponto_ref.id", ondelete="SET NULL"),
            nullable=True,
        ),
    ),
    "notificacoes": Table(
        "notificacoes",
        ref,
        _pk(),
        Column(
            "usuario_id",
            UUID(as_uuid=True),
            ForeignKey("usuario.id", ondelete="CASCADE"),
            nullable=False,
        ),
        Column("titulo", String(120), nullable=False),
        Column("mensagem", Text, nullable=False),
        Column("enviada", Boolean, server_default="false"),
        Column("data_envio", DateTime(timezone=True)),
        _created(),
        _updated(),
        Index("idx_notificacoes_usuario", "usuario_id"),
    ),
    # Deliberate change: municipal stores the plaintext ``token``; core stores its hash.
    "password_reset_token": Table(
        "password_reset_token",
        ref,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column(
            "user_id",
            UUID(as_uuid=True),
            ForeignKey("usuario.id", ondelete="CASCADE"),
            nullable=False,
        ),
        Column("token_hash", String(64), unique=True, nullable=False),
        Column("expires_at", DateTime(timezone=True), nullable=False),
    ),
    "convite": Table(
        "convite",
        ref,
        _pk(),
        Column("nome", String(100), nullable=False),
        Column("email", String(120), nullable=False),
        Column("status", String(20), nullable=False, default="PENDENTE"),
        Column("token_hash", String(64), unique=True),
        Column("pin_hash", String(64)),
        Column("expira_em", DateTime(timezone=True)),
        Column("pin_tentativas", Integer, nullable=False, default=0),
        Column("envio_tentativas", Integer, nullable=False, default=0),
        Column("enviado_em", DateTime(timezone=True)),
        Column("aceito_em", DateTime(timezone=True)),
        _created(),
        _updated(),
    ),
    "login_tentativa": Table(
        "login_tentativa",
        ref,
        Column("chave", String(160), primary_key=True),
        Column("falhas", Integer, nullable=False, default=0),
        Column("bloqueado_ate", DateTime(timezone=True), nullable=True),
        Column("atualizado_em", DateTime(timezone=True), nullable=False),
    ),
}


class Base(DeclarativeBase):
    pass


class UsuarioFk(Base):
    __tablename__ = "usuario"
    id = Column(UUID(as_uuid=True), primary_key=True)


class User(UserMixin, Base):
    __tablename__ = "usuario_ref"
    __role_type__ = Enum(UserRole, name="user_role")
    __status_type__ = Enum(UserStatus, name="user_status")
    __role_default__ = UserRole.ALUNO
    __status_default__ = UserStatus.PENDING_SIGNUP
    __mapper_args__ = {"polymorphic_identity": UserRole.USER, "polymorphic_on": "role"}


class Motorista(User):
    __tablename__ = "motorista"
    usuario_id = Column(
        UUID(as_uuid=True), ForeignKey("usuario_ref.id", ondelete="CASCADE"), primary_key=True
    )
    __mapper_args__ = {"polymorphic_identity": UserRole.MOTORISTA}


class Prefeitura(TenantMixin, Base):
    __tablename__ = "prefeitura"


class Onibus(OnibusMixin, Base):
    __tablename__ = "onibus"


class Ponto(PontoMixin, Base):
    __tablename__ = "ponto_ref"


class Endereco(EnderecoMixin, Base):
    __tablename__ = "endereco"
    __ponto_table__ = "ponto_ref"


class Notificacao(NotificacaoMixin, Base):
    __tablename__ = "notificacoes"


class PasswordResetToken(PasswordResetTokenMixin, Base):
    __tablename__ = "password_reset_token"


class Convite(ConviteMixin, Base):
    __tablename__ = "convite"


class LoginTentativa(LoginTentativaMixin, Base):
    __tablename__ = "login_tentativa"


CORE = {
    "usuario": User,
    "prefeitura": Prefeitura,
    "onibus": Onibus,
    "ponto": Ponto,
    "endereco": Endereco,
    "notificacoes": Notificacao,
    "password_reset_token": PasswordResetToken,
    "convite": Convite,
    "login_tentativa": LoginTentativa,
}

PG = postgresql.dialect()


def _default(d):
    if d is None:
        return None
    arg = getattr(d, "arg", d)
    if callable(arg):
        return getattr(arg, "__name__", None) or type(arg).__name__
    return str(getattr(arg, "text", arg))


def _specs(table):
    return {
        c.name: (
            c.type.compile(dialect=PG),
            getattr(c.type, "name", None),
            c.nullable,
            c.primary_key,
            c.unique,
            _default(c.default),
            _default(c.server_default),
            _default(c.onupdate),
            sorted((fk.target_fullname, fk.ondelete) for fk in c.foreign_keys),
        )
        for c in table.columns
    }


def _ddl(table, name):
    # Column order differs (mixin columns come first) but isn't part of what alembic compares.
    sql = str(CreateTable(table).compile(dialect=PG)).replace(table.name, name)
    sql = sql.replace("ponto_ref", "ponto").replace("usuario_ref", "usuario")
    lines = sorted(line.strip().rstrip(",") for line in sql.splitlines() if line.strip())
    indexes = sorted(str(CreateIndex(i).compile(dialect=PG)) for i in table.indexes)
    return lines, indexes


@pytest.mark.parametrize("key", list(MUNICIPAL))
def test_column_specs_match_municipal(key):
    assert _specs(CORE[key].__table__) == _specs(MUNICIPAL[key])


@pytest.mark.parametrize("key", list(MUNICIPAL))
def test_ddl_matches_municipal(key):
    assert _ddl(CORE[key].__table__, key) == _ddl(MUNICIPAL[key], key)


def test_ponto_does_not_map_generated_geom():
    assert "geom" not in Ponto.__table__.c


def test_polymorphic_subclass_configures():
    configure_mappers()
    assert Motorista().role == UserRole.MOTORISTA
    assert User.__mapper__.polymorphic_map[UserRole.MOTORISTA].class_ is Motorista


def test_user_table_is_configurable():
    class Meta(DeclarativeBase):
        pass

    class Conta(Meta):
        __tablename__ = "conta"
        id = Column(UUID(as_uuid=True), primary_key=True)

    class Aviso(NotificacaoMixin, Meta):
        __tablename__ = "aviso"
        __user_table__ = "conta"

    (fk,) = Aviso.__table__.c.usuario_id.foreign_keys
    assert fk.target_fullname == "conta.id"
    assert {i.name for i in Aviso.__table__.indexes} == {"idx_aviso_usuario"}


def test_password_reset_token_hash_and_expiry():
    digest = PasswordResetToken.hash_token("abc")
    assert len(digest) == 64 and digest != "abc"
    assert digest == PasswordResetToken.hash_token("abc")

    token = PasswordResetToken(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    assert token.is_expired()
    token.expires_at = datetime.now(UTC) + timedelta(minutes=5)
    assert not token.is_expired()


def test_password_reset_token_expiry_accepts_naive_utc():
    naive_past = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
    assert PasswordResetToken(expires_at=naive_past).is_expired()
