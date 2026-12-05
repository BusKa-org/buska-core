"""Email sending. Reads SMTP config from Flask's current_app.

Logs never include the recipient, user or password (LGPD): only subject and outcome.
"""

import logging
import mimetypes
import smtplib
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

from flask import current_app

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
    msg["From"] = mail_username
    msg["To"] = to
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
