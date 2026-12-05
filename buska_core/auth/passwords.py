"""Password hashing and new-password rules (NIST SP 800-63B).

Length bounds instead of composition rules, plus rejection of common, user-derived or breached
passwords. The password is never stripped or otherwise altered.
"""

import hashlib
import logging
import urllib.request

from werkzeug.security import check_password_hash, generate_password_hash

from buska_core.auth.settings import AuthSettings
from buska_core.exceptions import ValidationError

logger = logging.getLogger(__name__)

DEFAULT_HASH_METHOD = "scrypt"

MSG_TOO_SHORT = "A nova senha deve ter no mínimo {n} caracteres"
MSG_TOO_LONG = "A nova senha deve ter no máximo {n} caracteres"
MSG_COMMON = "Essa senha é muito comum. Escolha outra mais difícil de adivinhar"
MSG_CONTAINS_EMAIL = "A senha não pode conter o seu e-mail"
MSG_IS_NAME = "A senha não pode ser o seu nome"
MSG_BREACHED = (
    "Essa senha apareceu em vazamentos de dados na internet. "
    "Escolha outra que você não use em outros sites"
)


def hash_password(password: str, *, method: str = DEFAULT_HASH_METHOD) -> str:
    return generate_password_hash(password, method=method)


def verify_password(password_hash: str | None, password: str | None) -> bool:
    if not password_hash or not password:
        return False
    return check_password_hash(password_hash, password)


def is_password_breached(password: str, settings: AuthSettings) -> bool:
    """HIBP k-anonymity lookup: only the first 5 hex chars of the SHA-1 leave the server.

    Fails open: if the service is unreachable the password is accepted.
    """
    digest = hashlib.sha1(password.encode("utf-8"), usedforsecurity=False).hexdigest().upper()
    prefix, suffix = digest[:5], digest[5:]
    request = urllib.request.Request(
        settings.breach_check_url + prefix,
        headers={"Add-Padding": "true", "User-Agent": "buska-core"},
    )
    try:
        with urllib.request.urlopen(
            request, timeout=settings.breach_check_timeout_seconds
        ) as response:
            body = response.read().decode("utf-8")
    except Exception:
        logger.warning("Breached-password lookup unavailable; skipping it.")
        return False
    for line in body.splitlines():
        found, _, count = line.partition(":")
        if found.strip() == suffix and count.strip() not in ("", "0"):
            return True
    return False


def validate_new_password(
    password: str, *, email: str = "", name: str = "", settings: AuthSettings | None = None
) -> str:
    """Return the password unchanged if acceptable, else raise ValidationError saying why."""
    settings = settings or AuthSettings()
    if len(password) < settings.password_min_length:
        raise ValidationError(MSG_TOO_SHORT.format(n=settings.password_min_length))
    if len(password) > settings.password_max_length:
        raise ValidationError(MSG_TOO_LONG.format(n=settings.password_max_length))

    lowered = password.lower()
    if lowered in settings.common_passwords or len(set(lowered)) == 1:
        raise ValidationError(MSG_COMMON)

    email_local = email.split("@")[0].lower()
    if len(email_local) >= 4 and email_local in lowered:
        raise ValidationError(MSG_CONTAINS_EMAIL)
    first_name = name.strip().split(" ")[0].lower() if name.strip() else ""
    if len(first_name) >= 4 and lowered == first_name:
        raise ValidationError(MSG_IS_NAME)

    if settings.breach_check_enabled and is_password_breached(password, settings):
        raise ValidationError(MSG_BREACHED)
    return password
