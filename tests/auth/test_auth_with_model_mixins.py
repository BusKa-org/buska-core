"""buska_core.auth against concrete models built from buska_core.models mixins."""

import os

import pytest
from sqlalchemy import Enum, create_engine, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Session

from buska_core.auth import (
    AuthSettings,
    change_password,
    clear_failures,
    ensure_not_locked,
    hash_password,
    register_failure,
    request_password_reset,
    reset_password,
    verify_password,
)
from buska_core.auth.reset import hash_reset_token
from buska_core.exceptions import RateLimitError, ValidationError
from buska_core.models import LoginTentativaMixin, PasswordResetTokenMixin, UserMixin

from .conftest import PG_URL_ENV

PASSWORD = "correct-horse-battery"
NEW_PASSWORD = "plum-orbit-lantern-42"


class Base(DeclarativeBase):
    pass


class Usuario(UserMixin, Base):
    __tablename__ = "usuario"
    __role_type__ = Enum("admin", "aluno", name="mixin_test_role")
    __status_type__ = Enum("ativo", "inativo", name="mixin_test_status")
    __role_default__ = "aluno"
    __status_default__ = "ativo"


class ResetToken(PasswordResetTokenMixin, Base):
    __tablename__ = "password_reset_token"


class LoginTentativa(LoginTentativaMixin, Base):
    __tablename__ = "login_tentativa"


SETTINGS = AuthSettings(breach_check_enabled=False)


def _session(url: str):
    engine = create_engine(url)
    try:
        engine.connect().close()
    except OperationalError:
        pytest.skip("PostgreSQL not reachable")
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s
    Base.metadata.drop_all(engine)
    engine.dispose()


def _pg_url() -> str:
    url = os.getenv(PG_URL_ENV)
    if not url:
        pytest.skip(f"{PG_URL_ENV} not set")
    return url


@pytest.fixture(params=["sqlite", "postgresql"])
def session(request):
    yield from _session("sqlite://" if request.param == "sqlite" else _pg_url())


@pytest.fixture()
def pg_session():
    yield from _session(_pg_url())


def _user(session: Session) -> Usuario:
    u = Usuario(
        nome="Maria Silva",
        email="maria.silva@example.com",
        cpf="000.000.000-00",
        senha_hash=hash_password(PASSWORD),
    )
    session.add(u)
    session.commit()
    return u


def test_reset_flow_on_mixin_models(session):
    user = _user(session)
    links: list[str] = []
    request_password_reset(
        session,
        email=user.email,
        base_url="https://app.test",
        user_loader=lambda e: session.scalar(select(Usuario).where(Usuario.email == e)),
        token_model=ResetToken,
        send_email=lambda _u, link, _exp: links.append(link),
        settings=SETTINGS,
    )
    token = links[0].rsplit("/", 1)[1]
    stored = session.scalar(select(ResetToken))
    assert stored.token_hash == hash_reset_token(token) == ResetToken.hash_token(token)
    assert not stored.is_expired()

    reset_password(
        session,
        token=token,
        new_password=NEW_PASSWORD,
        user_model=Usuario,
        token_model=ResetToken,
        settings=SETTINGS,
    )
    assert verify_password(user.senha_hash, NEW_PASSWORD)
    assert user.senha_alterada_em is not None
    assert session.scalar(select(ResetToken)) is None


def test_password_change_and_lock_on_mixin_models(session):
    user = _user(session)
    for _ in range(SETTINGS.password_change_max_failures):
        with pytest.raises(ValidationError):
            change_password(
                session,
                user=user,
                current_password="wrong-password",
                new_password=NEW_PASSWORD,
                confirmation=NEW_PASSWORD,
                settings=SETTINGS,
            )
    assert user.troca_senha_bloqueada_ate is not None
    with pytest.raises(RateLimitError):
        change_password(
            session,
            user=user,
            current_password=PASSWORD,
            new_password=NEW_PASSWORD,
            confirmation=NEW_PASSWORD,
            settings=SETTINGS,
        )

    user.troca_senha_bloqueada_ate = None
    session.commit()
    change_password(
        session,
        user=user,
        current_password=PASSWORD,
        new_password=NEW_PASSWORD,
        confirmation=NEW_PASSWORD,
        token_model=ResetToken,
        settings=SETTINGS,
    )
    assert verify_password(user.senha_hash, NEW_PASSWORD)
    assert user.falhas_troca_senha == 0


def test_lockout_on_mixin_model(pg_session):
    email = "maria.silva@example.com"
    waits = [
        register_failure(pg_session, LoginTentativa, email, SETTINGS)
        for _ in range(SETTINGS.login_free_failures + 1)
    ]
    assert waits[-1] > 0
    with pytest.raises(RateLimitError):
        ensure_not_locked(pg_session, LoginTentativa, email, SETTINGS)

    clear_failures(pg_session, LoginTentativa, email, SETTINGS)
    ensure_not_locked(pg_session, LoginTentativa, email, SETTINGS)
