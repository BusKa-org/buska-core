"""Shared env-driven configuration.

Extracted from municipal-backend/app/core/config.py, which corporate-backend
had forked byte-for-byte — DB/JWT/mail/CORS settings plus the fail-fast
validation around them, with no domain concept in any of it.

Settings.__init__ deliberately doesn't validate itself — a subclass adding
fields after super().__init__() would otherwise get validated too early,
before its own fields exist. Construct via Settings.load() (inherited by
subclasses) instead of Settings() directly; it validates once everything
is set.
"""

import logging
import os
import re

from limits import parse_many

logger = logging.getLogger(__name__)


class ConfigurationError(Exception):
    """Raised when required configuration is missing or invalid."""


class Settings:
    """Env-driven configuration with fail-fast validation in production.

    In development mode, uses permissive defaults and only logs warnings.
    In production mode (ENV != "development"), missing or weak values
    raise ConfigurationError.
    """

    WEAK_SECRETS = {"change-me", "secret", "password", "123456", ""}

    def __init__(self) -> None:
        self._errors: list[str] = []

        self.ENV = os.getenv("FLASK_ENV", "development")
        self.DEBUG = self.ENV == "development"
        self.FIREBASE_CREDENTIALS: str | None = os.getenv("FIREBASE_CREDENTIALS")

        self.DB_USER = self._get_required("DB_USER", default="buska_user")
        self.DB_PASSWORD = self._get_required("DB_PASSWORD", default="buska_pass")
        self.DB_HOST = self._get_required("DB_HOST", default="localhost")
        self.DB_PORT = self._get_int("DB_PORT", default=5432, min_val=1, max_val=65535)
        self.DB_NAME = self._get_required("DB_NAME", default="buska_db")

        self.JWT_SECRET_KEY = self._get_secret("JWT_SECRET_KEY", default="change-me")
        self.JWT_EXPIRES_HOURS = self._get_int(
            "JWT_EXPIRES_HOURS", default=2, min_val=1, max_val=720
        )

        self.MAIL_SERVER = os.getenv("MAIL_SERVER", "")
        self.MAIL_PORT = self._get_int("MAIL_PORT", default=587, min_val=1, max_val=65535)
        self.MAIL_USERNAME = os.getenv("MAIL_USERNAME", "")
        self.MAIL_SENDER_NAME = os.getenv("MAIL_SENDER_NAME", "")
        self.MAIL_PASSWORD = os.getenv("MAIL_PASSWORD", "")
        self.MAIL_USE_TLS = os.getenv("MAIL_USE_TLS", "true").lower() == "true"
        self.MAIL_TIMEOUT_SECONDS = self._get_int(
            "MAIL_TIMEOUT_SECONDS", default=10, min_val=1, max_val=300
        )

        self.FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:8081")

        self.CORS_ORIGINS = self._parse_cors_origins()

        self.SQLALCHEMY_DATABASE_URI = (
            f"postgresql+psycopg2://{self.DB_USER}:{self.DB_PASSWORD}@"
            f"{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
        )

        self.INVITE_TTL_DAYS = self._get_int("INVITE_TTL_DAYS", default=7, min_val=1, max_val=90)
        self.INVITE_PIN_MAX_ATTEMPTS = self._get_int(
            "INVITE_PIN_MAX_ATTEMPTS", default=5, min_val=1, max_val=20
        )
        self.INVITE_SEND_MAX_ATTEMPTS = self._get_int(
            "INVITE_SEND_MAX_ATTEMPTS", default=3, min_val=1, max_val=20
        )
        self.INVITE_SEND_BATCH_SIZE = self._get_int(
            "INVITE_SEND_BATCH_SIZE", default=50, min_val=1, max_val=1000
        )
        self.INVITE_LINK_PATH = os.getenv("INVITE_LINK_PATH", "/convite/")
        # Own key so rotating the JWT secret doesn't break PINs already sent.
        self.INVITE_PIN_SECRET = os.getenv("INVITE_PIN_SECRET") or self.JWT_SECRET_KEY

        self.RATELIMIT_ENABLED = os.getenv("RATELIMIT_ENABLED", "true").lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        # shortcut: memory:// counts per gunicorn worker (N workers = up to Nx the limit),
        # point it at a redis:// (install flask-limiter[redis]) to share one counter.
        self.RATELIMIT_STORAGE_URI = os.getenv("RATELIMIT_STORAGE_URI", "memory://")
        self.RATELIMIT_DEFAULT = self._get_rate_limit("RATELIMIT_DEFAULT", "2000 per hour")
        self.RATELIMIT_AUTH = self._get_rate_limit("RATELIMIT_AUTH", "10 per minute")
        self.RATELIMIT_SENSITIVE = self._get_rate_limit("RATELIMIT_SENSITIVE", "5 per minute")
        # Live GPS sends many requests in a row from the same user.
        self.RATELIMIT_REALTIME = self._get_rate_limit("RATELIMIT_REALTIME", "120 per minute")
        # Rotating it only resets the counters, so falling back to the JWT secret is harmless.
        self.RATELIMIT_KEY_SECRET = os.getenv("RATELIMIT_KEY_SECRET") or self.JWT_SECRET_KEY

        self.FIREBASE_CREDENTIALS_FILE = os.getenv(
            "FIREBASE_CREDENTIALS_FILE", "firebase-credentials.json"
        )
        # FCM drops a data-only push not delivered within this window (its max is 28 days).
        self.PUSH_DATA_TTL_SECONDS = self._get_int(
            "PUSH_DATA_TTL_SECONDS", default=30, min_val=0, max_val=2_419_200
        )
        self.RUN_SCHEDULER = os.getenv("RUN_SCHEDULER", "").lower() in ("1", "true", "yes", "on")
        self.SCHEDULER_JOBSTORE_URL = (
            os.getenv("SCHEDULER_JOBSTORE_URL") or self.SQLALCHEMY_DATABASE_URI
        )

        # The public demo server is rate-limited: point this at a self-hosted/stub OSRM for load tests.
        self.OSRM_BASE_URL = os.getenv(
            "OSRM_BASE_URL", "https://router.project-osrm.org/route/v1/driving"
        ).rstrip("/")
        if not re.match(r"^https?://", self.OSRM_BASE_URL):
            self._errors.append("OSRM_BASE_URL must start with http:// or https://")
        # OSM's usage policy requires an identifying User-Agent.
        self.OSRM_USER_AGENT = os.getenv(
            "OSRM_USER_AGENT", "BusKa/1.0 (+https://github.com/BusKa-org)"
        )
        self.OSRM_TIMEOUT_SECONDS = self._get_int(
            "OSRM_TIMEOUT_SECONDS", default=10, min_val=1, max_val=120
        )

    def _get_required(self, key: str, default: str | None = None) -> str:
        """Get a required string value."""
        value = os.getenv(key, default if self.DEBUG else None)
        if not value:
            self._errors.append(f"{key} is required")
            return ""
        return value

    def _get_int(
        self, key: str, default: int, min_val: int | None = None, max_val: int | None = None
    ) -> int:
        """Get an integer value with optional range validation."""
        raw = os.getenv(key, str(default))
        try:
            value = int(raw)
        except ValueError:
            self._errors.append(f"{key} must be an integer, got '{raw}'")
            return default

        if min_val is not None and value < min_val:
            self._errors.append(f"{key} must be >= {min_val}, got {value}")
            return default
        if max_val is not None and value > max_val:
            self._errors.append(f"{key} must be <= {max_val}, got {value}")
            return default

        return value

    def _get_rate_limit(self, key: str, default: str) -> str:
        """Get a Flask-Limiter limit string such as "10 per minute"."""
        value = os.getenv(key, default)
        try:
            # "0 per minute" parses but would answer 429 to every request.
            valid = all(item.amount >= 1 for item in parse_many(value))
        except ValueError:
            valid = False
        if not valid:
            self._errors.append(f"{key} is not a valid rate limit, got '{value}'")
            return default
        return value

    def _get_secret(self, key: str, default: str, min_length: int = 16) -> str:
        """Get a secret value, warning on weak values in dev and rejecting them in production."""
        value = os.getenv(key, default if self.DEBUG else None)

        if not value:
            self._errors.append(f"{key} is required in production")
            return ""

        if self.DEBUG:
            if value in self.WEAK_SECRETS or len(value) < min_length:
                logger.warning(f"{key} is weak. Use a secure random string in production!")
            return value

        if value in self.WEAK_SECRETS:
            self._errors.append(f"{key} cannot be a weak/default value in production")
        elif len(value) < min_length:
            self._errors.append(f"{key} must be at least {min_length} characters in production")

        return value

    def _parse_cors_origins(self) -> list[str] | str:
        """Parse CORS_ORIGINS from a comma-separated string."""
        raw = os.getenv("CORS_ORIGINS", "")

        if raw:
            origins = [o.strip() for o in raw.split(",") if o.strip()]
            for origin in origins:
                if not re.match(r"^https?://", origin):
                    self._errors.append(
                        f"CORS_ORIGINS contains invalid URL: '{origin}' (must start with http:// or https://)"
                    )
            return origins

        if self.DEBUG:
            return "*"

        logger.warning("CORS_ORIGINS not set in production. No cross-origin requests allowed.")
        return []

    def _validate(self) -> None:
        """Log accumulated errors in dev, or raise ConfigurationError in production."""
        if not self._errors:
            return

        error_msg = "Configuration errors:\n" + "\n".join(f"  - {e}" for e in self._errors)

        if self.DEBUG:
            logger.error(error_msg)
        else:
            raise ConfigurationError(error_msg)

    @classmethod
    def load(cls) -> "Settings":
        """Build and validate settings. Use this instead of calling cls() directly."""
        settings = cls()
        settings._validate()
        return settings
