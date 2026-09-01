# R0 Engineering Plan: EVENT Coffee Telegram Store (v2)

**Document ID:** `R0-ENGINEERING-PLAN`
**Status:** FROZEN BASELINE
**Freeze Date:** 2026-08-30
**Decision Record:** User-decision timeout default applied: preserve `MemoryStorage` (no Redis); preserve `initdb`/`Base.metadata.create_all`/raw SQL migration (no Alembic). These are recorded as deferred risks. Increments structured in priority order: Purchase Correctness first, then Product/Admin, then CI/Security/Health.
**Target Stack:** Python 3.12 · aiogram 3.30 · PostgreSQL 16 / SQLite (test) · SQLAlchemy 2 (async) · uv

---

## 1. System Architecture & Component Contracts

### 1.1 Layer Separation & Data Flow
The system operates as a single-process async application adhering to strict layer separation:

```
Telegram Events (aiogram 3.30)
          │
          ▼
Handlers Layer (app/handlers/)
  - customer.py (Customer routing & wizard interaction)
  - manager.py  (Admin routing & moderation)
  - errors.py   (Global error capture & user notification)
          │
          ▼
Keyboards & Presentation Layer (app/keyboards.py, app/texts.py, app/edit_utils.py)
  - Pure markup construction with byte-safe ASCII callbacks (≤ 64 bytes)
  - Centralized Persian strings and HTML escaping
          │
          ▼
Service & Domain Layer (app/services/)
  - catalog.py, cart.py, checkout.py, purchase.py, products.py, accounts.py
  - Encapsulates domain invariants, transitions, and database queries
          │
          ▼
Data Access & ORM Layer (app/db/)
  - SQLAlchemy 2 Async Engine (`SessionManager`)
  - Models: User, Product, CartItem, Order, OrderItem, OrderEvent, PaymentReceipt
```

### 1.2 State Machine Contracts

#### Customer FSM: Checkout Flow (`Checkout`)
- States: `first_name` → `last_name` → `phone` → `postal_code` → `address` → `review`
- Edit loop: When editing a single field from `review`, state enters `editing_field` and transitions directly back to `review` upon validation.
- In-memory collection: No intermediate database records are created during the wizard steps.

#### Payment Lifecycle (`Payment`)
- State: `Payment.awaiting_receipt`
- Allowed actions: Photo receipt submission, `/cancel` or `payment:cancel`.
- Bound: Maximum 2 receipt submission attempts per order.

#### Admin Moderation FSM
- `RejectReason.reason`: Prompts admin for text explanation when rejecting payment.
- `TrackingNote.note`: Prompts admin for tracking number when marking order as `shipped`.
- `ProductAdd.*` / `ProductEdit.*`: Sequential product attribute collection and editing.

---

## 2. Database Integrity & Storage Engine

### 2.1 ORM Entities & Schema Constraints
- **`User` (`app/db/models.py:31`):** Primary key `tg_id` (Telegram user ID), contact information (`first_name`, `last_name`, `phone`, `postal_code`, `address`).
- **`Product` (`app/db/models.py:45`):** Primary key `id`, `name`, `description`, `price` (Rial integer), `weight_variants` (JSON array), `grind_option` (boolean), `image_url`, `active` (boolean for soft delete).
- **`CartItem` (`app/db/models.py:61`):** Composite unique constraint `uq_cart_choice` on `(user_id, product_id, weight, grind)`. Quantity clamped ≥ 1.
- **`Order` (`app/db/models.py:77`):** Indexed on `user_id`. Stores `total`, `shipping` snapshot (JSON/text), `status`, `tracking_note`.
- **`OrderItem` (`app/db/models.py:98`):** Indexed on `order_id`. Independent snapshot rows (unlinked from `Product` foreign keys to ensure historical immutability).
- **`OrderEvent` (`app/db/models.py:113`):** Indexed on `order_id`. Audit log tracking all status changes and timestamps.
- **`PaymentReceipt` (`app/db/models.py:127`):** Indexed on `order_id`. Multi-row receipt records tracking `file_id` and `submitted_at`. (Attempt count is derived from row count).

### 2.2 Transactional Guarantees
- **Atomic Checkout (`checkout.commit_order`):** Executes in a single database transaction:
  1. Validates non-empty cart snapshot.
  2. Creates `Order` and associated `OrderItem` rows.
  3. Deletes customer `CartItem` rows.
  4. Records `OrderEvent(event="created")`.
  5. Updates customer `User` profile.
  6. Commits atomically.

---

## 3. Security, Input Validation & Trust Boundaries

### 3.1 Trust Boundaries
1. **Telegram API Input:** All incoming text and callback data is untrusted.
2. **HTML Injection Prevention:** Bot operates with `ParseMode.HTML`. All user-supplied text (names, addresses, tracking notes, rejection reasons) is sanitized with `html.escape()` prior to formatting into message templates.
3. **Admin Privilege Enforcement:** Gated via `Settings.is_admin(user_id)` reading `TELEGRAM_ADMIN_IDS`. Admin router enforces private chat filtering (`F.chat.type == "private"`) and handler-level access control.
4. **Order Ownership Isolation:** Customer order queries (`my:detail:<id>`) strictly verify `order.user_id == call.from_user.id`.

### 3.2 Pure Validation Rules (`app/validation.py`)
- Digit Normalization: Persian (`۰-۹`) and Arabic-Indic (`٠-٩`) mapped to ASCII `0-9`.
- Names: 2–50 characters, forbidden control characters.
- Phone: Iranian mobile format regex (`^09\d{9}$`).
- Postal Code: Exactly 10 digits (`^\d{10}$`).
- Address: Minimum 5 characters, non-empty after strip.

---

## 4. Verification, Testing & CI/CD Status

### 4.1 Automated Test Suite Structure
The repository contains 11 test modules under `tests/` (plus `conftest.py` and `__init__.py`) covering:
- `test_validation.py`: Digit normalization and string validators.
- `test_cart.py`: Cart item calculations, uniqueness, and cross-user isolation.
- `test_catalog.py`: Active product filtering and catalog pagination.
- `test_checkout.py`: Atomic checkout commit and cart snapshotting.
- `test_purchase.py`: Payment moderation, receipt attempt counts, and status transitions.
- `test_keyboards.py`: Callback payload safety and variant keyboard layouts.
- `test_rendering.py`: HTML escaping and template formatting.
- `test_admin_products.py`: Product wizard, toggle active, and soft-delete.
- `test_fsm_cancel.py`: FSM state cancellation handlers.
- `test_checkout_edit_flow.py`: In-place checkout field editing.
- `test_order_tracking.py`: Customer order history and receipt resubmission limits.

### 4.2 Verification Reality & Execution Status
- **Baseline Audit Execution:** The read-only baseline review runner completed with `exit_code: 0` and `subtype: success`.
- **Pytest Execution Disclaimer:** During the automated baseline audit, test execution commands (`uv run pytest`) were blocked by sandbox permissions (`permission_denials` logged in `.baseline-plan-run.json`). Therefore, automated test execution is **NOT independently verified in this environment**. Passing test counts (124 tests) reflect codebase structure analysis rather than live execution results.
- **Live Infrastructure Verification:**
  - Live Telegram Bot API integration is **PENDING / BLOCKED** (no live token in sandbox; `.env.example` only).
  - PostgreSQL live service integration is **PENDING / BLOCKED** (sandbox requires SQLite in-memory fallback).
  - GitHub Actions CI is **PENDING / MISSING** (no `.github/workflows/` currently configured).

---

## 5. Incremental Engineering Work Packages (Execution-Ready Order)

### Increment 1 (P2 - Purchase Correctness): Checkout Double-Submit Guard (ISSUE-01)
- **Status:** `READY`
- **Dependencies:** None
- **Problem:** Rapid double-tapping of «تأیید و ثبت سفارش» can trigger concurrent checkout coroutines before cart rows are deleted, leading to duplicate orders.
- **Solution:** Introduce atomic cart consumption in `commit_order` (`DELETE FROM cart_items WHERE user_id = :uid RETURNING ...`) or set a transient processing state.
- **Verification:** Concurrent test asserting 1 order created and second invocation raising `CartEmptyError`.

### Increment 2 (P3 - Purchase Correctness): Inactive Product Checkout Guard (ISSUE-05)
- **Status:** `READY`
- **Dependencies:** INC-01 (Purchase correctness group)
- **Problem:** Products deactivated by admin after a user added them to cart are still snapshot into orders.
- **Solution:** Filter `Product.active.is_(True)` during cart snapshot; raise `ProductUnavailableError` if an item is unavailable.
- **Verification:** Unit test deactivating product prior to checkout and asserting checkout rejection.

### Increment 3 (P2 - CI/Security/Health): GitHub Actions CI Pipeline (ISSUE-03)
- **Status:** `READY`
- **Dependencies:** None
- **Problem:** Lack of CI pipeline allows linting (`ruff`), typing (`mypy --strict`), or test regressions into git.
- **Solution:** Create `.github/workflows/ci.yml` running `ruff`, `mypy`, and `pytest`.
- **Verification:** Successful workflow trigger on push and pull requests.

### Increment 4 (P3 - Operations/Health): Automated Backup Scheduling (ISSUE-06)
- **Status:** `READY`
- **Dependencies:** None
- **Problem:** Backups via `backup.sh` are manual.
- **Solution:** Provide systemd service/timer or cron configuration templates for scheduled dumps and offsite sync.
- **Verification:** Dry-run execution of backup script and validation command `backup.sh validate <file>`.

### Deferred Increments (Out-of-Scope per Freeze Decision)
- **Deferred: FSM Persistence & Redis Backend (ISSUE-02):** `MemoryStorage` preserved per freeze decision. No Redis added. Recorded as deferred operational risk.
- **Deferred: Versioned Migrations via Alembic (ISSUE-04):** `initdb()` + `Base.metadata.create_all` + raw SQL idempotent updates preserved per freeze decision. No Alembic added. Recorded as deferred schema evolution risk.

---

## 6. Quality Gates, Rollback & Stop Conditions

### 6.1 Quality Gates
Every proposed increment must satisfy:
1. `ruff check app/ tests/` passes with zero warnings.
2. `mypy app/` passes with `strict = true` and zero type errors.
3. Relevant unit and integration tests pass without regression.
4. Persian UI strings match defined conventions in `app/texts.py`.
5. All user-facing inputs retain strict HTML escaping.

### 6.2 Rollback & Stop Conditions
- If any change causes FSM state desynchronization or breaks Persian digit normalization, halt and revert immediately.
- If an increment introduces foreign key cascades that delete historical `OrderItem` rows on product deletion, halt immediately (soft-delete invariant must remain).
- If an increment alters callback namespaces beyond 64-byte Telegram limit, reject and rework.
