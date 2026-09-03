# EVENT Coffee Bale Store (v2)

A production-grade Persian Bale store for the **EVENT** coffee shop:
catalog browsing, cart, multi-step checkout, and manual card-to-card payment
with admin approval.

- **Stack:** Python 3.12 · aiogram 3.30 · SQLAlchemy 2 async · asyncpg ·
  PostgreSQL 16 (Docker) · uv
- **Tests:** pytest (SQLite in-memory) · ruff · mypy --strict
- **Language:** Persian (fa) customer experience

## Quick start

```bash
cp .env.example .env        # fill in BALE_BOT_TOKEN, BALE_ADMIN_IDS, CARD_*
uv sync                     # install deps
uv run pytest tests/        # 445 tests
uv run ruff check app/ tests/
uv run mypy app/
DOCKER=/tmp/dockerex/docker ./docker-run-bale.sh up   # bot only; existing database preserved
DOCKER=/tmp/dockerex/docker ./docker-run-bale.sh down # stop bot (database kept)
```

`docker-run-bale.sh` performs read-only checks of the existing project network
and database, builds the bot image (non-root runtime), and starts only the bot
with long polling; it never creates, reconnects, or replaces the database.

## Database volume compatibility

The existing `evcoffee-bale-db` may use an anonymous database volume. Automatic
anonymous-to-named migration is refused to preserve data. Before any database replacement, an operator must take a verified backup and
follow the recovery procedure; bot-only redeploy is safe.

## Operations, Monitoring & Backups

`./backup.sh` takes a hardened custom-format (`pg_dump -Fc`) snapshot of the live
Postgres into `backups/`, with SHA-256 integrity check, structural `pg_restore --list`
validation, AES-256-CBC encryption, atomic rename, and 14d/8w/6m retention policy:

```bash
./backup.sh dump       # take an atomic validated backup now
./backup.sh list       # show recent dumps and sizes
./backup.sh validate   # prove newest dump is restorable
./backup.sh status     # show newest manifest details
./watchdog.sh          # run 9-point host watchdog and alert state engine
./restore-drill.sh     # run monthly isolated ephemeral restore drill
./operations-status.sh # unified status of all monitoring & backup subsystems
```

Automated operations can be scheduled via `./install-operations.sh`.
See `docs/operations/` for complete runbooks, ADR evidence, and recovery procedures.

## Customer flow

`/start` → catalog (paginated, photo cards) → product detail (250g/500g/1kg,
grind, qty) → cart (inc/dec/remove, live totals) → checkout FSM
(name → last name → phone → postal → address, each validated, Persian digits
accepted) → review with «تأیید و ثبت سفارش» / «ویرایش» → card-to-card payment
instructions (with a one-tap copy-card button) → send photo receipt → admin
approves/rejects (two-stage, reason for reject) → customer notified.

## Admin flow

The Bale admin allowlist (`BALE_ADMIN_IDS`) reaches the panel via `/admin`.
Products CRUD (add, edit fields, activate/deactivate, soft-delete), customers
list with order counts, order list/detail, order status transitions, and
payment approve/reject. Every irreversible change appends to `order_events`.

## Layout

| Path | Purpose |
|---|---|
| `app/bot.py` | Entry point, dispatcher wiring |
| `app/handlers/` | aiogram routers: `customer.py`, `manager.py`, `errors.py` |
| `app/services/` | Domain + repositories (cart, checkout, purchase, products, catalog, accounts) |
| `app/keyboards.py` | Inline keyboard builders |
| `app/validation.py` | Pure Persian-input validators |
| `app/texts.py` | Centralized Persian strings |
| `app/db/` | SQLAlchemy 2 async engine + models |
| `tests/` | pytest suite (445 tests) |
| `ARCHITECTURE.md` | Architecture notes |
| `DECISIONS.md` | Engineering decisions |
| `TEST_REPORT.md` | Test coverage report |
| `E2E_REPORT.md` | Live E2E checklist (placeholder) |

## Deploy contract

- Docker image runs **non-root** (`useradd` uid 10001).
- `docker-run-bale.sh` uses `docker run` + a project network — no compose
  plugin, no `--privileged`, no host-network, no docker-socket mount.
- `.env` is gitignored and never committed; token/card values are never logged.