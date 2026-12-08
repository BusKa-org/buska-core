from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from buska_core.push import FcmPushSender, push_after_commit, send_safely


@pytest.fixture()
def session():
    with Session(create_engine("sqlite://")) as s:
        yield s


def test_queued_push_runs_once_on_commit(session):
    send = MagicMock()
    push_after_commit(session, send)
    session.commit()
    session.commit()
    send.assert_called_once()


def test_queued_push_dropped_on_close(session):
    send = MagicMock()
    session.connection()
    push_after_commit(session, send)
    session.close()
    session.commit()
    send.assert_not_called()


def test_savepoint_rollback_keeps_outer_push(session):
    send = MagicMock()
    session.connection()
    push_after_commit(session, send)
    session.begin_nested().rollback()
    session.commit()
    send.assert_called_once()


def test_savepoint_rollback_drops_push_queued_inside_it(session):
    send = MagicMock()
    session.connection()
    savepoint = session.begin_nested()
    push_after_commit(session, send)
    savepoint.rollback()
    session.commit()
    send.assert_not_called()


def test_failing_push_does_not_break_commit_nor_log_token(session, caplog):
    push_after_commit(session, MagicMock(side_effect=RuntimeError("token=secret-tok")))
    session.commit()
    assert "RuntimeError" in caplog.text
    assert "secret-tok" not in caplog.text


def test_send_safely_swallows_errors():
    send_safely(MagicMock(side_effect=ValueError))


@patch("firebase_admin.messaging.send")
def test_fcm_skips_when_firebase_not_initialized(send):
    with patch("firebase_admin._apps", {}):
        FcmPushSender().send("tok", "t", "b")
    send.assert_not_called()


@patch("firebase_admin.messaging.send")
def test_fcm_notification_and_data_messages(send):
    with patch("firebase_admin._apps", {"[DEFAULT]": object()}):
        FcmPushSender(data_ttl_seconds=45).send("tok", "Title", "Body")
        FcmPushSender(data_ttl_seconds=45).send_data("tok", {"k": "v"}, "loc")
    note, data = (c.args[0] for c in send.call_args_list)
    assert note.token == "tok" and note.notification.title == "Title"
    assert data.notification is None and data.data == {"k": "v"}
    assert data.android.priority == "high" and data.android.collapse_key == "loc"
    assert data.android.ttl.total_seconds() == 45
