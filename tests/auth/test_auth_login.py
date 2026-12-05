import logging

import pytest
from flask_jwt_extended import decode_token
from sqlalchemy import select

from buska_core.auth import login
from buska_core.exceptions import ForbiddenError, RateLimitError, UnauthorizedError

from .conftest import PASSWORD, LoginTentativa, User

AUDIT = logging.getLogger("test.audit")


def _login(session, settings, email, password, **kw):
    return login(
        session,
        email=email,
        password=password,
        user_loader=lambda e: session.scalar(select(User).where(User.email == e)),
        attempt_model=LoginTentativa,
        audit_logger=AUDIT,
        settings=settings,
        **kw,
    )


def test_success_issues_jwt_with_claims_and_clears_failures(session, settings, user, app_ctx):
    with pytest.raises(UnauthorizedError):
        _login(session, settings, user.email, "wrong")
    result = _login(
        session, settings, " Maria.Silva@Example.com ", PASSWORD, claims=lambda u: {"role": "admin"}
    )
    decoded = decode_token(result.token)
    assert decoded["sub"] == str(user.id)
    assert decoded["role"] == "admin"
    assert result.user is user
    assert session.get(LoginTentativa, user.email) is None


@pytest.mark.parametrize(
    "email, password",
    [("", PASSWORD), (None, PASSWORD), ("maria.silva@example.com", ""), ("not-an-email", "x")],
)
def test_missing_or_malformed_credentials(session, settings, user, email, password):
    with pytest.raises(UnauthorizedError, match="Credenciais inválidas"):
        _login(session, settings, email, password)


def test_unknown_user_and_wrong_password_look_the_same(session, settings, user):
    with pytest.raises(UnauthorizedError) as a:
        _login(session, settings, "ghost@example.com", PASSWORD)
    with pytest.raises(UnauthorizedError) as b:
        _login(session, settings, user.email, "wrong-password")
    assert a.value.message == b.value.message
    assert session.get(LoginTentativa, "ghost@example.com").falhas == 1
    assert session.get(LoginTentativa, user.email).falhas == 1


def test_lockout_refuses_even_the_right_password(session, settings, user, app_ctx, caplog):
    for _ in range(5):
        with pytest.raises(UnauthorizedError):
            _login(session, settings, user.email, "wrong-password")
    with pytest.raises(RateLimitError):
        _login(session, settings, user.email, PASSWORD)
    assert caplog.records[-1].reason == "locked"
    # Attempts during the lock don't count.
    assert session.get(LoginTentativa, user.email).falhas == 5


def test_pre_login_checks_run_after_password_and_can_refuse(session, settings, user, app_ctx):
    seen: list = []

    def disabled(u):
        seen.append(u)
        raise ForbiddenError("Conta desativada")

    with pytest.raises(UnauthorizedError):
        _login(session, settings, user.email, "wrong-password", pre_login_checks=[disabled])
    assert seen == []

    with pytest.raises(ForbiddenError, match="desativada"):
        _login(session, settings, user.email, PASSWORD, pre_login_checks=[lambda u: None, disabled])
    assert seen == [user]


def test_user_without_password_hash_cannot_log_in(session, settings, user):
    user.senha_hash = None
    session.commit()
    with pytest.raises(UnauthorizedError):
        _login(session, settings, user.email, PASSWORD)


def test_audit_never_logs_email_or_password(session, settings, user, app_ctx, caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(UnauthorizedError):
        _login(session, settings, "ghost@example.com", "wrong-password")
    with pytest.raises(UnauthorizedError):
        _login(session, settings, user.email, "wrong-password")
    _login(session, settings, user.email, PASSWORD)

    records = [r for r in caplog.records if r.name == "test.audit"]
    assert [r.reason for r in records] == ["user_not_found", "invalid_password", "ok"]
    for r in caplog.records:
        text = r.getMessage() + repr(r.__dict__)
        for secret in ("ghost@example.com", user.email, "wrong-password", PASSWORD):
            assert secret not in text
