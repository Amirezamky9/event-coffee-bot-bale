# Bale Coffee Bot — Phase 1: Discovery & Design

## Objective

Create a private, isolated Bale messenger sibling of the accepted Telegram event-coffee-bot-v2. This phase covers discovery, architecture design, and spec — NO implementation yet.

## Context

### Accepted Telegram source
- **Repository:** `/opt/data/projects/event-coffee-bot-v2/`
- **Accepted SHA:** `b6159d2d9216d821c0cfd2c34ae5b469ca99607d`
- **Architecture:** aiogram 3.30, PostgreSQL 16, SQLAlchemy 2 async, long-polling
- **Key files to read:**
  - `ARCHITECTURE.md` — full architecture doc
  - `DECISIONS.md` — design decisions
  - `app/config.py` — settings model
  - `app/bot.py` — entry point
  - `app/handlers/customer.py` — customer flow
  - `app/handlers/manager.py` — admin flow
  - `app/services/checkout.py` — checkout logic
  - `app/services/purchase.py` — payment/receipt flow
  - `app/services/cart.py` — cart logic
  - `app/services/catalog.py` — product catalog
  - `app/services/accounts.py` — user management
  - `app/services/products.py` — admin CRUD
  - `app/db/models.py` — data model
  - `app/texts.py` — Persian strings
  - `app/keyboards.py` — keyboard builders
  - `app/states.py` — FSM states
  - `app/validation.py` — input validation
  - `backup.sh` — backup script
  - `docker-run.sh` — Docker setup
  - `Dockerfile` — container build
  - `.github/workflows/` — CI pipeline

### Bale platform references
- **Bale Bot API docs:** `/opt/data/bale-cosmetics-shop/shared/docs-bale-api.md`
- **Bale Mini App constraints:** `/opt/data/bale-cosmetics-shop/shared/research/bale-miniapp-ux-constraints.md`
- **Bale SDK (WebSocket/protobuf):** `/opt/data/bale-cosmetics-shop/qa-workspace-secret/bale-package/`
- **Bale API base URL:** `https://tapi.bale.ai/bot/<TOKEN>/METHOD_NAME`
- **Bale file URL:** `https://tapi.bale.ai/file/bot/<TOKEN>/FILE_PATH`

### Bale bot token (test)
- **Location:** `/opt/data/coding/secure/bale-coffee/runtime.env`
- **Format:** `BALE_BOT_TOKEN=1275588422:***`
- **NEVER expose this token in logs, commits, or reports**

### Bale admin ID
- **Candidate:** `12345678` — status: `FOUND_UNVERIFIED`
- **Source:** Roojan live runtime/compose metadata
- **Rule:** Must be bootstrap-verified via authorized `/start` interaction before enabling admin privileges
- **Do NOT use Telegram IDs for Bale admin**

## Requirements

### Feature parity where Bale permits
- Full coffee store: catalog browsing, cart, checkout, payment, order tracking
- Admin panel: product CRUD, order management, approve/reject payments
- Persian UI (reuse texts.py patterns)
- Same data model (users, products, cart_items, orders, order_items, order_events, payment_receipts)

### Payment: dual mode
1. **Card-to-card** — existing manual receipt flow (photo upload → admin approve/reject)
2. **Bale native payment** — using Bale's invoice API:
   - `sendInvoice` / `createInvoiceLink`
   - `answerPreCheckoutQuery`
   - `pre_checkout_query` update handler
   - `successful_payment` message handler
   - `inquireTransaction` — Bale-specific transaction verification
   - Server-side callback + inquiry verification
   - Exact amount/currency/order binding
   - Idempotency/replay prevention
   - Safe unknown/failed states and reconciliation

### Payment safety rules
- Verified native payment: transitions to `paid`, consumes inventory transactionally, issues customer invoice, notifies admins for preparation/shipping, disables stale controls
- Test forgery/replay/mismatch/duplicates/timeouts/concurrency
- Sandbox/test payment only — NO real charges

### Technical requirements
- aiogram 3.x with custom Bale API base URL (`https://tapi.bale.ai/bot/<TOKEN>/`)
- OR: direct HTTP client to Bale Bot API if aiogram doesn't support custom base URL
- PostgreSQL 16, SQLAlchemy 2 async
- Docker isolated deployment
- Full CI pipeline (GitHub Actions)
- Private push to GitHub
- Backup/monitoring infrastructure

## Phase 1 Deliverables

1. **`docs/discovery.md`** — Platform compatibility analysis:
   - Can aiogram work with Bale's API? (custom base URL support)
   - What Bale API methods are available vs Telegram?
   - What features are missing/different?
   - Payment API capabilities and limitations

2. **`docs/architecture.md`** — Bale-specific architecture:
   - How to adapt the Telegram architecture for Bale
   - Payment flow design (card-to-card + native)
   - Admin identity verification flow
   - Docker/network topology

3. **`docs/spec.md`** — Executable specification:
   - All endpoints/handlers
   - Payment lifecycle state machine
   - Error handling strategy
   - Test strategy

4. **`docs/payment-api.md`** — Payment API documentation:
   - Bale invoice API methods
   - Transaction inquiry
   - Callback verification
   - Idempotency strategy

## Constraints

- **NO implementation in this phase** — design only
- Read ALL Telegram source files before designing
- Read ALL Bale API docs before designing
- Every design decision must reference evidence
- Mark unknowns explicitly — do not guess

## Verification

- All 4 docs exist and are non-empty
- Architecture references specific Telegram source files
- Payment design covers all 6 safety requirements
- Unknowns are explicitly listed
