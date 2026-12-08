"""Invites: a link token + PIN stored only as hashes, PIN attempt counter, expiry, outbox send job.

The app keeps the model (``ConviteMixin`` plus its tenant FK and pre-filled fields), the e-mail
text (``render``) and what accepting creates (``on_accept``).

These functions commit or roll back the session they get (to take and release row locks),
so call them with no unrelated changes pending.
"""

import hashlib
import hmac
import logging
import secrets
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any, NamedTuple

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from buska_core.auth.models import as_utc, utcnow
from buska_core.auth.reset import hash_reset_token as hash_token
from buska_core.config import Settings
from buska_core.exceptions import ConflictError, NotFoundError, RateLimitError, ValidationError
from buska_core.models import ACEITO, CANCELADO, ENVIADO, EXPIRADO, PENDENTE
from buska_core.notifications import mail_configured, send_email
from buska_core.transaction import transactional

logger = logging.getLogger(__name__)

MSG_INVALID = "Convite inválido ou expirado"
MSG_PIN_LOCKED = "Muitas tentativas de PIN. Peça o reenvio do convite ao gestor."


class InviteEmail(NamedTuple):
    subject: str
    body_plain: str
    body_html: str | None = None
    inline_images: dict[str, bytes | str | Path] | None = None


# (invite, link, pin) -> the e-mail to send.
RenderInvite = Callable[[Any, str, str], InviteEmail]


def hash_pin(secret: str, token: str, pin: str) -> str:
    # Keyed: a plain hash of a 6-digit PIN falls to brute force straight from a DB dump.
    return hmac.new(secret.encode(), f"{token}:{pin.strip()}".encode(), hashlib.sha256).hexdigest()


def issue_credentials(invite: Any, settings: Settings) -> tuple[str, str]:
    """New link token and PIN; only their hashes and the expiry are stored on the invite."""
    token = secrets.token_urlsafe(32)
    pin = f"{secrets.randbelow(1_000_000):06d}"
    invite.token_hash = hash_token(token)
    invite.pin_hash = hash_pin(settings.INVITE_PIN_SECRET, token, pin)
    invite.pin_tentativas = 0
    invite.expira_em = utcnow() + timedelta(days=settings.INVITE_TTL_DAYS)
    return token, pin


def _clear_credentials(invite: Any) -> None:
    invite.token_hash = None
    invite.pin_hash = None
    invite.expira_em = None


def requeue(invite: Any) -> None:
    """Put the invite back in the send queue (resend/renew). The old link and PIN stop working."""
    if invite.status in (ACEITO, CANCELADO):
        raise ConflictError("Este convite já foi aceito ou cancelado")
    invite.status = PENDENTE
    _clear_credentials(invite)
    invite.pin_tentativas = 0
    invite.envio_tentativas = 0
    invite.enviado_em = None


def expire_overdue(session: Session, model: type, *criteria: Any) -> None:
    """Mark sent invites past their expiry EXPIRADO. ``criteria`` narrows it, e.g. to a tenant."""
    m: Any = model
    with transactional(session):
        session.execute(
            update(m)
            .where(m.status == ENVIADO, m.expira_em <= utcnow(), *criteria)
            .values(status=EXPIRADO)
            .execution_options(synchronize_session=False)
        )


def find_by_token(session: Session, model: type, token: str) -> Any:
    """The sent, unexpired invite for this link, row-locked until the caller's transaction ends.

    The lock serializes PIN checks and accepts on one invite, so parallel requests can't
    exceed the attempt limit or accept twice. Unknown, expired, accepted and cancelled
    invites all get the same 404.
    """
    m: Any = model
    invite = session.execute(
        select(m)
        .where(m.token_hash == hash_token(token), m.status == ENVIADO)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if invite is None or invite.expira_em is None or as_utc(invite.expira_em) <= utcnow():
        session.rollback()
        raise NotFoundError(MSG_INVALID)
    return invite


def check_pin(session: Session, invite: Any, token: str, pin: str, settings: Settings) -> None:
    """Raise unless ``pin`` is right. Wrong PINs are counted; past the limit only requeue() helps."""
    if invite.pin_tentativas >= settings.INVITE_PIN_MAX_ATTEMPTS:
        session.rollback()
        raise RateLimitError(MSG_PIN_LOCKED)
    if hmac.compare_digest(invite.pin_hash or "", hash_pin(settings.INVITE_PIN_SECRET, token, pin)):
        return

    m: Any = type(invite)
    with transactional(session):
        attempts = session.execute(
            update(m)
            .where(m.id == invite.id)
            .values(pin_tentativas=m.pin_tentativas + 1)
            .returning(m.pin_tentativas)
        ).scalar_one()
    left = settings.INVITE_PIN_MAX_ATTEMPTS - attempts
    if left <= 0:
        raise RateLimitError(MSG_PIN_LOCKED)
    raise ValidationError(
        f"PIN incorreto. Restam {left} tentativa(s).", details={"tentativas_restantes": left}
    )


def verify_pin(session: Session, model: type, token: str, pin: str, settings: Settings) -> Any:
    """The invite for this link once the PIN is right; the app builds its own response from it."""
    invite = find_by_token(session, model, token)
    check_pin(session, invite, token, pin, settings)
    return invite


def accept[T](
    session: Session,
    model: type,
    *,
    token: str,
    pin: str,
    settings: Settings,
    on_accept: Callable[[Any], T],
) -> T:
    """Verify link and PIN, then run ``on_accept(invite)`` and mark the invite ACEITO, in one commit.

    ``on_accept`` creates what accepting means for the app (an account, a membership...) and
    returns it; raising aborts with nothing committed and the invite still usable. It must not
    commit itself: that would release the row lock before the invite is marked ACEITO.
    """
    invite = verify_pin(session, model, token, pin, settings)
    with transactional(session):
        result = on_accept(invite)
        invite.status = ACEITO
        invite.aceito_em = utcnow()
        invite.pin_hash = None
    return result


def send_pending(
    session: Session,
    model: type,
    *,
    render: RenderInvite,
    settings: Settings,
    send: Callable[..., object] = send_email,
) -> int:
    """Outbox job body: e-mail each queued invite a fresh link and PIN. Returns how many went out.

    Run it inside an app context (send_email reads current_app), from one scheduler process.
    A failed send drops the new credentials and counts an attempt; after
    INVITE_SEND_MAX_ATTEMPTS the invite waits for requeue(). Without mail config the queue is
    left alone in production, while development logs the link and PIN instead.
    """
    base_url = settings.FRONTEND_URL.strip().rstrip("/")
    if not base_url:
        logger.error("FRONTEND_URL is empty: invites stay queued.")
        return 0
    configured = mail_configured()
    if not configured and not settings.DEBUG:
        logger.warning("Mail not configured: invites stay queued.")
        return 0

    m: Any = model
    pending = session.scalars(
        select(m)
        .where(m.status == PENDENTE, m.envio_tentativas < settings.INVITE_SEND_MAX_ATTEMPTS)
        .order_by(m.created_at)
        .limit(settings.INVITE_SEND_BATCH_SIZE)
    ).all()

    sent = 0
    path = settings.INVITE_LINK_PATH.strip("/")
    prefix = f"{base_url}/{path}" if path else base_url
    for invite in pending:
        # It may have been cancelled or accepted since the batch query: lock and recheck.
        session.refresh(invite, with_for_update=True)
        if invite.status != PENDENTE:
            session.rollback()
            continue
        token, pin = issue_credentials(invite, settings)
        link = f"{prefix}/{token}"
        if configured:
            try:
                if send(invite.email, *render(invite, link, pin)) is False:
                    raise RuntimeError("send returned False")
            except Exception as e:
                # Rollback drops the unsaved credentials, also if render broke the session.
                session.rollback()
                with transactional(session):
                    invite.envio_tentativas += 1
                # No traceback: SMTP errors can carry the recipient address.
                logger.error("Failed to send invite %s: %s", invite.id, type(e).__name__)
                continue
        else:
            logger.warning(
                "Development without mail: invite %s link %s PIN %s", invite.id, link, pin
            )

        try:
            with transactional(session):
                invite.status = ENVIADO
                invite.enviado_em = utcnow()
        except Exception as e:
            # The mailed link won't work, but the invite stays queued: next run mails a fresh one.
            logger.error("Sent invite %s but could not save it: %s", invite.id, type(e).__name__)
            continue
        sent += 1
    return sent
