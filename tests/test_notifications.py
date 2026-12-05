import smtplib
from email import message_from_string
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask

from buska_core.notifications import mail_configured, send_email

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
