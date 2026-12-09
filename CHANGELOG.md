# Changelog

All notable changes to this project will be documented in this file.

## [Unreleased]

### Added
- `invites.py`: invite token + PIN (hash-only, PIN as HMAC), PIN attempt counter, expiry,
  `accept()` with an `on_accept` callback, and `send_pending()` outbox job with send retries;
  `ConviteMixin` and status constants in `models.py`
- `Settings`: `INVITE_TTL_DAYS`, `INVITE_PIN_MAX_ATTEMPTS`, `INVITE_SEND_MAX_ATTEMPTS`,
  `INVITE_SEND_BATCH_SIZE`, `INVITE_LINK_PATH`, `INVITE_PIN_SECRET` (all with defaults;
  the PIN secret falls back to `JWT_SECRET_KEY`)
- `notifications.py`: `NotificationService`, in-app notification CRUD on a
  `NotificacaoMixin` model with optional push
- `push.py`: pluggable `PushSender`, `FcmPushSender` (notification and data-only),
  and `push_after_commit()` so pushes go out only after the DB commit
- `Settings.PUSH_DATA_TTL_SECONDS` (default 30)
- `routing.py`: `OsrmClient` OSRM driving-route proxy (polyline, distance, duration; errors
  mapped to 404/502/503); OSRM `NoRoute`/`NoSegment` answers map to 404
- `Settings`: `OSRM_BASE_URL`, `OSRM_USER_AGENT`, `OSRM_TIMEOUT_SECONDS` (all with defaults)
- `ratelimit.py`: `RateLimiter` (Flask-Limiter), HMAC'd key functions (`client_key`, `ip_key`,
  `email_key`, `token_key`, `email_or_token_key`), `config_limit()`
- `error_handlers.py`: 429 `RATE_LIMITED` handler in `register_error_handlers()`, and
  `register_api_error_handlers(api)` for flask-restx
- `Settings`: `RATELIMIT_ENABLED`, `RATELIMIT_STORAGE_URI`, `RATELIMIT_DEFAULT`, `RATELIMIT_AUTH`,
  `RATELIMIT_SENSITIVE`, `RATELIMIT_REALTIME`, `RATELIMIT_KEY_SECRET` (all with defaults; the key
  secret falls back to `JWT_SECRET_KEY`), copied into `app.config` by `configure_base()`
- Dependency: `flask-limiter`

## [0.3.0] - 2026-12-05

### Added
- `models.py`: SQLAlchemy declarative mixins for user, tenant, bus, stop, address,
  notification, password-reset token and login-attempt models (DDL matches
  municipal-backend, except reset tokens are stored as a SHA-256 hash)
- `schemas.py`: `BaseSchema` (drops unknown fields, strips strings but never
  passwords), `EnderecoInputSchema`, `EnderecoResponseSchema`
- `auth/`: password hashing, NIST new-password rules with HIBP lookup, per-e-mail
  login lockout (PostgreSQL), single-use hashed reset tokens, change password,
  generic `login()`; tunables in `AuthSettings`
- App bootstrap: `logging.py` (JSON logs, request IDs, `AuditLogger`; PII only with
  `log_pii=True`), `bootstrap.py` (`configure_base()`, `init_cors()` — no
  credentials with a `*` origin — health and OpenAPI routes), `firebase.py` (`firebase` extra), `scheduler.py` (`scheduler`
  extra), `responses.py` (`list_envelope()`)
- `testing.py`: pytest plugin (`AuthenticatedClient`, `Actor`, `QueryCounter`,
  `require_test_database()`), `testing` extra
- `exceptions.py`: `RateLimitError` (429)
- `error_handlers.py`: `internal_error_message=`/`payload_hook=`;
  `register_jwt_handlers(is_revoked=)` and `issued_before_password_change()`
- `notifications.py`: `mail_configured()`; `send_email()` takes `inline_images`
- `validation.py`: `validate_cpf()`, `validate_coordinates()`; `geo.py`:
  `path_length_meters()`
- `Settings`: `MAIL_TIMEOUT_SECONDS`, `RUN_SCHEDULER`, `SCHEDULER_JOBSTORE_URL`,
  `FIREBASE_CREDENTIALS_FILE` (all with defaults)
- Dependencies: `flask-cors`, `python-json-logger`

### Changed
- `send_email()` returns `bool` instead of `None`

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
