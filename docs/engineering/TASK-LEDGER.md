# Engineering Task Ledger: EVENT Coffee Telegram Store (v2)

**Document ID:** `TASK-LEDGER`
**Status:** FROZEN BASELINE TRACKER
**Last Updated:** 2026-08-30
**Baseline Run Reference:** `plan-eaaa7d57-5008-4294-b422-3cd15636517d`
**Consistency Review Reference:** `plan-7e77537f-67c5-47a4-bb65-1fc1d073c354`
**Freeze Decision:** Preserved `MemoryStorage` (no Redis) and `initdb()`/`create_all` (no Alembic). Increments ordered: Purchase Correctness first, then Product/Admin, then CI/Security/Health.

---

## 1. Summary of Increments & Status

| ID | Title | Priority | Domain | Dependencies | Status | Blockers / Notes |
|:---:|---|:---:|---|:---:|:---:|---|
| **INC-01** | Checkout Double-Submit Guard | P2 | Purchase Correctness | None | `COMPLETED` | Verified: `docs/engineering/evidence/inc-01.md` |
| **INC-02** | Inactive Product Checkout Guard | P3 | Purchase Correctness | INC-01 | `COMPLETED` | Verified: `docs/engineering/evidence/inc-02.md` |
| **INC-07** | Product/Admin Access & Mutation Safety | P2 | Product / Admin | None | `COMPLETED` | Verified: `docs/engineering/evidence/admin-product.md` |
| **INC-03** | Persistent FSM Storage Backend | P2 | Architecture / Core | None | `DEFERRED` | Preserved `MemoryStorage` (No Redis per freeze decision) |
| **INC-04** | Versioned Migrations (Alembic) | P3 | Database / Admin | None | `DEFERRED` | Preserved `initdb()`/raw SQL (No Alembic per freeze decision) |
| **INC-05** | GitHub Actions CI Pipeline | P2 | CI / Automation | None | `COMPLETED` | Verified locally (`docs/engineering/evidence/ci.md`); Remote CI: `REMOTE_CI_PENDING` |
| **INC-06** | Scheduled Backup Service | P3 | Operations / Health | None | `DEFERRED (Out of Scope)` | Mission scope focuses purchase correctness, product/admin, CI and verification; existing backup.sh was inspected and no deployment/host scheduling mutation is authorized; retain as operational follow-up |
| **ENV-01** | Live Telegram API Integration | — | Environment / Integration | INC-05 | `BLOCKED (Sandbox)` | Live bot token not provisioned in local sandbox |
| **ENV-02** | Live PostgreSQL DB Integration | — | Environment / Integration | None | `BLOCKED (Sandbox)` | Docker daemon / port 15439 execution requires host permissions |

---

## 2. Detailed Increment Breakdown

### INC-01: Checkout Double-Submit Guard
- **Issue Reference:** `ISSUE-01` (`app/handlers/customer.py:466-485`, `app/services/checkout.py:30-47`)
- **Domain:** Purchase Correctness
- **Priority:** P2
- **Status:** `COMPLETED`
- **Dependencies:** None
- **Evidence Reference:** `docs/engineering/evidence/inc-01.md`
- **Acceptance Criteria:**
  1. `commit_order` atomically extracts and clears cart items in one operation.
  2. Concurrent requests for the same `user_id` result in exactly 1 successful order; subsequent calls raise `CartEmptyError` without duplicate rows in `Order` or `OrderItem`.
- **Target Verification Command:** `uv run pytest tests/test_checkout.py`

---

### INC-02: Inactive Product Checkout Guard
- **Issue Reference:** `ISSUE-05` (`app/services/checkout.py:93-118`)
- **Domain:** Purchase Correctness
- **Priority:** P3
- **Status:** `COMPLETED`
- **Dependencies:** `INC-01`
- **Evidence Reference:** `docs/engineering/evidence/inc-02.md`
- **Acceptance Criteria:**
  1. `_consume_cart_snapshot` verifies all items refer to existing and active products (`Product.active == True`).
  2. If an inactive or missing product is in the cart, raises `ProductUnavailableError` and preserves cart contents without creating partial orders/items/events.
  3. Customer handler catches `ProductUnavailableError`, alerts customer via toast, and re-renders cart for review.
- **Target Verification Command:** `uv run pytest tests/test_checkout.py`

---

### INC-07: Product/Admin Access & Mutation Safety
- **Issue Reference:** `ISSUE-07` (`app/handlers/manager.py`, `app/keyboards.py`, `app/texts.py`)
- **Domain:** Product / Admin
- **Priority:** P2
- **Status:** `COMPLETED`
- **Dependencies:** None
- **Evidence Reference:** `docs/engineering/evidence/admin-product.md`
- **Acceptance Criteria:**
  1. Router enforces private chat restrictions for all admin messages and callback queries.
  2. Admin authorization (`get_settings().is_admin(user_id)`) verified across all commands, callback queries, and FSM handlers.
  3. Product creation and editing wizards normalize Persian/Arabic digits and commas for price and weights.
  4. Destructive product soft-delete requires explicit two-stage confirmation before deactivating.
  5. Soft-deleted products remain in DB for historical order foreign key integrity while disappearing from public catalog.
- **Target Verification Command:** `uv run pytest tests/test_admin_products.py`

---

### INC-03: Persistent FSM Storage Backend
- **Issue Reference:** `ISSUE-02` (`app/bot.py:26`)
- **Domain:** Architecture / Core
- **Priority:** P2
- **Status:** `DEFERRED (Out of Scope)`
- **Decision:** Preserve current `MemoryStorage` in `app/bot.py:26`. Do not introduce Redis or external key-value dependencies in this mission. Recorded as deferred risk.
- **Dependencies:** None

---

### INC-04: Versioned Migrations via Alembic
- **Issue Reference:** `ISSUE-04` (`app/db/engine.py:48-77`)
- **Domain:** Database Schema Management
- **Priority:** P3
- **Status:** `DEFERRED (Out of Scope)`
- **Decision:** Preserve current `initdb()` + `Base.metadata.create_all` + raw SQL idempotent constraint handling. Do not introduce Alembic in this mission. Recorded as deferred risk.
- **Dependencies:** None

---

### INC-05: GitHub Actions CI Pipeline
- **Issue Reference:** `ISSUE-03`
- **Domain:** CI / Security / Health
- **Priority:** P2
- **Status:** `COMPLETED`
- **Dependencies:** None
- **Evidence Reference:** `docs/engineering/evidence/ci.md`
- **Remote CI Status:** `REMOTE_CI_PENDING` (No push authorized)
- **Acceptance Criteria:**
  1. `.github/workflows/ci.yml` triggers on push (`main`, `master`, `work/**`) and PR (`main`, `master`).
  2. Runs `uv run ruff check app/ tests/`.
  3. Runs `uv run mypy app/`.
  4. Runs `uv run pytest`.
- **Target Verification Command:** `uv run ruff check app/ tests/ && uv run mypy app/ && uv run pytest`

---

### INC-06: Scheduled Backup Service & Validation
- **Issue Reference:** `ISSUE-06` (`backup.sh:1-73`)
- **Domain:** Operations / Health
- **Priority:** P3
- **Status:** `DEFERRED (Out of Scope)`
- **Decision:** The mission scope focuses purchase correctness, product/admin, CI and verification; existing backup.sh was inspected and no deployment/host scheduling mutation is authorized; retain it as an operational follow-up.
- **Dependencies:** None
