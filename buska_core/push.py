"""Push notifications: a pluggable sender, and a queue that sends only after the DB commit.

``FcmPushSender`` needs the ``firebase`` extra.
"""

import logging
from collections.abc import Callable
from datetime import timedelta
from typing import Any, Protocol

from sqlalchemy import event
from sqlalchemy.orm import Session, SessionTransaction

logger = logging.getLogger(__name__)

_PENDING_KEY = "buska_core.pending_push"


class PushSender(Protocol):
    def send(self, token: str, title: str, body: str) -> None: ...

    def send_data(self, token: str, data: dict[str, str], collapse_key: str) -> None: ...


class FcmPushSender:
    """Firebase Cloud Messaging. Silently skips when Firebase isn't initialized (dev)."""

    def __init__(self, data_ttl_seconds: int = 30) -> None:
        self.data_ttl = timedelta(seconds=data_ttl_seconds)

    def send(self, token: str, title: str, body: str) -> None:
        from firebase_admin import messaging

        if self._ready():
            messaging.send(
                messaging.Message(
                    notification=messaging.Notification(title=title, body=body), token=token
                )
            )

    def send_data(self, token: str, data: dict[str, str], collapse_key: str) -> None:
        from firebase_admin import messaging

        if self._ready():
            messaging.send(
                messaging.Message(
                    data=data,
                    token=token,
                    android=messaging.AndroidConfig(
                        priority="high", ttl=self.data_ttl, collapse_key=collapse_key
                    ),
                )
            )

    @staticmethod
    def _ready() -> bool:
        import firebase_admin

        if firebase_admin._apps:
            return True
        logger.debug("Firebase not initialized; push skipped.")
        return False


def send_safely(send: Callable[[], Any]) -> None:
    """Run a push call; a push failure must never break the request or job that triggered it."""
    try:
        send()
    except Exception as e:
        # Type only: FCM errors can carry the device token.
        logger.warning("Push failed error=%s", type(e).__name__)


def push_after_commit(session: Session, send: Callable[[], Any]) -> None:
    """Queue ``send`` to run once ``session`` commits; dropped if it rolls back instead."""
    tx = session.get_nested_transaction() or session.get_transaction()
    session.info.setdefault(_PENDING_KEY, []).append((tx, send))


@event.listens_for(Session, "after_commit")
def _send_pending(session: Session) -> None:
    for _, send in session.info.pop(_PENDING_KEY, []):
        send_safely(send)


def _within(tx: SessionTransaction | None, ended: SessionTransaction) -> bool:
    while tx is not None:
        if tx is ended:
            return True
        tx = tx.parent
    return False


@event.listens_for(Session, "after_soft_rollback")
def _drop_rolled_back(session: Session, previous_transaction: SessionTransaction) -> None:
    # A rolled-back savepoint drops only the pushes queued inside it.
    if pending := session.info.get(_PENDING_KEY):
        session.info[_PENDING_KEY] = [p for p in pending if not _within(p[0], previous_transaction)]


@event.listens_for(Session, "after_transaction_end")
def _drop_pending(session: Session, transaction: SessionTransaction) -> None:
    # Runs after after_commit, so anything still queued here belongs to a rollback or close.
    if transaction.parent is None:
        session.info.pop(_PENDING_KEY, None)
