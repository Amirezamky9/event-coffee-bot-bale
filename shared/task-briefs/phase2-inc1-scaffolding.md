# Bale Coffee Bot — Phase 2, Increment 1: Project Scaffolding & Core Infrastructure

## Objective

Set up the Bale coffee bot project repository with full scaffolding, core infrastructure, and CI pipeline. This is the foundation increment — all subsequent increments depend on it.

## Inputs (read these FIRST)

### Design documents (Phase 1 output)
- `/opt/data/projects/event-coffee-bot-bale/docs/discovery.md` — Platform compatibility
- `/opt/data/projects/event-coffee-bot-bale/docs/architecture.md` — Architecture design
- `/opt/data/projects/event-coffee-bot-bale/docs/spec.md` — Executable specification
- `/opt/data/projects/event-coffee-bot-bale/docs/payment-api.md` — Payment API design

### Telegram reference source
- `/opt/data/projects/event-coffee-bot-v2/` — Accepted Telegram bot (SHA `b6159d2d9216d821c0cfd2c34ae5b469ca99607d`)
- Key files to reference:
  - `app/config.py` — Settings model pattern
  - `app/db/engine.py` — SQLAlchemy engine + SessionManager pattern
  - `app/db/models.py` — Data model (reuse structure, adapt for Bale)
  - `app/bot.py` — Bot entry point pattern
  - `app/logging_setup.py` — Logging pattern
  - `app/health.py` / `app/health_probe.py` — Health monitoring pattern
  - `Dockerfile` — Container build pattern
  - `docker-run.sh` — Docker orchestration pattern
  - `.github/workflows/ci.yml` — CI pipeline pattern
  - `pyproject.toml` — Project config pattern
  - `backup.sh` — Backup script pattern

### Bale runtime config
- Token location: `/opt/data/coding/secure/bale-coffee/runtime.env`
- Format: `BALE_BOT_TOKEN=1275588422:***`
- **NEVER expose the token in logs, commits, or output**

## Scope — What to build

### 1. Git repository initialization
- `git init` in `/opt/data/projects/event-coffee-bot-bale/`
- `.gitignore` (Python, Docker, env, secrets)
- Initial commit with scaffolding

### 2. Project configuration
- `pyproject.toml` with dependencies:
  - `aiogram>=3.30` (with custom Bale API server support)
  - `sqlalchemy[asyncio]>=2.0`
  - `asyncpg` (PostgreSQL driver)
  - `aiosqlite` (test driver)
  - `pydantic-settings>=2.0`
  - `aiohttp` (for Bale payment inquiry client)
  - `ruff`, `mypy`, `pytest`, `pytest-asyncio` (dev deps)
- `.python-version` (3.12)
- `uv.lock` (generated)

### 3. Application scaffolding
- `app/__init__.py`
- `app/config.py` — Settings model with:
  - `bale_bot_token` (from `BALE_BOT_TOKEN` env)
  - `bale_admin_ids` (from `BALE_ADMIN_IDS` env)
  - `bale_admin_candidate_ids` (for bootstrap verification)
  - `database_url`, `test_database_url`
  - `card_number`, `card_holder`
  - `health_host`, `health_port`, `health_probe_enabled`
  - `log_level`
  - Custom validator for Bale token format
- `app/logging_setup.py` — Structured logging, no secret leakage

### 4. Database layer
- `app/db/__init__.py`
- `app/db/engine.py` — SQLAlchemy 2 async engine factory + SessionManager
  - PostgreSQL for production (asyncpg)
  - SQLite for tests (aiosqlite)
  - Idempotent DDL migrations (same pattern as Telegram)
- `app/db/models.py` — Data models:
  - `User` — bale_id PK, username, display_name, phone, postal_code, address
  - `Product` — id, name, description, price (int IRR), weight_variants (JSON), grind_option, image_url, active, sort_order
  - `CartItem` — (user_id, product_id, weight, grind) unique → qty
  - `Order` — id, user_id, status, total, payment_method (c2c/bale_pay), bale_transaction_id
  - `OrderItem` — snapshot (product_id, name, price, weight, grind, qty)
  - `OrderEvent` — audit (order_id, event, note, created_at)
  - `PaymentReceipt` — order_id, file_id, unique_id, submitted_at
  - `AdminReceiptDelivery` — order_id, admin_id, delivered_at
  - `AdminAuditEvent` — admin_id, action, details, created_at
  - `BalePaymentTransaction` — order_id, transaction_id (UNIQUE), status, amount, currency, inquiry_status, inquiry_checked_at

### 5. Bot entry point
- `app/bot.py` — Main entry:
  - Build `Bot` with `AiohttpSession(api=TelegramAPIServer.from_base("https://tapi.bale.ai"))`
  - Build `Dispatcher` with `MemoryStorage`
  - Wire routers (placeholder for customer/admin)
  - Health server startup
  - Long-polling startup

### 6. Health monitoring
- `app/health.py` — Async HTTP health server
- `app/health_probe.py` — CLI probe

### 7. Docker
- `Dockerfile` — Multi-stage, non-root `appuser`
- `docker-run.sh` — Idempotent: create DB, wait pg_isready, start bot
- `.dockerignore`

### 8. CI pipeline
- `.github/workflows/ci.yml` — GitHub Actions:
  - `ruff check` + `ruff format --check`
  - `mypy --strict`
  - `pytest` with SQLite in-memory

### 9. Backup infrastructure
- `backup.sh` — pg_dump -Fc, AES-256-CBC encryption, 14d/8w/6m rotation

### 10. Documentation
- `README.md` — Project overview, setup, deployment
- `ARCHITECTURE.md` — Architecture overview (reference design docs)
- `.env.example` — Template with all config keys (no real values)

## Acceptance Criteria

1. `uv sync` succeeds without errors
2. `ruff check .` passes clean
3. `mypy --strict app/` passes clean
4. `pytest` passes (at least config/engine tests)
5. `docker build .` succeeds
6. Health server starts and responds to `/health`
7. Bot initializes with Bale API server URL (don't actually connect — no live token in CI)
8. All models have proper indexes and constraints
9. `bale_transaction_id` has UNIQUE constraint on `BalePaymentTransaction`
10. No secrets in any committed file

## Forbidden Scope

- **NO handler implementation** (customer.py, manager.py, errors.py) — next increment
- **NO service layer implementation** (cart, catalog, checkout, purchase, accounts, products) — next increment
- **NO keyboard builders** — next increment
- **NO text constants** — next increment
- **NO FSM states** — next increment
- **NO payment logic** — dedicated payment increment
- **NO live Bale API connection** — scaffolding only

## Evidence Paths

- `/opt/data/projects/event-coffee-bot-bale/shared/evidence/inc1-*.log` — Command logs
- `/opt/data/projects/event-coffee-bot-bale/shared/evidence/inc1-exitcode` — Exit codes
- `/opt/data/projects/event-coffee-bot-bale/shared/evidence/inc1-test-results.txt` — pytest output
- `/opt/data/projects/event-coffee-bot-bale/shared/evidence/inc1-lint.txt` — ruff output
- `/opt/data/projects/event-coffee-bot-bale/shared/evidence/inc1-mypy.txt` — mypy output

## TDD Approach

For each module:
1. Write test first (RED)
2. Implement minimum to pass (GREEN)
3. Refactor (REFACTOR)

Start with:
1. `tests/test_config.py` — Settings validation
2. `tests/test_engine.py` — DB engine + SessionManager
3. `tests/test_models.py` — Model creation + constraints
