import logging
import os
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from flask import Flask
from sqlalchemy import Column, String, create_engine, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Session

from buska_core.config import Settings
from buska_core.exceptions import ConflictError, NotFoundError, RateLimitError, ValidationError
from buska_core.invites import (
    InviteEmail,
    accept,
    expire_overdue,
    find_by_token,
    hash_token,
    requeue,
    send_pending,
    verify_pin,
)
from buska_core.models import ACEITO, CANCELADO, ENVIADO, EXPIRADO, PENDENTE, ConviteMixin


class Base(DeclarativeBase):
    pass


class Convite(ConviteMixin, Base):
    __tablename__ = "invites_test_convite"
    tenant = Column(String(20))


def render(invite, link, pin):
    return InviteEmail("Convite", f"{invite.nome}: {link} PIN {pin}")


@pytest.fixture()
def settings():
    s = Settings.load()
    s.FRONTEND_URL = "https://app.example.com/"
    return s


@pytest.fixture()
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


@pytest.fixture()
def app_ctx():
    app = Flask(__name__)
    app.config.update(MAIL_SERVER="smtp.test", MAIL_USERNAME="u", MAIL_PASSWORD="p")
    with app.app_context():
        yield app


def _queued(session, email="ana@example.com", **kw):
    invite = Convite(nome="Ana", email=email, **kw)
    session.add(invite)
    session.commit()
    return invite


def _send(session, settings, invite):
    """Run the job for one queued invite and return the (token, pin) it mailed."""
    mailed: list = []
    assert (
        send_pending(
            session,
            Convite,
            render=render,
            settings=settings,
            send=lambda to, *email: mailed.append((to, email)),
        )
        == 1
    )
    [(to, email)] = mailed
    assert to == invite.email
    link, pin = email[1].split(": ")[1].split(" PIN ")
    return link.rsplit("/", 1)[1], pin


def test_send_mails_link_and_pin_and_stores_only_hashes(session, settings, app_ctx):
    invite = _queued(session)
    token, pin = _send(session, settings, invite)

    assert invite.status == ENVIADO and invite.enviado_em is not None
    assert invite.token_hash == hash_token(token)
    assert len(pin) == 6 and pin.isdigit()
    assert token not in (invite.token_hash, invite.pin_hash) and pin != invite.pin_hash
    expires = invite.expira_em.replace(tzinfo=UTC) - datetime.now(UTC)
    assert timedelta(days=6, hours=23) < expires <= timedelta(days=7)
    assert verify_pin(session, Convite, token, pin, settings) is invite


def test_link_uses_frontend_url_and_link_path(session, settings, app_ctx):
    settings.INVITE_LINK_PATH = "/aceite/"
    _queued(session)
    mailed: list = []
    send_pending(
        session, Convite, render=render, settings=settings, send=lambda *a: mailed.append(a)
    )
    assert "https://app.example.com/aceite/" in mailed[0][2]


def test_failed_sends_retry_then_stop_until_requeued(session, settings, app_ctx):
    invite = _queued(session)

    def boom(*_):
        raise OSError("smtp down")

    for _ in range(settings.INVITE_SEND_MAX_ATTEMPTS + 2):
        assert send_pending(session, Convite, render=render, settings=settings, send=boom) == 0
    assert invite.status == PENDENTE
    assert invite.envio_tentativas == settings.INVITE_SEND_MAX_ATTEMPTS
    assert invite.token_hash is None and invite.pin_hash is None

    requeue(invite)
    session.commit()
    _send(session, settings, invite)


def test_batch_size_limits_one_run(session, settings, app_ctx):
    settings.INVITE_SEND_BATCH_SIZE = 2
    for i in range(3):
        _queued(session, email=f"a{i}@example.com")
    sent = send_pending(session, Convite, render=render, settings=settings, send=lambda *a: None)
    assert sent == 2


def test_without_mail_production_keeps_queue_and_development_logs(session, settings, caplog):
    invite = _queued(session)
    with Flask(__name__).app_context():
        settings.DEBUG = False
        assert send_pending(session, Convite, render=render, settings=settings) == 0
        assert invite.status == PENDENTE and invite.token_hash is None

        settings.DEBUG = True
        with caplog.at_level(logging.WARNING):
            assert send_pending(session, Convite, render=render, settings=settings) == 1
    assert invite.status == ENVIADO
    assert "PIN" in caplog.text and invite.email not in caplog.text


def test_empty_frontend_url_keeps_queue(session, settings, app_ctx):
    settings.FRONTEND_URL = " "
    _queued(session)
    assert send_pending(session, Convite, render=render, settings=settings) == 0


def test_wrong_pin_counts_down_then_locks_even_the_right_pin(session, settings, app_ctx):
    settings.INVITE_PIN_MAX_ATTEMPTS = 3
    invite = _queued(session)
    token, pin = _send(session, settings, invite)
    wrong = "000000" if pin != "000000" else "111111"

    for left in (2, 1):
        with pytest.raises(ValidationError) as e:
            verify_pin(session, Convite, token, wrong, settings)
        assert e.value.details == {"tentativas_restantes": left}
    with pytest.raises(RateLimitError):
        verify_pin(session, Convite, token, wrong, settings)
    with pytest.raises(RateLimitError):
        verify_pin(session, Convite, token, pin, settings)

    # Resending issues a fresh link and PIN with a fresh counter; the old link is dead.
    requeue(invite)
    session.commit()
    new_token, new_pin = _send(session, settings, invite)
    with pytest.raises(NotFoundError):
        find_by_token(session, Convite, token)
    assert verify_pin(session, Convite, new_token, new_pin, settings) is invite


def test_unknown_and_expired_tokens_get_the_same_404(session, settings, app_ctx):
    invite = _queued(session)
    token, pin = _send(session, settings, invite)
    with pytest.raises(NotFoundError):
        find_by_token(session, Convite, "nope")

    invite.expira_em = datetime.now(UTC) - timedelta(seconds=1)
    session.commit()
    with pytest.raises(NotFoundError):
        verify_pin(session, Convite, token, pin, settings)


def test_accept_runs_callback_once_and_closes_the_invite(session, settings, app_ctx):
    invite = _queued(session)
    token, pin = _send(session, settings, invite)

    assert accept(
        session, Convite, token=token, pin=pin, settings=settings, on_accept=lambda i: i.email
    ) == ("ana@example.com")
    assert invite.status == ACEITO and invite.aceito_em is not None and invite.pin_hash is None
    with pytest.raises(NotFoundError):
        accept(session, Convite, token=token, pin=pin, settings=settings, on_accept=lambda i: 1)
    with pytest.raises(ConflictError):
        requeue(invite)


def test_send_returning_false_is_a_failed_send(session, settings, app_ctx):
    invite = _queued(session)
    assert (
        send_pending(session, Convite, render=render, settings=settings, send=lambda *a: False) == 0
    )
    assert invite.status == PENDENTE and invite.envio_tentativas == 1


def test_root_link_path_has_no_double_slash(session, settings, app_ctx):
    settings.INVITE_LINK_PATH = "/"
    _queued(session)
    mailed: list = []
    send_pending(
        session, Convite, render=render, settings=settings, send=lambda *a: mailed.append(a)
    )
    assert "https://app.example.com/" in mailed[0][2] and "com//" not in mailed[0][2]


def test_accept_callback_error_commits_nothing(session, settings, app_ctx):
    invite = _queued(session)
    token, pin = _send(session, settings, invite)

    def refuse(i):
        i.nome = "changed"
        raise ValidationError("CPF inválido")

    with pytest.raises(ValidationError):
        accept(session, Convite, token=token, pin=pin, settings=settings, on_accept=refuse)
    assert invite.status == ENVIADO and invite.nome == "Ana"
    assert verify_pin(session, Convite, token, pin, settings) is invite


def test_expire_overdue_respects_criteria(session, settings, app_ctx):
    past = datetime.now(UTC) - timedelta(days=1)
    a = _queued(session, email="a@example.com", tenant="a", status=ENVIADO, expira_em=past)
    b = _queued(session, email="b@example.com", tenant="b", status=ENVIADO, expira_em=past)
    expire_overdue(session, Convite, Convite.tenant == "a")
    assert session.scalars(select(Convite.status).order_by(Convite.email)).all() == [
        EXPIRADO,
        ENVIADO,
    ]
    assert (a.status, b.status) == (EXPIRADO, ENVIADO)


@pytest.fixture()
def pg_engine():
    url = os.getenv("BUSKA_CORE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("BUSKA_CORE_TEST_DATABASE_URL not set")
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


def test_concurrent_accepts_are_serialized_by_row_lock_on_postgres(pg_engine, settings, app_ctx):
    with Session(pg_engine) as setup:
        invite = _queued(setup)
        token, pin = _send(setup, settings, invite)

    holder = Session(pg_engine)
    found = find_by_token(holder, Convite, token)
    outcome: list = []

    def contender():
        with Session(pg_engine) as s:
            try:
                accept(s, Convite, token=token, pin=pin, settings=settings, on_accept=lambda i: 1)
                outcome.append("accepted")
            except NotFoundError:
                outcome.append("404")

    t = threading.Thread(target=contender)
    t.start()
    time.sleep(0.5)
    assert t.is_alive(), "second accept should block on the row lock"

    found.status = ACEITO
    holder.commit()
    holder.close()
    t.join(timeout=10)
    assert outcome == ["404"]


def test_cancelled_invite_is_not_requeued_or_sent(session, settings, app_ctx):
    invite = _queued(session, status=CANCELADO)
    with pytest.raises(ConflictError):
        requeue(invite)
    assert send_pending(session, Convite, render=render, settings=settings) == 0


def test_render_error_counts_as_failed_send(session, settings, app_ctx):
    invite = _queued(session)

    def broken(*_):
        raise KeyError("template")

    assert send_pending(session, Convite, render=broken, settings=settings, send=print) == 0
    assert invite.envio_tentativas == 1 and invite.token_hash is None


def test_pin_survives_jwt_secret_rotation_with_own_secret(session, settings, app_ctx):
    settings.INVITE_PIN_SECRET = "invite-pin-secret"
    invite = _queued(session)
    token, pin = _send(session, settings, invite)
    settings.JWT_SECRET_KEY = "rotated-jwt-secret"
    assert verify_pin(session, Convite, token, pin, settings) is invite


def test_invite_cancelled_mid_batch_is_not_sent_on_postgres(pg_engine, settings, app_ctx):
    with Session(pg_engine) as setup:
        _queued(setup, email="a@example.com")
        b_id = _queued(setup, email="b@example.com").id

    mailed: list = []

    def cancel_b_while_rendering(invite, link, pin):
        if invite.id != b_id:
            with Session(pg_engine) as manager:
                manager.get(Convite, b_id).status = CANCELADO
                manager.commit()
        return render(invite, link, pin)

    with Session(pg_engine) as s:
        sent = send_pending(
            s,
            Convite,
            render=cancel_b_while_rendering,
            settings=settings,
            send=lambda to, *e: mailed.append(to),
        )
        assert sent == 1 and mailed == ["a@example.com"]
        assert s.get(Convite, b_id).status == CANCELADO
