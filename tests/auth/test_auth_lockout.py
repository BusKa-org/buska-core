import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from buska_core.auth import AuthSettings, clear_failures, ensure_not_locked, register_failure
from buska_core.auth.lockout import lockout_delay_seconds, wait_text
from buska_core.exceptions import RateLimitError

from .conftest import LoginTentativa

EMAIL = "someone@example.com"


def test_delay_schedule():
    s = AuthSettings()
    assert [lockout_delay_seconds(n, s) for n in range(0, 11)] == [
        0, 0, 0, 0, 0, 30, 60, 120, 240, 480, 900,
    ]  # fmt: skip
    assert lockout_delay_seconds(10_000, s) == 900


def test_delay_schedule_follows_settings():
    s = replace(
        AuthSettings(),
        login_free_failures=1,
        login_base_delay_seconds=5,
        login_max_delay_seconds=12,
    )
    assert [lockout_delay_seconds(n, s) for n in range(1, 5)] == [0, 5, 10, 12]


@pytest.mark.parametrize(
    "seconds, text",
    [
        (0.2, "1 segundo"),
        (29.5, "30 segundos"),
        (59, "59 segundos"),
        (60, "1 minuto"),
        (200, "4 minutos"),
    ],
)
def test_wait_text(seconds, text):
    assert wait_text(seconds) == text


def test_locks_after_free_failures_and_key_is_normalized(session, settings):
    waits = [register_failure(session, LoginTentativa, EMAIL, settings) for _ in range(4)]
    assert waits == [0, 0, 0, 0]
    ensure_not_locked(session, LoginTentativa, EMAIL, settings)

    assert register_failure(session, LoginTentativa, "  SomeOne@Example.com ", settings) == 30
    with pytest.raises(RateLimitError) as exc:
        ensure_not_locked(session, LoginTentativa, EMAIL.upper(), settings)
    assert exc.value.status_code == 429
    assert "segundos" in exc.value.message


def test_expired_lock_lets_through(session, settings):
    for _ in range(5):
        register_failure(session, LoginTentativa, EMAIL, settings)
    session.execute(
        update(LoginTentativa).values(bloqueado_ate=datetime.now(UTC) - timedelta(seconds=1))
    )
    session.commit()
    ensure_not_locked(session, LoginTentativa, EMAIL, settings)


def test_stale_streak_restarts_and_stale_rows_are_pruned(session, settings):
    for _ in range(4):
        register_failure(session, LoginTentativa, EMAIL, settings)
    old = datetime.now(UTC) - settings.login_failure_window - timedelta(minutes=1)
    session.execute(update(LoginTentativa).values(atualizado_em=old))
    session.commit()
    session.add(LoginTentativa(chave="ghost@example.com", falhas=3, atualizado_em=old))
    session.commit()

    assert register_failure(session, LoginTentativa, EMAIL, settings) == 0
    assert session.get(LoginTentativa, EMAIL).falhas == 1
    assert session.get(LoginTentativa, "ghost@example.com") is None


def test_cleanup_keeps_rows_that_are_still_locked(session, settings):
    now = datetime.now(UTC)
    old = now - settings.login_failure_window - timedelta(minutes=1)
    session.add(
        LoginTentativa(
            chave="locked@example.com",
            falhas=9,
            atualizado_em=old,
            bloqueado_ate=now + timedelta(hours=1),
        )
    )
    session.commit()
    register_failure(session, LoginTentativa, EMAIL, settings)
    with pytest.raises(RateLimitError):
        ensure_not_locked(session, LoginTentativa, "locked@example.com", settings)


def test_clear_failures(session, settings):
    for _ in range(5):
        register_failure(session, LoginTentativa, EMAIL, settings)
    clear_failures(session, LoginTentativa, EMAIL.upper(), settings)
    ensure_not_locked(session, LoginTentativa, EMAIL, settings)
    assert session.get(LoginTentativa, EMAIL) is None
    clear_failures(session, LoginTentativa, EMAIL, settings)  # no row: no error


def test_concurrent_failures_are_not_lost_on_postgres(pg_engine, settings):
    n = 8
    barrier = threading.Barrier(n)
    errors: list[BaseException] = []

    def worker():
        try:
            with Session(pg_engine) as s:
                barrier.wait()
                register_failure(s, LoginTentativa, EMAIL, settings)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    with Session(pg_engine) as s:
        row = s.get(LoginTentativa, EMAIL)
        assert row.falhas == n
        assert row.bloqueado_ate > datetime.now(UTC)
        with pytest.raises(RateLimitError):
            ensure_not_locked(s, LoginTentativa, EMAIL, settings)
