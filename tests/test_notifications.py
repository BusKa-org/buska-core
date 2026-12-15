import os
import smtplib
import uuid
from datetime import UTC, datetime, timedelta
from email import message_from_string
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Session

from buska_core.exceptions import NotFoundError
from buska_core.models import NotificacaoMixin, UUIDPkMixin
from buska_core.notifications import NotificationService, mail_configured, send_email

# Smallest valid GIF, so MIMEImage can detect the subtype.
GIF = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"


@pytest.fixture()
def app():
    app = Flask(__name__)
    app.config.update(
        MAIL_SERVER="smtp.example.com",
        MAIL_USERNAME="noreply@example.com",
        MAIL_PASSWORD="super-secret",
    )
    return app


@pytest.fixture()
def server(app):
    with app.app_context(), patch("buska_core.notifications.smtplib.SMTP") as smtp_cls:
        server = MagicMock()
        smtp_cls.return_value.__enter__.return_value = server
        server.smtp_cls = smtp_cls
        yield server


def _sent_message(server):
    return message_from_string(server.sendmail.call_args[0][2])


def test_mail_configured(app):
    with app.app_context():
        assert mail_configured() is True
        app.config["MAIL_PASSWORD"] = ""
        assert mail_configured() is False


def test_skips_send_when_unconfigured(caplog):
    app = Flask(__name__)
    with app.app_context(), patch("buska_core.notifications.smtplib.SMTP") as smtp:
        assert send_email("user@example.com", "Hi", "body") is False
    smtp.assert_not_called()
    assert "not configured" in caplog.text.lower()


def test_sends_via_smtp_with_tls_and_default_timeout(server):
    assert send_email("user@example.com", "Hi", "plain body", "<p>html body</p>") is True

    server.smtp_cls.assert_called_once_with("smtp.example.com", 587, timeout=10)
    server.starttls.assert_called_once()
    server.login.assert_called_once_with("noreply@example.com", "super-secret")
    assert server.sendmail.call_args[0][1] == "user@example.com"


def test_sets_from_date_and_message_id_headers(app, server):
    app.config["MAIL_SENDER_NAME"] = "BusKá"
    send_email("user@example.com", "Hi", "body")

    msg = _sent_message(server)
    assert str(make_header(decode_header(msg["From"]))) == "BusKá <noreply@example.com>"
    assert parsedate_to_datetime(msg["Date"]).tzinfo is not None
    assert msg["Message-ID"].endswith("@example.com>")


def test_message_id_domain_falls_back_to_mail_server(app, server):
    app.config["MAIL_USERNAME"] = "apikey"
    send_email("user@example.com", "Hi", "body")
    assert _sent_message(server)["Message-ID"].endswith("@smtp.example.com>")


def test_from_is_bare_address_without_sender_name(server):
    send_email("user@example.com", "Hi", "body")
    assert _sent_message(server)["From"] == "noreply@example.com"


def test_timeout_comes_from_config(app, server):
    app.config["MAIL_TIMEOUT_SECONDS"] = 3
    send_email("user@example.com", "Hi", "body")
    assert server.smtp_cls.call_args.kwargs["timeout"] == 3


def test_skips_tls_when_disabled(app, server):
    app.config["MAIL_USE_TLS"] = False
    send_email("user@example.com", "Hi", "body")
    server.starttls.assert_not_called()


def test_inline_images_from_bytes_and_path(server, tmp_path):
    logo = tmp_path / "logo.gif"
    logo.write_bytes(GIF)

    send_email(
        "user@example.com",
        "Hi",
        "body",
        '<img src="cid:logo"><img src="cid:badge">',
        inline_images={"logo": logo, "badge": GIF},
    )

    images = [p for p in _sent_message(server).walk() if p.get_content_maintype() == "image"]
    assert sorted(p["Content-ID"] for p in images) == ["<badge>", "<logo>"]
    assert all(p.get_payload(decode=True) == GIF for p in images)


def test_logs_have_no_personal_data(server, caplog):
    caplog.set_level("DEBUG")
    send_email("user@example.com", "Hi", "body")

    assert "Hi" in caplog.text
    for secret in ("super-secret", "user@example.com", "noreply@example.com"):
        assert secret not in caplog.text


def test_reraises_and_logs_on_smtp_failure(app, caplog):
    with app.app_context(), patch("buska_core.notifications.smtplib.SMTP") as smtp_cls:
        smtp_cls.return_value.__enter__.side_effect = OSError("connection refused")
        with pytest.raises(OSError, match="connection refused"):
            send_email("user@example.com", "Hi", "body")
    assert "Failed to send email" in caplog.text


def test_failure_log_omits_recipient_from_smtp_error(server, caplog):
    server.sendmail.side_effect = smtplib.SMTPRecipientsRefused(
        {"user@example.com": (550, b"no such user")}
    )
    with pytest.raises(smtplib.SMTPRecipientsRefused):
        send_email("user@example.com", "Hi", "body")
    assert "SMTPRecipientsRefused" in caplog.text
    assert "user@example.com" not in caplog.text


def test_inline_svg_from_path(server, tmp_path):
    logo = tmp_path / "logo.svg"
    logo.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"/>')

    send_email("user@example.com", "Hi", "body", '<img src="cid:logo">', {"logo": logo})

    images = [p for p in _sent_message(server).walk() if p.get_content_maintype() == "image"]
    assert [p.get_content_type() for p in images] == ["image/svg+xml"]


class Base(DeclarativeBase):
    pass


class Usuario(UUIDPkMixin, Base):
    __tablename__ = "usuario"


class Notificacao(NotificacaoMixin, Base):
    __tablename__ = "notificacoes"


class FakeSender:
    def __init__(self):
        self.sent = []
        self.data = []

    def send(self, token, title, body):
        self.sent.append((token, title, body))

    def send_data(self, token, data, collapse_key):
        self.data.append((token, data, collapse_key))


@pytest.fixture(params=["sqlite", "postgresql"])
def session(request):
    url = "sqlite://"
    if request.param == "postgresql":
        url = os.getenv("BUSKA_CORE_TEST_DATABASE_URL") or pytest.skip("no PostgreSQL URL")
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


@pytest.fixture()
def sender():
    return FakeSender()


@pytest.fixture()
def service(session, sender):
    return NotificationService(session, Notificacao, sender)


@pytest.fixture()
def users(session):
    maria, joao = Usuario(id=uuid.uuid4()), Usuario(id=uuid.uuid4())
    session.add_all([maria, joao])
    session.commit()
    return maria.id, joao.id


def _seed(service, user_id, count):
    base = datetime(2026, 1, 1, tzinfo=UTC)
    created = []
    for i in range(count):
        n = service.create(user_id, f"t{i}", "m")
        n.created_at = base + timedelta(minutes=i)
        created.append(n)
    service.session.commit()
    return created


def test_create_pushes_only_after_commit(service, sender, users):
    n = service.create(users[0], "Aviso", "Saiu", push_token="tok")
    assert sender.sent == []
    service.session.commit()
    assert sender.sent == [("tok", "Aviso", "Saiu")]
    assert n.enviada is False and n.data_envio is not None


def test_rollback_drops_queued_push(service, sender, users):
    service.create(users[0], "Aviso", "Saiu", push_token="tok")
    service.session.rollback()
    service.session.commit()
    assert sender.sent == []


def test_create_without_token_or_sender_does_not_push(session, sender, users):
    NotificationService(session, Notificacao, sender).create(users[0], "A", "B")
    NotificationService(session, Notificacao).create(users[0], "A", "B", push_token="tok")
    session.commit()
    assert sender.sent == []


def test_list_is_newest_first_paginated_and_owned(service, users):
    _seed(service, users[0], 3)
    _seed(service, users[1], 1)
    assert [n.titulo for n in service.list(users[0])] == ["t2", "t1", "t0"]
    assert [n.titulo for n in service.list(users[0], limit=1, offset=1)] == ["t1"]


def test_list_filters_by_read_state_and_counts_unread(service, users):
    first, _ = _seed(service, users[0], 2)
    service.mark_read(users[0], first.id)
    assert [n.titulo for n in service.list(users[0], read=True)] == ["t0"]
    assert [n.titulo for n in service.list(users[0], read=False)] == ["t1"]
    assert service.unread_count(users[0]) == 1
    assert service.unread_count(users[1]) == 0


def test_cannot_touch_someone_elses_notification(service, users):
    (theirs,) = _seed(service, users[1], 1)
    with pytest.raises(NotFoundError):
        service.mark_read(users[0], theirs.id)
    with pytest.raises(NotFoundError):
        service.delete(users[0], theirs.id)
    assert service.unread_count(users[1]) == 1


def test_delete_one_and_all(service, users):
    mine = _seed(service, users[0], 3)
    _seed(service, users[1], 1)
    service.delete(users[0], mine[0].id)
    assert len(service.list(users[0])) == 2
    assert service.delete_all(users[0]) == 2
    assert service.list(users[0]) == []
    assert len(service.list(users[1])) == 1


def test_push_data_sends_now_and_never_raises(service, sender):
    service.push_data("tok", {"lat": "1"}, "loc")
    assert sender.data == [("tok", {"lat": "1"}, "loc")]
    sender.send_data = MagicMock(side_effect=RuntimeError("boom"))
    service.push_data("tok", {}, "loc")
    service.push_data(None, {}, "loc")
    sender.send_data.assert_called_once()
