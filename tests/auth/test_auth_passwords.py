import hashlib
import io
from dataclasses import replace

import pytest

from buska_core.auth import (
    DEFAULT_COMMON_PASSWORDS,
    AuthSettings,
    hash_password,
    is_password_breached,
    passwords as passwords_module,
    validate_new_password,
    verify_password,
)
from buska_core.exceptions import ValidationError

NO_HIBP = AuthSettings(breach_check_enabled=False)


def test_hash_roundtrip_and_salted():
    h = hash_password("s3cret-pass")
    assert h.startswith("scrypt:")
    assert h != hash_password("s3cret-pass")
    assert verify_password(h, "s3cret-pass")
    assert not verify_password(h, "s3cret-pasS")


def test_hash_method_is_a_parameter():
    assert hash_password("x" * 10, method="pbkdf2:sha256").startswith("pbkdf2:sha256")


@pytest.mark.parametrize("stored, given", [(None, "x"), ("", "x"), ("hash", None), ("hash", "")])
def test_verify_rejects_missing_values(stored, given):
    assert verify_password(stored, given) is False


def test_length_bounds():
    s = replace(NO_HIBP, password_min_length=10, password_max_length=12)
    with pytest.raises(ValidationError, match="mínimo 10"):
        validate_new_password("a1b2c3d4e", settings=s)
    with pytest.raises(ValidationError, match="máximo 12"):
        validate_new_password("a1b2c3d4e5f6g", settings=s)
    assert validate_new_password("a1b2c3d4e5", settings=s) == "a1b2c3d4e5"
    assert validate_new_password("a1b2c3d4e5f6", settings=s) == "a1b2c3d4e5f6"


def test_password_is_never_altered():
    pw = "  Ünïcode pass  "
    assert validate_new_password(pw, settings=NO_HIBP) is pw


@pytest.mark.parametrize("pw", ["PASSWORD123", "Senha123", "aaaaaaaaaa", "1111111111111"])
def test_rejects_common_and_single_char(pw):
    with pytest.raises(ValidationError, match="comum"):
        validate_new_password(pw, settings=NO_HIBP)


def test_common_list_is_extendable_and_product_terms_not_baked_in():
    assert "buska123" not in DEFAULT_COMMON_PASSWORDS
    validate_new_password("buska123", settings=NO_HIBP)
    s = replace(NO_HIBP, common_passwords=DEFAULT_COMMON_PASSWORDS | {"buska123"})
    with pytest.raises(ValidationError, match="comum"):
        validate_new_password("BusKa123", settings=s)


def test_rejects_email_local_part_and_name():
    with pytest.raises(ValidationError, match="e-mail"):
        validate_new_password("xxMaria.Silvaxx", email="maria.silva@x.com", settings=NO_HIBP)
    with pytest.raises(ValidationError, match="nome"):
        validate_new_password("Gabriela", name="Gabriela Souza", settings=NO_HIBP)
    # Short e-mail local parts / names would reject too much; contained name is allowed.
    validate_new_password("joe-is-great", email="joe@x.com", settings=NO_HIBP)
    validate_new_password("Gabriela2026!", name="Gabriela", settings=NO_HIBP)


def _fake_hibp(monkeypatch, body: str | Exception):
    calls: list = []

    def fake_urlopen(request, timeout):
        calls.append((request.full_url, timeout))
        if isinstance(body, Exception):
            raise body
        return io.BytesIO(body.encode())

    monkeypatch.setattr(passwords_module.urllib.request, "urlopen", fake_urlopen)
    return calls


def _sha1(pw: str) -> str:
    return hashlib.sha1(pw.encode()).hexdigest().upper()


def test_breached_password_rejected_and_only_prefix_sent(monkeypatch):
    pw = "leaked-password-1"
    digest = _sha1(pw)
    calls = _fake_hibp(monkeypatch, f"0000000000000000000000000000000000A:0\r\n{digest[5:]}:42\r\n")
    s = replace(NO_HIBP, breach_check_enabled=True, breach_check_timeout_seconds=0.5)
    with pytest.raises(ValidationError, match="vazamentos"):
        validate_new_password(pw, settings=s)
    url, timeout = calls[0]
    assert url == s.breach_check_url + digest[:5]
    assert digest[5:] not in url and pw not in url
    assert timeout == 0.5


def test_padding_entries_with_zero_count_are_not_breaches(monkeypatch):
    pw = "fine-password-1"
    _fake_hibp(monkeypatch, f"{_sha1(pw)[5:]}:0\n")
    assert not is_password_breached(pw, AuthSettings())


def test_breach_lookup_fails_open(monkeypatch):
    _fake_hibp(monkeypatch, TimeoutError("slow"))
    s = replace(NO_HIBP, breach_check_enabled=True)
    assert validate_new_password("fine-password-1", settings=s) == "fine-password-1"


def test_breach_check_disabled_makes_no_call(monkeypatch):
    calls = _fake_hibp(monkeypatch, "")
    validate_new_password("fine-password-1", settings=NO_HIBP)
    assert calls == []
