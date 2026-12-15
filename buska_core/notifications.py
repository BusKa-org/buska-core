"""Email sending and the in-app notification inbox.

Email reads SMTP config from Flask's current_app. Logs never include the
recipient, user or password (LGPD): only subject and outcome.
"""

import logging
import mimetypes
import smtplib
from datetime import UTC, datetime
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from typing import Any

from flask import current_app
from sqlalchemy import delete as sql_delete, func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from buska_core.exceptions import NotFoundError
from buska_core.push import PushSender, push_after_commit, send_safely
from buska_core.transaction import transactional

logger = logging.getLogger(__name__)

DEFAULT_SMTP_TIMEOUT_SECONDS = 10


def mail_configured() -> bool:
    """True only when MAIL_SERVER, MAIL_USERNAME and MAIL_PASSWORD are all set."""
    config = current_app.config
    return all(config.get(key) for key in ("MAIL_SERVER", "MAIL_USERNAME", "MAIL_PASSWORD"))


def send_email(
    to: str,
    subject: str,
    body_plain: str,
    body_html: str | None = None,
    inline_images: dict[str, bytes | str | Path] | None = None,
) -> bool:
    """Send an email using the current Flask app's MAIL_* config.

    Returns False without sending when mail isn't configured. SMTP failures
    propagate so the caller decides what to do. `inline_images` maps a
    Content-ID to image bytes or a file path; the HTML references it as `cid:<id>`.
    """
    if not mail_configured():
        logger.warning(
            "Mail not configured (MAIL_SERVER/MAIL_USERNAME/MAIL_PASSWORD). Skipping send."
        )
        return False

    config = current_app.config
    mail_username = config["MAIL_USERNAME"]

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = formataddr((config.get("MAIL_SENDER_NAME", ""), mail_username))
    msg["To"] = to
    # Spam filters penalize messages missing Date/Message-ID.
    msg["Date"] = formatdate(localtime=True)
    # Fallback avoids make_msgid's getfqdn() lookup, which also leaks the host name.
    msg["Message-ID"] = make_msgid(domain=mail_username.partition("@")[2] or config["MAIL_SERVER"])
    msg.attach(MIMEText(body_plain, "plain", "utf-8"))

    if body_html and inline_images:
        related = MIMEMultipart("related")
        related.attach(MIMEText(body_html, "html", "utf-8"))
        for cid, image in inline_images.items():
            if isinstance(image, bytes | bytearray):
                data, subtype = bytes(image), None
            else:
                data = Path(image).read_bytes()
                guessed = mimetypes.guess_type(str(image))[0] or ""
                subtype = guessed.removeprefix("image/") if guessed.startswith("image/") else None
            part = MIMEImage(data, subtype)  # subtype None -> sniffed; svg can only come by path
            part.add_header("Content-ID", f"<{cid}>")
            part.add_header("Content-Disposition", "inline")
            related.attach(part)
        msg.attach(related)
    elif body_html:
        msg.attach(MIMEText(body_html, "html", "utf-8"))

    try:
        with smtplib.SMTP(
            config["MAIL_SERVER"],
            config.get("MAIL_PORT", 587),
            timeout=config.get("MAIL_TIMEOUT_SECONDS", DEFAULT_SMTP_TIMEOUT_SECONDS),
        ) as server:
            if config.get("MAIL_USE_TLS", True):
                server.starttls()
            server.login(mail_username, config["MAIL_PASSWORD"])
            server.sendmail(mail_username, to, msg.as_string())
    except Exception as e:
        # No traceback: SMTP errors such as SMTPRecipientsRefused carry the recipient address.
        logger.error("Failed to send email subject=%r error=%s", subject, type(e).__name__)
        raise

    logger.info("Email sent subject=%r", subject)
    return True


class NotificationService:
    """Inbox CRUD for one concrete ``NotificacaoMixin`` model, plus optional push.

    Picking the audience (who gets a notification) stays in each app: loop over
    it calling ``create()`` inside one ``transactional()`` block, and the pushes
    go out only once that block commits.
    """

    not_found_message = "Notificação não encontrada."

    def __init__(self, session: Session, model: type[Any], sender: PushSender | None = None):
        self.session = session
        self.model = model
        self.sender = sender

    def create(
        self, usuario_id: Any, titulo: str, mensagem: str, push_token: str | None = None
    ) -> Any:
        """Add a notification to the session (the caller commits) and queue its push."""
        notification = self.model(
            usuario_id=usuario_id,
            titulo=titulo,
            mensagem=mensagem,
            enviada=False,
            data_envio=datetime.now(UTC),
        )
        self.session.add(notification)
        sender = self.sender
        if sender and push_token:
            push_after_commit(self.session, lambda: sender.send(push_token, titulo, mensagem))
        return notification

    def push_data(self, push_token: str | None, data: dict[str, str], collapse_key: str) -> None:
        """Silent data-only push, sent now (nothing stored). Never raises."""
        sender = self.sender
        if sender and push_token:
            send_safely(lambda: sender.send_data(push_token, data, collapse_key))

    def query(self, usuario_id: Any) -> Select[Any]:
        return select(self.model).where(self.model.usuario_id == usuario_id)

    def list(
        self, usuario_id: Any, limit: int = 30, offset: int = 0, read: bool | None = None
    ) -> list[Any]:
        """Newest first. ``read`` filters by read state; None returns both."""
        stmt = self.query(usuario_id)
        if read is not None:
            stmt = stmt.where(self.model.enviada.is_(read))
        stmt = stmt.order_by(self.model.created_at.desc(), self.model.id.desc())
        return list(self.session.scalars(stmt.offset(offset).limit(limit)))

    def unread_count(self, usuario_id: Any) -> int:
        stmt = self.query(usuario_id).where(self.model.enviada.is_(False))
        return self.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0

    def get(self, usuario_id: Any, notification_id: Any) -> Any:
        """The user's own notification; someone else's is reported as missing, not forbidden."""
        notification = self.session.scalar(
            self.query(usuario_id).where(self.model.id == notification_id)
        )
        if notification is None:
            raise NotFoundError(self.not_found_message)
        return notification

    def mark_read(self, usuario_id: Any, notification_id: Any) -> Any:
        notification = self.get(usuario_id, notification_id)
        with transactional(self.session):
            notification.enviada = True
        return notification

    def delete(self, usuario_id: Any, notification_id: Any) -> None:
        notification = self.get(usuario_id, notification_id)
        with transactional(self.session):
            self.session.delete(notification)

    def delete_all(self, usuario_id: Any) -> int:
        """Returns how many were deleted."""
        stmt = sql_delete(self.model).where(self.model.usuario_id == usuario_id)
        with transactional(self.session):
            result = self.session.execute(stmt)
        return int(result.rowcount)  # type: ignore[attr-defined]
