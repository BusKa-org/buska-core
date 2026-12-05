import os
from datetime import datetime

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager
from sqlalchemy import DateTime, ForeignKey, Integer, String, create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from buska_core.auth import AuthSettings, hash_password

PG_URL_ENV = "BUSKA_CORE_TEST_DATABASE_URL"


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "auth_test_user"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(160), unique=True)
    nome: Mapped[str] = mapped_column(String(120))
    senha_hash: Mapped[str | None] = mapped_column(String(256))
    senha_alterada_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    falhas_troca_senha: Mapped[int | None] = mapped_column(Integer, default=0)
    troca_senha_bloqueada_ate: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LoginTentativa(Base):
    __tablename__ = "auth_test_login_tentativa"

    chave: Mapped[str] = mapped_column(String(160), primary_key=True)
    falhas: Mapped[int] = mapped_column(Integer, default=0)
    bloqueado_ate: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    atualizado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ResetToken(Base):
    __tablename__ = "auth_test_reset_token"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("auth_test_user.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


PASSWORD = "correct-horse-battery"


@pytest.fixture()
def settings() -> AuthSettings:
    return AuthSettings(breach_check_enabled=False)


@pytest.fixture()
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


@pytest.fixture()
def pg_engine():
    url = os.getenv(PG_URL_ENV)
    if not url:
        pytest.skip(f"{PG_URL_ENV} not set")
    engine = create_engine(url)
    try:
        engine.connect().close()
    except OperationalError:
        pytest.skip("PostgreSQL not reachable")
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture()
def user(session) -> User:
    u = User(
        email="maria.silva@example.com", nome="Maria Silva", senha_hash=hash_password(PASSWORD)
    )
    session.add(u)
    session.commit()
    return u


@pytest.fixture()
def app_ctx():
    app = Flask(__name__)
    app.config["JWT_SECRET_KEY"] = "test-secret-key-long-enough-for-hs256"
    JWTManager(app)
    with app.app_context():
        yield app
