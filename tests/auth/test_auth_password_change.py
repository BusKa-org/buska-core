import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from buska_core.auth import change_password, verify_password
from buska_core.exceptions import RateLimitError, ValidationError

from .conftest import PASSWORD, ResetToken

NEW = "a-fresh-passphrase"


def _change(session, settings, user, current=PASSWORD, new=NEW, confirm=None, **kw):
    change_password(
        session,
        user=user,
        current_password=current,
        new_password=new,
        confirmation=new if confirm is None else confirm,
        settings=settings,
        **kw,
    )


def test_success_updates_hash_resets_counters_and_revokes(session, settings, user):
    user.falhas_troca_senha = 3
    session.add(
        ResetToken(
            user_id=user.id,
            token_hash=hashlib.sha256(b"t").hexdigest(),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    )
    session.commit()
    notified: list = []

    _change(
        session,
        settings,
        user,
        token_model=ResetToken,
        on_changed=lambda u, when: notified.append((u, when)),
    )

    session.refresh(user)
    assert verify_password(user.senha_hash, NEW)
    assert user.falhas_troca_senha == 0
    assert user.troca_senha_bloqueada_ate is None
    assert user.senha_alterada_em is not None
    assert session.scalars(select(ResetToken)).all() == []
    [(u, when)] = notified
    assert u is user and when.tzinfo is not None and when.utcoffset() == timedelta(0)


def test_failing_notification_does_not_undo_change(session, settings, user):
    def boom(u, when):
        raise RuntimeError("smtp down")

    _change(session, settings, user, on_changed=boom)
    session.refresh(user)
    assert verify_password(user.senha_hash, NEW)


def test_same_password_rejected_without_counting(session, settings, user):
    with pytest.raises(ValidationError, match="diferente"):
        _change(session, settings, user, new=PASSWORD)
    assert not user.falhas_troca_senha


def test_mismatch_and_weak_password(session, settings, user):
    with pytest.raises(ValidationError, match="coincidem"):
        _change(session, settings, user, confirm="something-else")
    with pytest.raises(ValidationError, match="comum"):
        _change(session, settings, user, new="password123")
    session.refresh(user)
    assert verify_password(user.senha_hash, PASSWORD)


def test_wrong_current_password_locks_after_n_strikes(session, settings, user):
    s = replace(settings, password_change_max_failures=3)
    for expected in (1, 2):
        with pytest.raises(ValidationError, match="incorreta"):
            _change(session, s, user, current="wrong-one")
        session.refresh(user)  # the failure was committed despite the error
        assert user.falhas_troca_senha == expected

    with pytest.raises(ValidationError, match="incorreta"):
        _change(session, s, user, current="wrong-one")
    session.refresh(user)
    assert user.falhas_troca_senha == 0
    assert user.troca_senha_bloqueada_ate is not None

    with pytest.raises(RateLimitError, match="15 minutos"):
        _change(session, s, user)  # right password still refused while locked


def test_expired_lock_allows_change(session, settings, user):
    user.troca_senha_bloqueada_ate = datetime.now(UTC) - timedelta(seconds=1)
    session.commit()
    _change(session, settings, user)
    session.refresh(user)
    assert verify_password(user.senha_hash, NEW)
