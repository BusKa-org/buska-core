import hashlib
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from buska_core.auth import (
    hash_password,
    register_failure,
    request_password_reset,
    reset_password,
    verify_password,
)
from buska_core.exceptions import ValidationError

from .conftest import PASSWORD, LoginTentativa, ResetToken, User

NEW_PASSWORD = "brand-new-passphrase"


def _request(session, settings, email="maria.silva@example.com"):
    sent: list = []
    request_password_reset(
        session,
        email=email,
        base_url="https://app.example.com/",
        user_loader=lambda e: session.scalar(select(User).where(User.email == e)),
        token_model=ResetToken,
        send_email=lambda user, link, expires_at: sent.append((user, link, expires_at)),
        settings=settings,
    )
    return sent


def _reset(session, settings, token, password=NEW_PASSWORD):
    return reset_password(
        session,
        token=token,
        new_password=password,
        user_model=User,
        token_model=ResetToken,
        attempt_model=LoginTentativa,
        settings=settings,
    )


def test_request_stores_only_a_hash_and_mails_the_link(session, settings, user):
    before = datetime.now(UTC)
    sent = _request(session, settings, email="  Maria.Silva@Example.com ")
    [(mailed_user, link, expires_at)] = sent
    assert mailed_user.id == user.id
    assert link.startswith("https://app.example.com/redefinir-senha/")
    token = link.rsplit("/", 1)[1]
    assert len(token) >= 40

    row = session.scalars(select(ResetToken)).one()
    assert row.token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert token not in row.token_hash
    assert expires_at - before >= settings.reset_token_ttl - timedelta(seconds=5)


def test_request_for_unknown_email_is_silent(session, settings, user):
    assert _request(session, settings, email="nobody@example.com") == []
    assert session.scalars(select(ResetToken)).all() == []


def test_request_with_malformed_email_is_rejected(session, settings):
    with pytest.raises(ValidationError):
        _request(session, settings, email="not-an-email")


def test_reset_works_exactly_once_and_revokes_everything(session, settings, user):
    first = _request(session, settings)[0][1].rsplit("/", 1)[1]
    second = _request(session, settings)[0][1].rsplit("/", 1)[1]
    assert session.scalars(select(ResetToken)).one()  # a new request replaces the old token
    with pytest.raises(ValidationError, match="inválido"):
        _reset(session, settings, first)
    for _ in range(5):
        register_failure(session, LoginTentativa, user.email, settings)
    user.falhas_troca_senha = 2
    user.troca_senha_bloqueada_ate = datetime.now(UTC) + timedelta(minutes=5)
    session.commit()

    _reset(session, settings, second)
    session.refresh(user)
    assert verify_password(user.senha_hash, NEW_PASSWORD)
    assert not verify_password(user.senha_hash, PASSWORD)
    assert user.senha_alterada_em is not None
    assert user.falhas_troca_senha == 0 and user.troca_senha_bloqueada_ate is None
    assert session.scalars(select(ResetToken)).all() == []
    assert session.get(LoginTentativa, user.email) is None

    with pytest.raises(ValidationError, match="inválido"):
        _reset(session, settings, second, password="another-passphrase")


def test_unknown_token(session, settings, user):
    with pytest.raises(ValidationError, match="inválido"):
        _reset(session, settings, "made-up")


def test_expired_token_is_deleted(session, settings, user):
    session.add(
        ResetToken(
            user_id=user.id,
            token_hash=hashlib.sha256(b"tok").hexdigest(),
            expires_at=datetime.now(UTC) - timedelta(seconds=1),
        )
    )
    session.commit()
    with pytest.raises(ValidationError, match="expirado"):
        _reset(session, settings, "tok")
    assert session.scalars(select(ResetToken)).all() == []
    session.refresh(user)
    assert verify_password(user.senha_hash, PASSWORD)


def test_weak_password_keeps_token_usable(session, settings, user):
    token = _request(session, settings)[0][1].rsplit("/", 1)[1]
    with pytest.raises(ValidationError, match="comum"):
        _reset(session, settings, token, password="12345678")
    assert session.scalars(select(ResetToken)).one()
    _reset(session, settings, token)


def test_concurrent_use_is_serialized_by_row_lock_on_postgres(pg_engine, settings):
    with Session(pg_engine) as setup:
        u = User(email="race@example.com", nome="Race", senha_hash=hash_password(PASSWORD))
        setup.add(u)
        setup.flush()
        setup.add(
            ResetToken(
                user_id=u.id,
                token_hash=hashlib.sha256(b"race-token").hexdigest(),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        setup.commit()

    holder = Session(pg_engine)
    held = holder.scalars(select(ResetToken).with_for_update()).one()

    outcome: list = []

    def contender():
        with Session(pg_engine) as s:
            try:
                _reset(s, settings, "race-token", password="contender-passphrase")
                outcome.append("ok")
            except ValidationError as e:
                outcome.append(e.message)

    t = threading.Thread(target=contender)
    t.start()
    time.sleep(0.5)
    assert t.is_alive(), "second request should block on the row lock"

    holder.delete(held)
    holder.commit()
    holder.close()
    t.join(timeout=10)

    assert outcome == ["Link inválido ou expirado"]
