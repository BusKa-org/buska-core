"""Generic input validators."""

import re
import uuid

from buska_core.exceptions import ValidationError

DEFAULT_DISPOSABLE_EMAIL_DOMAINS = frozenset(
    {
        "tempmail.com",
        "codgal.com",
        "quantyti.com",
        "virgilian.com",
        "throwaway.email",
        "guerrillamail.com",
        "10minutemail.com",
    }
)

_EMAIL_PATTERN = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")


def validate_uuid(value: str, field_name: str = "ID") -> uuid.UUID:
    """Validate UUID format, raising ValidationError on failure."""
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        raise ValidationError(f"{field_name} deve ser um UUID válido") from None


def validate_email(
    email: str,
    *,
    disposable_domains: frozenset[str] = DEFAULT_DISPOSABLE_EMAIL_DOMAINS,
) -> str:
    """Validate email format and reject disposable domains. Returns it lowercased."""
    email = email.strip().lower()

    if not _EMAIL_PATTERN.match(email):
        raise ValidationError("Formato de email inválido")

    if email.split("@")[1] in disposable_domains:
        raise ValidationError("Email de domínio descartável não é permitido")

    return email


def validate_password(password: str, *, min_length: int = 8, field_name: str = "Senha") -> str:
    """Validate a password meets a minimum length. Returns it unchanged."""
    if len(password) < min_length or not password.strip():
        raise ValidationError(f"{field_name} deve ter no mínimo {min_length} caracteres")

    return password


def validate_coordinates(lat: float, lon: float) -> None:
    """Raise ValidationError if lat/lon fall outside [-90, 90] / [-180, 180] (or are NaN)."""
    for name, value, bound in (("lat", lat, 90.0), ("lon", lon, 180.0)):
        if not -bound <= value <= bound:
            raise ValidationError(
                f"Coordenada inválida: {name}={value} (esperado [{-bound}, {bound}])"
            )


def _cpf_check_digit(digits: str) -> int:
    weight_start = len(digits) + 1
    total = sum(int(d) * (weight_start - i) for i, d in enumerate(digits))
    remainder = total % 11
    return 0 if remainder < 2 else 11 - remainder


def validate_cpf(cpf: str) -> str:
    """Validate a Brazilian CPF (formatting allowed). Returns its 11 digits."""
    if not isinstance(cpf, str):
        raise ValidationError("CPF deve ser texto")
    digits = re.sub(r"[^0-9]", "", cpf)

    if len(digits) != 11:
        raise ValidationError("CPF deve conter 11 dígitos")

    if digits == digits[0] * 11:
        raise ValidationError("CPF inválido")

    if _cpf_check_digit(digits[:9]) != int(digits[9]):
        raise ValidationError("CPF inválido (primeiro dígito verificador)")

    if _cpf_check_digit(digits[:10]) != int(digits[10]):
        raise ValidationError("CPF inválido (segundo dígito verificador)")

    return digits
