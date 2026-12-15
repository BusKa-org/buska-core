# buska-core

The shared core for BusKá backends. Background IP, owned by BusKá — see
`ARQUITETURA_REPOSITORIOS.md` in
[`BusKa-org/corporate-backend`](https://github.com/BusKa-org/corporate-backend/blob/main/ARQUITETURA_REPOSITORIOS.md)
for the architecture this package implements and the rule for what does and
doesn't belong here (§5).

## What's in here

| Module | Extracted from | Contains |
|---|---|---|
| `buska_core/exceptions.py` | `municipal-backend/app/core/exceptions.py` | Typed application exceptions (`NotFoundError`, `ValidationError`, `ForbiddenError`, `UnauthorizedError`, `ConflictError`, `RateLimitError`) |
| `buska_core/error_handlers.py` | `municipal-backend/app/core/error_handlers.py` | `register_error_handlers()` and `register_jwt_handlers()` — a consistent HTTP error contract for any Flask app built on this package. 5xx bodies never echo the error text; `internal_error_message`/`payload_hook` customize the output. `register_jwt_handlers(is_revoked=...)` plus `issued_before_password_change()` revoke tokens older than a password change |
| `buska_core/transaction.py` | `municipal-backend/app/core/transaction.py`, `app/utils/locks.py` | `transactional(session)` — commit/rollback context manager. Takes a `Session` explicitly instead of importing a project's global `db`, so this package doesn't need to own or assume any app's SQLAlchemy instance. `lock_rows(session, (pk_column, value), ...)` — `SELECT ... FOR NO KEY UPDATE` per row until commit; which rows to lock, and their order, stay in the apps |
| `buska_core/geo.py` | `municipal-backend/app/utils/geo_utils.py` | `haversine_distance_meters()`, `path_length_meters()` |
| `buska_core/routing.py` | `municipal-backend/app/services/routing_service.py` | `OsrmClient(settings).get_route()` — OSRM driving-route proxy returning a lat/lng polyline, distance and duration; failures mapped to `AppError` 404/502/503. Base URL, User-Agent and timeout from `Settings` (`OSRM_*`). Override `build_result()` for a different shape |
| `buska_core/validation.py` | `municipal-backend/app/utils/validators.py` | `validate_uuid()`, `validate_email()`, `validate_password()`, `validate_cpf()`, `validate_coordinates()` (the last from `routing_service`) |
| `buska_core/security.py` | `municipal-backend/app/utils/security.py` | `setup_security_headers()`, `check_production_security()` — CSP defaults to `'self'` only now; the original's CDN/map-tile allowances and `'unsafe-inline'`/`'unsafe-eval'` are opt-in params instead of unconditional. Also now actually applies `SESSION_COOKIE_SECURE`/`HTTPONLY`/`SAMESITE`, which the original declared but never set |
| `buska_core/notifications.py` | `municipal-backend/app/utils/email_sender.py`, `app/services/notificacao_service.py` | `send_email()`, `mail_configured()` — SMTP timeout (`MAIL_TIMEOUT_SECONDS`), `From` display name (`MAIL_SENDER_NAME`), explicit `Date`/`Message-ID`, generic `inline_images`; logs only subject/outcome, never recipient or credentials. `NotificationService(session, model, sender)` — inbox CRUD on a `NotificacaoMixin` model (create, paginated list with read filter, unread count, mark read, delete one/all; another user's notification is a 404) plus push; audience fan-out stays in the apps |
| `buska_core/push.py` | `municipal-backend/app/services/notificacao_service.py` | `PushSender` protocol, `FcmPushSender` (notification and data-only pushes, data TTL is a constructor arg, pass it `Settings.PUSH_DATA_TTL_SECONDS`; needs the `firebase` extra), `push_after_commit()` — pushes go out only after the session commits and are dropped on rollback (municipal pushed before commit). A push failure never raises and logs only the error type |
| `buska_core/ratelimit.py` | `municipal-backend/app/extensions.py`, `app/core/error_handlers.py` | `RateLimiter` (Flask-Limiter keyed by JWT identity or IP, `RATELIMIT_DEFAULT` on every route, skips CORS preflight, `/health`/`/ready` and `RATELIMIT_ENABLED=false`; override `is_exempt`), key functions `client_key`/`ip_key`/`email_key`/`token_key`/`email_or_token_key` (e-mail, token and IP only as an HMAC with `RATELIMIT_KEY_SECRET`), `config_limit(name)` reading a limit from `app.config` per request. Stack two `limiter.limit` decorators to cap a route per e-mail and per IP. The 429 (`RATE_LIMITED`) comes from `register_error_handlers()`, plus `register_api_error_handlers(api)` for flask-restx Resources; limits are `RATELIMIT_*` in `Settings`, applied by `configure_base()`. Which route gets which limit stays in the apps |
| `buska_core/plugins.py` | `corporate-backend/app/__init__.py`'s `_discover_plugins()` | `discover_plugins(group)` — `group` has no default; "mebuska" isn't a settled product name |
| `buska_core/auth/` | `municipal-backend/app/utils/senha_segura.py`, `app/services/login_guard.py`, `app/services/auth_service.py` | `hash_password`/`verify_password`, NIST new-password rules with HIBP lookup, per-e-mail login lockout (Postgres upsert), single-use hashed reset tokens consumed under a row lock, change-password with N-strikes lock, generic `login()` with `pre_login_checks`/`claims` hooks. Models are Protocols (`AuthUser`, `LoginAttempt`, `PasswordResetToken`); tunables in `AuthSettings` |
| `buska_core/config.py` | `app/core/config.py` (byte-for-byte identical in both backends) | `Settings` — env-driven DB/JWT/mail/CORS/Firebase config with fail-fast validation in production. Designed for subclassing: construct via `Settings.load()` (or a subclass's), not `Settings()` directly, so validation covers subclass fields too |
| `buska_core/logging.py` | `municipal-backend/app/utils/logger.py` | `setup_logging()` (JSON in prod), `setup_request_id_middleware()` (sets `g.request_id`), `AuditLogger`. Fixes the `+00:00Z` timestamp; client IP and e-mail are opt-in (`log_pii=True`) for LGPD |
| `buska_core/bootstrap.py` | `municipal-backend/app/__init__.py` helpers | `configure_base()` (shared `app.config` keys, JWT cookie mode opt-in), `init_cors()`, `register_health_routes()`, `register_openapi_routes()` |
| `buska_core/firebase.py` | `municipal-backend/app/__init__.py`'s `init_firebase()` | `init_firebase(settings)`. Needs the `firebase` extra |
| `buska_core/scheduler.py` | `municipal-backend/app/utils/scheduler_setup.py`, `app/scheduler_main.py` | `init_scheduler()` (RUN_SCHEDULER gate, shared SQLAlchemy job store, paused API workers), `with_app_context()`, `run_scheduler_forever()`. Job lists stay in the apps. Needs the `scheduler` extra |
| `buska_core/responses.py` | `municipal-backend/app/api/helpers.py` | `list_envelope()` |
| `buska_core/models.py` | `municipal-backend/app/models/*` | Plain-SQLAlchemy declarative mixins (`UserMixin`, `TenantMixin`, `OnibusMixin`, `PontoMixin`, `EnderecoMixin`, `NotificacaoMixin`, `ConviteMixin`, `PasswordResetTokenMixin`, `LoginTentativaMixin`, plus `UUIDPkMixin`/`TimestampMixin`). No `db`, tables or migrations: apps keep concrete classes, tenant FK and role/status enums. DDL matches municipal's, except the reset token is stored as a hash |
| `buska_core/schemas.py` | `municipal-backend/app/schemas/common.py`, `endereco_schema.py` | `BaseSchema` (drops unknown fields, strips strings recursively except passwords, `None` payload -> `{}`), `EnderecoInputSchema`/`EnderecoResponseSchema` with length checks from the column sizes |
| `buska_core/invites.py` | `municipal-backend/app/services/convite_service.py`, `app/models/convite.py` | Invite mechanics on `ConviteMixin`: link token + 6-digit PIN stored only as hashes (PIN as HMAC), PIN attempt counter, expiry, row-locked `accept(on_accept=...)`, and `send_pending()`, the outbox job body with send retries. E-mail text (`render`), the accept payload, tenant FK and pre-filled fields stay in the apps; tunables are `INVITE_*` in `Settings` |
| `buska_core/testing.py` | `municipal-backend/tests/conftest.py` | pytest plugin (`pytest_plugins = ["buska_core.testing"]`, needs the `testing` extra): `AuthenticatedClient`, `Actor`, `QueryCounter`, a `query_counter` fixture (the app must define a `db_engine` fixture returning its SQLAlchemy `Engine`), and `require_test_database(engine, expected_name)` to call before `create_all`/`drop_all`. App/db/tenant/user fixtures and factories stay in the apps |

Extraction sources only ever `municipal-backend`, never `corporate-backend` —
anything touched inside `corporate-backend` since its 2026-08-03 fork was
modified under the PaqTcPB-funded engagement and is presumptively Foreground
IP until confirmed otherwise (ARQUITETURA_REPOSITORIOS.md §2).

## What does NOT belong here

Nothing segment-specific. Not municipal's fixed-route scheduling, not
PaqTcPB's DRT engine. See ARQUITETURA_REPOSITORIOS.md §5 for the full rule.

## Releases

Pushing a `vX.Y.Z` tag runs `.github/workflows/release.yml`: tests, lints,
builds a wheel + sdist, and attaches them to a GitHub Release. No package
index involved — see "Using this package" below for why. Bump
`pyproject.toml`'s `version` and add an entry to
[`CHANGELOG.md`](CHANGELOG.md) in the same PR as the tag it describes.

## Using this package

Consumers install a specific released wheel directly, not from a package
index — there's no PyPI listing and no self-hosted index server to run.

`.github/actions/fetch-buska-core` in this repo is the one copy of the
"download a release wheel into `./vendor`" logic. Each consumer:

- Pins a version in a `.buska-core-version` file at its repo root (just
  the tag, e.g. `v0.1.0`) — the single source of truth for that consumer's
  buska-core version, read by both `make fetch-buska-core` (local dev,
  also a dependency of `install`/`install-dev`/`docker-build`) and CI.
- In CI, calls the shared action instead of keeping its own script,
  authenticating as a GitHub App installed on this repo (Contents:
  Read-only) rather than a personal PAT — see "Authenticating CI" below:
  ```yaml
  - name: "Fetch buska-core"
    uses: BusKa-org/buska-core/.github/actions/fetch-buska-core@main
    with:
      app-client-id: ${{ secrets.BUSKA_CORE_APP_CLIENT_ID }}
      app-private-key: ${{ secrets.BUSKA_CORE_APP_PRIVATE_KEY }}
  ```
  (the action reads `.buska-core-version` itself when `version` isn't
  given explicitly)
- Points `[tool.uv.sources]` at the downloaded wheel file for uv, and has
  its Dockerfile `pip install` it directly before `pip install -e .`.

See either backend's `Makefile`, `pyproject.toml`, and `Dockerfile` for
the exact wiring.

Bumping the version a consumer uses means updating two places there: its
`.buska-core-version` file and the wheel filename in `[tool.uv.sources]`.

### Authenticating CI

Consumer CI reads this repo's releases via a GitHub App, not a personal
fine-grained PAT — a PAT is always someone's individual credential, so
access breaks (or has to be silently re-issued under someone else's
account) if that person leaves or their account is suspended. An App is
an org-owned identity instead. One-time setup (org admin):

1. **Settings → Developer settings → GitHub Apps → New GitHub App**, under
   BusKa-org. Any name/homepage URL works; uncheck "Active" under Webhook
   (not needed). Under "Repository permissions", set **Contents:
   Read-only** — nothing else.
2. "Where can this GitHub App be installed?" → **Only on this account**.
3. Create the app, then generate a private key on its settings page
   (downloads a `.pem` file) and note the **Client ID** shown there.
4. **Install** the app (from its settings page, "Install App") onto
   BusKa-org, selecting only the `buska-core` repository.
5. In each consumer repo's **Settings → Secrets and variables →
   Actions**, add `BUSKA_CORE_APP_CLIENT_ID` (the Client ID) and
   `BUSKA_CORE_APP_PRIVATE_KEY` (the full `.pem` contents).

CI then mints a token scoped only to this repo, valid for about an hour,
on every run — nothing long-lived is stored beyond the App's own key.

```python
from flask import Flask
from flask_jwt_extended import JWTManager
from buska_core.error_handlers import register_error_handlers, register_jwt_handlers

app = Flask(__name__)
register_error_handlers(app)
jwt = JWTManager(app)
register_jwt_handlers(jwt)
```

## Development

```bash
uv sync --extra dev
uv run pytest -q
uv run ruff check buska_core tests
uv run black --check buska_core tests
uv run mypy buska_core
```

## Status

Step 2 of the migration plan in `ARQUITETURA_REPOSITORIOS.md` §6 — exceptions,
error handlers, transaction, geo, validation, security, notifications,
in-app notifications and push, plugin-discovery, OSRM routing, config, model mixins, base schemas, auth mechanics (`auth/`),
app bootstrap (logging, CORS/health/OpenAPI, Firebase, scheduler, responses),
invites, the rate limiter and the shared pytest plugin (`testing`) have landed. RBAC/authz and tenancy
(`Organizacao`) are still to come; both need real genericization work rather
than a straight copy — `authz.py` is currently coupled to municipal-backend's
`User`/`Gestor` models, and `Organizacao` is a full model with FKs throughout
the app.
