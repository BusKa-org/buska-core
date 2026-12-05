# Changelog

All notable changes to this project will be documented in this file.

## [Unreleased]

### Added
- `exceptions.py`: `RateLimitError` (429)
- `error_handlers.py`: `register_error_handlers(internal_error_message=, payload_hook=)`;
  `register_jwt_handlers(is_revoked=)` and `issued_before_password_change()`
- `notifications.py`: `mail_configured()`; `send_email()` returns bool, takes
  `inline_images`, uses `MAIL_TIMEOUT_SECONDS` (new `Settings` field, default 10)
- `validation.py`: `validate_cpf()`, `validate_coordinates()`
- `geo.py`: `path_length_meters()`
- `models.py`: SQLAlchemy declarative mixins for user, tenant, bus, stop,
  address, notification, password-reset token and login-attempt models
  (DDL matches municipal-backend; reset tokens are stored as a SHA-256 hash)
- `schemas.py`: `BaseSchema`, `EnderecoInputSchema`, `EnderecoResponseSchema`
- `auth/`: password hashing, NIST new-password rules (HIBP k-anonymity), per-e-mail
  login lockout with exponential backoff (PostgreSQL), password reset tokens (SHA-256 hash
  stored, TTL, single use under `SELECT ... FOR UPDATE`), change password, generic `login()`;
  all tunables in `AuthSettings`
- `logging.py`: `setup_logging()`, `setup_request_id_middleware()`, `JsonFormatter`,
  `AuditLogger` — client IP and e-mail are only logged with `log_pii=True`
- `bootstrap.py`: `configure_base()`, `init_cors()`, `register_health_routes()`,
  `register_openapi_routes()`
- `firebase.py`: `init_firebase()` (`firebase` extra)
- `scheduler.py`: `init_scheduler()`, `with_app_context()`, `run_scheduler_forever()`
  (`scheduler` extra)
- `responses.py`: `list_envelope()`
- `config.py`: `RUN_SCHEDULER`, `SCHEDULER_JOBSTORE_URL`, `FIREBASE_CREDENTIALS_FILE`
- Dependencies: `flask-cors`, `python-json-logger`
- `testing.py`: pytest plugin with `AuthenticatedClient`, `Actor`, `QueryCounter`,
  a `query_counter` fixture (needs an app-defined `db_engine` fixture) and
  `require_test_database()`; `testing` extra pulls in pytest

### Fixed
- Errors with status >= 500 return a generic message instead of their own text
- `send_email()` no longer logs the recipient address
- `validate_uuid()` no longer rewrites bits of non-v4 UUIDs
- `validate_password()` no longer strips the password
- `__version__` is read from package metadata (was stuck at 0.1.0)

## [0.2.0] - 2026-10-07

### Added
- `geo.py`: `haversine_distance_meters()`
- `validation.py`: `validate_uuid()`, `validate_email()`, `validate_password()`
- `security.py`: `setup_security_headers()`, `check_production_security()`
- `notifications.py`: `send_email()`
- `plugins.py`: `discover_plugins(group)`
- `config.py`: `Settings` base class — construct via `Settings.load()`, not
  `Settings()` directly, so subclass-added fields get validated too

### Changed
- `fetch-buska-core` composite action now authenticates as a GitHub App
  (`app-client-id`/`app-private-key`) instead of a personal PAT (`token`) —
  consumers need to update their CI step and secrets accordingly

## [0.1.0] - 2026-09-04

### Added
- Initial package: typed exceptions (`exceptions.py`) and Flask error
  handlers (`error_handlers.py`)
- `transaction.py`: `transactional(session)` context manager
- Release workflow — pushing a `vX.Y.Z` tag builds a wheel/sdist and
  publishes it to a GitHub Release
- `fetch-buska-core` composite action for consumers to download the
  released wheel
