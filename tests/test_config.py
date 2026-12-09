import pytest

from buska_core.config import ConfigurationError, Settings


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in (
        "FLASK_ENV",
        "DB_USER",
        "DB_PASSWORD",
        "DB_HOST",
        "DB_PORT",
        "DB_NAME",
        "JWT_SECRET_KEY",
        "JWT_EXPIRES_HOURS",
        "MAIL_SERVER",
        "CORS_ORIGINS",
        "FIREBASE_CREDENTIALS",
    ):
        monkeypatch.delenv(key, raising=False)


def test_development_defaults_dont_raise():
    settings = Settings.load()
    assert settings.DEBUG is True
    assert settings.DB_NAME == "buska_db"
    assert settings.CORS_ORIGINS == "*"


def test_production_with_defaults_raises(monkeypatch):
    monkeypatch.setenv("FLASK_ENV", "production")
    with pytest.raises(ConfigurationError, match="JWT_SECRET_KEY"):
        Settings.load()


def test_production_with_strong_secret_and_explicit_values_is_valid(monkeypatch):
    monkeypatch.setenv("FLASK_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", "a" * 32)
    monkeypatch.setenv("DB_USER", "u")
    monkeypatch.setenv("DB_PASSWORD", "p")
    monkeypatch.setenv("DB_HOST", "h")
    monkeypatch.setenv("DB_NAME", "n")
    monkeypatch.setenv("CORS_ORIGINS", "https://example.com")

    settings = Settings.load()
    assert settings.DEBUG is False
    assert settings.JWT_SECRET_KEY == "a" * 32


def test_invalid_cors_origin_raises_in_production(monkeypatch):
    monkeypatch.setenv("FLASK_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", "a" * 32)
    monkeypatch.setenv("DB_USER", "u")
    monkeypatch.setenv("DB_PASSWORD", "p")
    monkeypatch.setenv("DB_HOST", "h")
    monkeypatch.setenv("DB_NAME", "n")
    monkeypatch.setenv("CORS_ORIGINS", "not-a-url")

    with pytest.raises(ConfigurationError, match="CORS_ORIGINS"):
        Settings.load()


def test_subclass_fields_are_covered_by_a_single_validation_pass(monkeypatch):
    monkeypatch.setenv("FLASK_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", "a" * 32)
    monkeypatch.setenv("DB_USER", "u")
    monkeypatch.setenv("DB_PASSWORD", "p")
    monkeypatch.setenv("DB_HOST", "h")
    monkeypatch.setenv("DB_NAME", "n")
    monkeypatch.setenv("CORS_ORIGINS", "https://example.com")

    class ClientSettings(Settings):
        def __init__(self):
            super().__init__()
            self.SOME_API_KEY = self._get_required("SOME_API_KEY")

    with pytest.raises(ConfigurationError, match="SOME_API_KEY"):
        ClientSettings.load()


def test_firebase_credentials_optional_and_none_by_default():
    assert Settings.load().FIREBASE_CREDENTIALS is None


def test_scheduler_and_firebase_defaults(monkeypatch):
    for key in ("RUN_SCHEDULER", "SCHEDULER_JOBSTORE_URL", "FIREBASE_CREDENTIALS_FILE"):
        monkeypatch.delenv(key, raising=False)
    settings = Settings.load()
    assert settings.RUN_SCHEDULER is False
    assert settings.SCHEDULER_JOBSTORE_URL == settings.SQLALCHEMY_DATABASE_URI
    assert settings.FIREBASE_CREDENTIALS_FILE == "firebase-credentials.json"


def test_scheduler_settings_from_env(monkeypatch):
    monkeypatch.setenv("RUN_SCHEDULER", "1")
    monkeypatch.setenv("SCHEDULER_JOBSTORE_URL", "sqlite:///jobs.sqlite")
    settings = Settings.load()
    assert settings.RUN_SCHEDULER is True
    assert settings.SCHEDULER_JOBSTORE_URL == "sqlite:///jobs.sqlite"


def test_invite_defaults_and_env(monkeypatch):
    settings = Settings.load()
    assert (settings.INVITE_TTL_DAYS, settings.INVITE_PIN_MAX_ATTEMPTS) == (7, 5)
    assert (settings.INVITE_SEND_MAX_ATTEMPTS, settings.INVITE_SEND_BATCH_SIZE) == (3, 50)
    assert settings.INVITE_LINK_PATH == "/convite/"
    assert settings.INVITE_PIN_SECRET == settings.JWT_SECRET_KEY

    monkeypatch.setenv("INVITE_TTL_DAYS", "2")
    monkeypatch.setenv("INVITE_PIN_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("INVITE_LINK_PATH", "/aceite/")
    settings = Settings.load()
    assert settings.INVITE_TTL_DAYS == 2 and settings.INVITE_PIN_MAX_ATTEMPTS == 3
    assert settings.INVITE_LINK_PATH == "/aceite/"


def test_invite_ttl_out_of_range_raises_in_production(monkeypatch):
    monkeypatch.setenv("FLASK_ENV", "production")
    monkeypatch.setenv("INVITE_TTL_DAYS", "0")
    with pytest.raises(ConfigurationError, match="INVITE_TTL_DAYS"):
        Settings.load()


def test_push_data_ttl_default_and_env(monkeypatch):
    monkeypatch.delenv("PUSH_DATA_TTL_SECONDS", raising=False)
    assert Settings.load().PUSH_DATA_TTL_SECONDS == 30
    monkeypatch.setenv("PUSH_DATA_TTL_SECONDS", "120")
    assert Settings.load().PUSH_DATA_TTL_SECONDS == 120


def test_rate_limit_defaults_and_env(monkeypatch):
    for key in ("RATELIMIT_ENABLED", "RATELIMIT_AUTH", "RATELIMIT_KEY_SECRET"):
        monkeypatch.delenv(key, raising=False)
    settings = Settings.load()
    assert settings.RATELIMIT_ENABLED is True
    assert settings.RATELIMIT_STORAGE_URI == "memory://"
    assert settings.RATELIMIT_DEFAULT == "2000 per hour"
    assert settings.RATELIMIT_AUTH == "10 per minute"
    assert settings.RATELIMIT_SENSITIVE == "5 per minute"
    assert settings.RATELIMIT_REALTIME == "120 per minute"
    assert settings.RATELIMIT_KEY_SECRET == settings.JWT_SECRET_KEY

    monkeypatch.setenv("RATELIMIT_ENABLED", "false")
    monkeypatch.setenv("RATELIMIT_AUTH", "3 per second")
    monkeypatch.setenv("RATELIMIT_KEY_SECRET", "rate-limit-secret")
    settings = Settings.load()
    assert settings.RATELIMIT_ENABLED is False
    assert settings.RATELIMIT_AUTH == "3 per second"
    assert settings.RATELIMIT_KEY_SECRET == "rate-limit-secret"
    monkeypatch.setenv("RATELIMIT_ENABLED", "1")
    assert Settings.load().RATELIMIT_ENABLED is True


@pytest.mark.parametrize("value", ["lots", "0 per minute"])
def test_invalid_rate_limit_raises_in_production(monkeypatch, value):
    monkeypatch.setenv("FLASK_ENV", "production")
    monkeypatch.setenv("RATELIMIT_AUTH", value)
    with pytest.raises(ConfigurationError, match="RATELIMIT_AUTH"):
        Settings.load()
