# EVENT Coffee Bale Store (Bale Bot Sibling)

A production-grade Persian Bale store for the **EVENT** coffee shop:
catalog browsing, cart, multi-step checkout, manual card-to-card payment, and native Bale Pay readiness with admin approval.

- **Stack:** Python 3.12 · aiogram 3.30+ (via `TelegramAPIServer.from_base("https://tapi.bale.ai")`) · SQLAlchemy 2 async · asyncpg · PostgreSQL 16 (Docker) · uv
- **Tests:** pytest (SQLite in-memory) · ruff · mypy --strict
- **Language:** Persian (fa) customer experience

## Quick start

```bash
cp .env.example .env        # fill in BALE_BOT_TOKEN, BALE_ADMIN_IDS, CARD_*
uv sync                     # install deps
uv run pytest tests/        # unit & integration tests
uv run ruff check .
uv run ruff format --check .
uv run mypy --strict app/
./docker-run.sh up          # postgres (port 15440) + bot stack (port 8081)
./docker-run.sh down        # stop (data volume kept)
```

`docker-run.sh` creates a project network `bale-coffee-net`, a Postgres 16 container on `localhost:15440` (non-root user `bale_coffee`), waits for `pg_isready`, builds the bot image (non-root runtime `appuser:10001`), and starts the bot with long polling and health probe on port 8081.

## Operations, Monitoring & Backups

`./backup.sh` takes a hardened custom-format (`pg_dump -Fc`) snapshot of the live Postgres into `backups/`, with SHA-256 integrity check, structural `pg_restore --list` validation, AES-256-CBC encryption, atomic rename, and 14d/8w/6m retention policy:

```bash
./backup.sh dump       # take an atomic validated backup now
./backup.sh list       # show recent dumps and sizes
./backup.sh validate   # prove newest dump is restorable
./backup.sh status     # show newest manifest details
./backup.sh prune      # run retention policy pruning
```

## Architectural Highlights

- **Bale Bot API Adapter:** Uses aiogram 3 with `TelegramAPIServer.from_base("https://tapi.bale.ai")` and `AiohttpSession`.
- **Platform Identity Isolation:** `User.platform_user_id` as BigInteger primary key decoupled from Telegram numeric spaces.
- **4-Column Physical Inventory Ledger:** Schema check constraints enforcing `stock_grams = admin_held_grams + sold_grams + order_reserved_grams + available_grams`.
- **Dual-Mode Payment Readiness:** Schema support for `BalePaymentTransaction` with `UNIQUE(transaction_id)` constraint, plus `payment_method` (`c2c` / `bale_pay`) and `bale_transaction_id` on `Order`.
- **PII-Free Health Watchdog:** Async stdlib HTTP `HealthServer` on port `8081` with `/health` and `/heartbeat` endpoints, `HeartbeatCollector`, and CLI `health_probe.py`.
- **Idempotent Database Migrations:** `SessionManager.initdb()` supporting SQLite PRAGMA table inspection and PostgreSQL `ALTER TABLE ADD COLUMN IF NOT EXISTS` with `NOT VALID` check constraints.
- **Isolated Operations:** Docker bridge `bale-coffee-net`, postgres on host port `15440`, and non-root `appuser:10001`.

## Layout

| Path | Purpose |
|---|---|
| `app/bot.py` | Entry point, bot/dispatcher factory wiring |
| `app/config.py` | Pydantic Settings for Bale bot configuration |
| `app/logging_setup.py` | Formatted logging without credential exposure |
| `app/health.py` | Async HTTP health server & heartbeat collection |
| `app/health_probe.py` | Docker container healthcheck probe CLI |
| `app/handlers/` | aiogram router definitions: `customer.py`, `manager.py`, `errors.py` |
| `app/db/` | SQLAlchemy 2 async engine, migrations, and declarative models |
| `tests/` | Unit and integration test suite |
| `ARCHITECTURE.md` | Complete architectural documentation |
| `Dockerfile` | Multi-stage non-root container definition |
| `docker-run.sh` | Idempotent container lifecycle script |
| `backup.sh` | AES-256-CBC backup and GFS retention management |

## Deploy Contract

- Docker image runs **non-root** (`useradd` uid 10001).
- `docker-run.sh` uses `docker run` + a dedicated project network `bale-coffee-net` — no compose plugin, no `--privileged`, no host-network, no docker-socket mount.
- `.env` is gitignored and never committed; token/card values are never logged.
