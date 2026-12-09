"""Flask-Limiter setup and HMAC'd rate-limit keys.

Extracted from municipal-backend/app/extensions.py. Which route gets which
limit stays in each app, e.g.::

    limiter = RateLimiter()
    auth_limit = config_limit("RATELIMIT_AUTH")

    @limiter.limit(auth_limit, key_func=email_key, per_method=True)
    @limiter.limit(auth_limit, key_func=ip_key, per_method=True)  # optional extra per-IP cap
    def post(self): ...

Keys never hold a raw e-mail, token or IP (LGPD): only an HMAC of them.
"""

import hashlib
import hmac
from collections.abc import Callable, Mapping
from typing import Any

from flask import current_app, g, request
from flask_jwt_extended import get_jwt, get_jwt_header, get_jwt_identity, verify_jwt_in_request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from buska_core.error_handlers import IsRevoked

EMAIL_MAX_LENGTH = 254  # RFC 5321
TOKEN_MAX_LENGTH = 512


def hash_key(value: str) -> str:
    # HMAC, not a bare SHA-256: an e-mail's plain hash is reversible by dictionary.
    secret = current_app.config.get("RATELIMIT_KEY_SECRET") or current_app.config["JWT_SECRET_KEY"]
    return hmac.new(secret.encode(), value.encode(), hashlib.sha256).hexdigest()[:32]


def ip_key() -> str:
    """Connection IP. X-Forwarded-For counts only if the app installs ProxyFix."""
    return f"ip:{hash_key(get_remote_address())}"


def client_key(is_revoked: IsRevoked | None = None) -> str:
    """The JWT identity when there is a valid token, otherwise the IP.

    Without `is_revoked`, a revoked but well-signed token still keys by its user, so
    whoever holds a leaked token can drain that user's bucket. Pass `is_revoked` (see
    `RateLimiter`) to key revoked tokens by IP instead, at the cost of that check per request.
    """
    try:
        # Revocation is skipped by default: the route's @jwt_required still checks it, and
        # here it would add a DB query to every request.
        verify_jwt_in_request(optional=True, skip_revocation_check=True)
        identity = get_jwt_identity()
        if identity and is_revoked is not None:
            # Flask-Limiter calls key_func once per limit: run the check once per request.
            if "_client_key_revoked" not in g:
                g._client_key_revoked = is_revoked(get_jwt_header(), get_jwt())
            if g._client_key_revoked:
                identity = None
    except Exception:
        # Expired or invalid token: the route answers 401 later; here count by IP.
        identity = None
    if identity:
        return f"user:{identity}"
    return ip_key()


def _json_body() -> Mapping[str, Any]:
    # get_json(silent=True) is cached, so the view still reads the same body.
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _email() -> str | None:
    email = _json_body().get("email")
    if not isinstance(email, str):
        return None
    email = email.strip().lower()
    if "@" not in email or len(email) > EMAIL_MAX_LENGTH:
        return None
    return email


def _token() -> str | None:
    """`token` from the URL path, else from the JSON body; never from the query string."""
    token = (request.view_args or {}).get("token") or _json_body().get("token")
    if not isinstance(token, str):
        return None
    token = token.strip()
    if not token or len(token) > TOKEN_MAX_LENGTH:
        return None
    return token


def email_key() -> str:
    """Per e-mail in the JSON body, so users behind one NAT don't share a counter.
    Requests without a valid e-mail all share one bucket.
    """
    email = _email()
    return "no-email" if email is None else f"email:{hash_key(email)}"


def token_key() -> str:
    token = _token()
    return "no-token" if token is None else f"token:{hash_key(token)}"


def email_or_token_key() -> str:
    email = _email()
    return token_key() if email is None else f"email:{hash_key(email)}"


def config_limit(name: str) -> Callable[[], str]:
    """A limit read from app.config[name] on each request, not at import time."""
    return lambda: current_app.config[name]


class RateLimiter(Limiter):
    """Limiter keyed by `client_key`, with RATELIMIT_DEFAULT on every route.

    `is_revoked` (same signature as `register_jwt_handlers`'s) makes the default key
    count revoked tokens by IP; see `client_key`. Routes that pass their own
    `key_func=client_key` don't get it: use `key_func=limiter._key_func` there.

    Skips everything when app.config["RATELIMIT_ENABLED"] is false, CORS
    preflights, and the `exempt_endpoints` (health probes). Override
    `is_exempt` for other rules.
    """

    exempt_endpoints: frozenset[str] = frozenset({"health", "ready"})

    def __init__(self, *, is_revoked: IsRevoked | None = None, **kwargs: Any) -> None:
        kwargs.setdefault(
            "key_func", (lambda: client_key(is_revoked)) if is_revoked else client_key
        )
        kwargs.setdefault("default_limits", [config_limit("RATELIMIT_DEFAULT")])
        kwargs.setdefault("default_limits_per_method", True)
        super().__init__(**kwargs)
        self.request_filter(self.is_exempt)

    def is_exempt(self) -> bool:
        # Read per request: one Limiter may serve several apps in a process (tests).
        if not current_app.config.get("RATELIMIT_ENABLED", True):
            return True
        if request.method == "OPTIONS":
            return True
        return request.endpoint in self.exempt_endpoints
