import math
import uuid

import pytest

from buska_core.exceptions import ValidationError
from buska_core.validation import (
    validate_coordinates,
    validate_cpf,
    validate_email,
    validate_password,
    validate_uuid,
)


def test_validate_uuid_accepts_valid_uuid4():
    value = str(uuid.uuid4())
    assert validate_uuid(value) == uuid.UUID(value)


def test_validate_uuid_rejects_garbage():
    with pytest.raises(ValidationError):
        validate_uuid("not-a-uuid")


def test_validate_uuid_error_message_includes_field_name():
    with pytest.raises(ValidationError, match="Motorista ID"):
        validate_uuid("nope", field_name="Motorista ID")


def test_validate_email_lowercases_and_strips():
    assert validate_email("  Foo@Example.COM  ") == "foo@example.com"


def test_validate_email_rejects_malformed():
    with pytest.raises(ValidationError):
        validate_email("not-an-email")


def test_validate_email_rejects_default_disposable_domain():
    with pytest.raises(ValidationError):
        validate_email("user@tempmail.com")


def test_validate_email_accepts_custom_disposable_domains():
    with pytest.raises(ValidationError):
        validate_email("user@example.com", disposable_domains=frozenset({"example.com"}))


def test_validate_password_returns_password_unchanged():
    assert validate_password("  hunter22  ") == "  hunter22  "


def test_validate_password_counts_whitespace():
    assert validate_password(" pass12 ") == " pass12 "


def test_validate_uuid_round_trips_v1():
    value = str(uuid.uuid1())
    assert str(validate_uuid(value)) == value


@pytest.mark.parametrize("lat,lon", [(0, 0), (-90, -180), (90, 180), (-7.115, -34.86)])
def test_validate_coordinates_accepts_in_range(lat, lon):
    validate_coordinates(lat, lon)


@pytest.mark.parametrize(
    "lat,lon", [(90.1, 0), (-90.1, 0), (0, 180.1), (0, -180.1), (math.nan, 0), (0, math.nan)]
)
def test_validate_coordinates_rejects_out_of_range(lat, lon):
    with pytest.raises(ValidationError, match="Coordenada inválida"):
        validate_coordinates(lat, lon)


@pytest.mark.parametrize("cpf", ["529.982.247-25", "52998224725", " 529 982 247 25 "])
def test_validate_cpf_accepts_valid_and_returns_digits(cpf):
    assert validate_cpf(cpf) == "52998224725"


@pytest.mark.parametrize(
    "cpf,match",
    [
        ("123", "11 dígitos"),
        ("111.111.111-11", "CPF inválido"),
        ("529.982.247-35", "primeiro"),
        ("529.982.247-24", "segundo"),
        ("٥٢٩٩٨٢٢٤٧٢٥", "11 dígitos"),
    ],
)
def test_validate_cpf_rejects_invalid(cpf, match):
    with pytest.raises(ValidationError, match=match):
        validate_cpf(cpf)


def test_validate_password_rejects_too_short():
    with pytest.raises(ValidationError, match="mínimo 8"):
        validate_password("short")


def test_validate_password_respects_custom_min_length():
    with pytest.raises(ValidationError, match="mínimo 12"):
        validate_password("shortish", min_length=12)


def test_validate_password_rejects_whitespace_only():
    with pytest.raises(ValidationError):
        validate_password(" " * 10)


def test_validate_cpf_rejects_non_string():
    with pytest.raises(ValidationError):
        validate_cpf(None)  # type: ignore[arg-type]
