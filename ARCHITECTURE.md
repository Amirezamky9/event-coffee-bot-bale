# EVENT Coffee Bale Store — Architecture & Infrastructure

A production-grade Bale messenger coffee store for the **EVENT** coffee shop (Increment 1 Scaffolding & Core Infrastructure). Single Python process long-polling aiogram 3.30+ adapted to Bale API, PostgreSQL 16, SQLAlchemy 2 async.

## High-level Shape

```
Bale API (tapi.bale.ai) ──getUpdates──► aiogram Dispatcher ──► Routers (customer / manager / errors)
                                              │
                                              ▼
                                     FSM & Middlewares (BaleCallMiddleware, UpdateHeartbeatMiddleware)
                                              │
                                              ▼
                                     Services & Health Watchdog (HeartbeatCollector, HealthServer on 8081)
                                              │
                                              ▼
                                     Repositories (SQLAlchemy async) ──► PostgreSQL (port 15440)
```

Layering rule: **handlers never touch SQL directly**. They interact through domain service functions that manage all business logic and transactions. In Increment 1, core data models, database migration engines, configuration, health monitoring, and factory wiring are fully established and covered by TDD.

## Modules (`app/`)

| Module | Responsibility |
|---|---|
| `config.py` | Pydantic Settings from `.env` (Bale token validator, admin IDs parser, card settings, DB URLs, health port 8081). Never logs secrets. |
| `logging_setup.py` | Formatted logging setup without secret leakage. |
| `health.py` | Stdlib async HTTP server (`/health`, `/heartbeat`), `HeartbeatCollector`, and aiogram middlewares (`BaleCallMiddleware`, `UpdateHeartbeatMiddleware`). |
| `health_probe.py` | Dedicated CLI probe used by Docker HEALTHCHECK to verify bot responsiveness on port 8081. |
| `bot.py` | `build_bot(token)` configured for `https://tapi.bale.ai` and `build_dispatcher(db, heartbeat_collector)`. |
| `db/engine.py` | SQLAlchemy 2 async engine factory with connection pooling and idempotent `SessionManager.initdb()` schema migrator. |
| `db/models.py` | Declarative SQLAlchemy models with platform identity isolation, 4-column physical inventory ledger, and Bale Pay payment readiness. |
| `handlers/` | aiogram router definitions: `customer.py`, `manager.py`, `errors.py`. |

## Database Schema & Invariants

### 1. Platform Identity Isolation
- `User.platform_user_id` (BigInteger PK): Decouples Bale numeric user identifiers from Telegram ID spaces.
- Optional user profile fields: `username`, `display_name`, `phone`, `postal_code`, `address`.

### 2. 4-Column Physical Inventory Ledger
PostgreSQL and SQLite check constraints on `products`:
$$\text{stock\_grams} = \text{admin\_held\_grams} + \text{sold\_grams} + \text{order\_reserved\_grams} + \text{available\_grams}$$
All ledger columns (`stock_grams`, `admin_held_grams`, `sold_grams`, `order_reserved_grams`, `available_grams`, `package_grams`) are constrained $\ge 0$.

### 3. Dual-Mode Payment Readiness
- `Order` supports both `payment_method` (`c2c` or `bale_pay`) and `bale_transaction_id`.
- `BalePaymentTransaction` table stores native Bale Pay transactions with unique `transaction_id`, tracking amount, currency (IRR), status, and inquiry timestamps.
- `PaymentReceipt`, `AdminReceiptDelivery`, and `AdminAuditEvent` provide an immutable audit trail.

## Health Watchdog & Monitoring

- **Port:** 8081 (`HEALTH_PORT`).
- **Endpoints:**
  - `GET /health` -> HTTP 200 `OK` when healthy, HTTP 503 when unhealthy or DB down.
  - `GET /heartbeat` -> HTTP 200 JSON payload containing UTC timestamp, uptime, total updates, error count, and last DB ping latency (PII-free).
- **CLI Probe:** `python -m app.health_probe --port=8081` evaluates the `/health` endpoint and exits with 0 on success.

## Operations & Deployment

- **Port Isolation:**
  - Database container: `bale-coffee-db` mapped to host port `15440` (isolated from Telegram v2 on `15439`).
  - Bot health watchdog: port `8081`.
- **Containerization:** Multi-stage Docker build producing a lightweight non-root runtime image (`appuser:10001`).
- **Backup & Retention:** `./backup.sh` enforces custom-format `pg_dump -Fc`, structural `pg_restore --list` validation, optional AES-256-CBC encryption, JSON manifest tracking, and 14d/8w/6m GFS retention.
