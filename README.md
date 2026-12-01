# EVENT Coffee — Bale Store Bot

[![CI](https://github.com/Amirezamky9/event-coffee-bot-bale/actions/workflows/ci.yml/badge.svg)](https://github.com/Amirezamky9/event-coffee-bot-bale/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

بات فروشگاهی قهوهٔ «ایونت» روی پیام‌رسان بله: کاتالوگ، سبد خرید، پرداخت و
پنل مدیریت، با تجربهٔ کاربری فارسی.

A Persian-language store bot for the **EVENT** coffee shop on the
[Bale](https://bale.ai) messenger (Bale Bot API, Telegram-compatible):
catalog browsing, cart, multi-step checkout, payments, order tracking, and a
full admin panel — built on aiogram 3 with PostgreSQL.

## Features

**Customer**

- `/start` → paginated catalog with photo cards → product detail
  (250g / 500g / 1kg, grind, quantity) → cart with live totals
- Checkout FSM: name → last name → phone → postal code → address, each step
  validated, Persian digits accepted; review screen with edit before submit
- Two payment rails:
  - Bale native payment (provider token, sandbox flag for test wallet)
  - Manual card-to-card transfer with a one-tap copy-card button, photo
    receipt upload, and two-stage admin approval (reject requires a reason)
- Order tracking, reservation timeout with automatic cleanup, and auto-block
  after 3 rejected payments

**Admin** (`/admin`, allowlist via `BALE_ADMIN_IDS`)

- Product CRUD with inventory ledger (activate/deactivate, soft-delete)
- Customer list and search, Excel export of customers and orders
- Order list/detail and status transitions; every irreversible change is
  appended to the `order_events` audit log
- Payment approve/reject, broadcast messaging

**Operations**

- Health endpoint + probe, host watchdog, systemd timers
- Hardened backups: `pg_dump -Fc` snapshots with SHA-256 integrity check,
  structural restore validation, AES-256-CBC encryption, 14d/8w/6m retention,
  and a monthly isolated restore drill
- Docker image runs non-root (uid 10001); bot-only redeploys never touch the
  database

## Tech stack

Python 3.12 · aiogram 3.30 · SQLAlchemy 2 (async) · asyncpg ·
PostgreSQL 16 · uv · Docker

## Quick start

Prerequisites: Python 3.12+, [uv](https://docs.astral.sh/uv/), PostgreSQL 16,
and a Bale bot token from [@BotFather](https://bale.ai) on Bale.

```bash
git clone https://github.com/Amirezamky9/event-coffee-bot-bale.git
cd event-coffee-bot-bale
cp .env.example .env   # fill in BALE_BOT_TOKEN, BALE_ADMIN_IDS, DATABASE_URL, CARD_*
uv sync
uv run bale-coffee-bot
```

The bot uses long polling and creates its tables automatically on first
start.

## Configuration

All settings come from the environment (or `.env`); see
[`.env.example`](.env.example) for the template.

| Variable | Purpose |
|---|---|
| `BALE_BOT_TOKEN` | Bale Bot API token (`<digits>:<secret>`) |
| `BALE_ADMIN_IDS` | Comma/space-separated Bale user IDs allowed into `/admin` |
| `BALE_PROVIDER_TOKEN` | Bale native-payment provider token (defaults to Bale's test wallet token) |
| `BALE_PAYMENT_SANDBOX` | `true` routes native payments to the test wallet |
| `BALE_API_BASE` | Bale Bot API base URL (default `https://tapi.bale.ai`) |
| `ADMIN_CONTACT` | Support username/label shown to customers |
| `DATABASE_URL` | Async PostgreSQL URL, e.g. `postgresql+asyncpg://user:pass@host:5432/db` |
| `TEST_DATABASE_URL` | Database URL used by integration tests |
| `CARD_NUMBER` / `CARD_HOLDER` | Receiving card for the manual card-to-card rail |
| `HEALTH_HOST` / `HEALTH_PORT` / `HEALTH_PROBE_ENABLED` | Internal health server (default `127.0.0.1:8081`) |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL` |
| `BALE_ADMIN_CANDIDATE_IDS` | Legacy; never authorized — leave unset |

## Development

```bash
uv sync --frozen
uv run pytest
uv run ruff check app/ tests/
uv run ruff format --check app/ tests/
uv run mypy --strict app/
```

The test suite runs against in-memory SQLite; CI runs the same checks on
every push.

## Deployment & operations

```bash
./setup.sh                    # interactive installer: writes the runtime env
./docker-run-bale.sh up       # bot-only deploy (existing database preserved)
./docker-run-bale.sh down     # stop the bot (database kept)

./backup.sh dump              # take an atomic, validated backup now
./backup.sh list              # recent dumps and sizes
./backup.sh validate          # prove the newest dump is restorable
./backup.sh status            # newest backup manifest details
./watchdog.sh                 # host watchdog and alert state engine
./restore-drill.sh            # isolated ephemeral restore drill
./operations-status.sh        # unified monitoring & backup status
./install-operations.sh       # schedule operations via systemd timers
```

`docker-run-bale.sh` performs read-only checks of the existing project
network and database, builds the bot image, and starts only the bot; it
never creates, reconnects, or replaces the database. Runbooks live in
[`docs/operations/`](docs/operations/).

## Project layout

| Path | Purpose |
|---|---|
| `app/bot.py` | Entry point, dispatcher wiring |
| `app/handlers/` | aiogram routers: `customer.py`, `manager.py`, `errors.py` |
| `app/services/` | Domain services: cart, checkout, purchase, catalog, products, accounts, broadcast, Bale client & payment |
| `app/db/` | SQLAlchemy 2 async engine and models |
| `app/keyboards.py` | Inline keyboard builders |
| `app/texts.py` | Centralized Persian strings |
| `app/validation.py` | Persian-input validators |
| `app/config.py` | Env-driven settings (pydantic-settings) |
| `tests/` | pytest suite |
| `docs/` | Spec, payment API notes, operations runbooks |
| `ARCHITECTURE.md` | Architecture notes |

See [`ARCHITECTURE.md`](ARCHITECTURE.md) for the design overview and
[`docs/payment-api.md`](docs/payment-api.md) for the payment contract.

## Security

- `.env` is gitignored and must never be committed; bot tokens and card
  values are never logged.
- Only `BALE_ADMIN_IDS` grants admin access; candidate IDs are never
  authorized.
- The production runtime env file is kept outside the repo with `0600`
  permissions.

## License

[MIT](LICENSE) © 2026 Amirreza Mokhtari
