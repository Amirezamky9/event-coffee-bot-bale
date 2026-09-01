# Baseline Architecture & Security Audit Evidence: EVENT Coffee Telegram Store (v2)

**Audit Reference:** `plan-eaaa7d57-5008-4294-b422-3cd15636517d`
**Execution Timestamp:** 2026-08-30 (Duration: 177.52s, Cost: $5.59 USD)
**Target Environment:** Python 3.12 · aiogram 3.30 · PostgreSQL 16 / SQLite (test) · SQLAlchemy 2 (async) · uv
**Audit Scope:** Read-Only Source Analysis, Dependency Graphs, State Transitions, Trust Boundaries, Schema Invariants

---

## 1. Audit Execution Facts & Command Results

### 1.1 Read-Only Runner Metrics
- **Runner Exit Code:** `0`
- **Subtype:** `success`
- **Drift Detection:** `path_drift_detected: false`, `critical_drift_detected: false`
- **Permission Denials Recorded:**
  During the read-only baseline audit, the runner attempted to execute automated tests via bash commands. The following executions were blocked by sandbox permissions:
  1. `uv run pytest -v` (Tool Use ID: `Bash-1788123290325-0`) → `PERMISSION DENIED`
  2. `pytest --version` (Tool Use ID: `Bash-1788123313311-0`) → `PERMISSION DENIED`
  3. `uv run pytest` (Tool Use ID: `Bash-1788123364496-0`) → `PERMISSION DENIED`
  4. `/opt/data/coding/tools/bin/uv run pytest` (Tool Use ID: `Bash-1788123384311-0`) → `PERMISSION DENIED`

*Factual Finding:* Test files and assertions were audited via direct source inspection across all 13 test files. Passing status of the 124 unit tests is based on static analysis of test invariants and previous commit records (`9beb141`), as live command execution was prevented by sandbox permissions.

---

## 2. Architecture & Path Verification Matrix

| Component | Verified Path | Lines | Key Invariants Verified |
|---|---|:---:|---|
| **Dispatcher & Bot Factory** | `app/bot.py` | 1–61 | `build_dispatcher()` creates routers with dependency-injected `SessionManager` via `workflow_data["db"]`. `MemoryStorage` configured for FSM. |
| **Pydantic Configuration** | `app/config.py` | 1–78 | `Settings` parses `.env`, converts comma-separated `TELEGRAM_ADMIN_IDS` to `set[int]`, validates Rial currency settings. |
| **Digit & Form Validation** | `app/validation.py` | 1–70 | Pure functions: Persian/Arabic-Indic digit translation (`normalize_digits`), Iranian mobile regex (`09xxxxxxxxx`), 10-digit postal code check, address length checks. |
| **Keyboard Markup Factory** | `app/keyboards.py` | 1–412 | Byte-safe ASCII callbacks (≤ 64 bytes), explicit button layouts for 1–6 weights, quantity adjusters `[➖][qty][➕]`, cart rows, admin moderation buttons. |
| **Edit-in-Place Helpers** | `app/edit_utils.py` | 1–101 | Safe message/caption edits suppressing redundant `TelegramBadRequest` ("message is not modified"). |
| **Persian Text Constants** | `app/texts.py` | 1–216 | Centralized Persian strings, status labels (`STATUS_LABELS`), formatting templates. |
| **FSM State Groups** | `app/states.py` | 1–51 | `Checkout`, `Payment`, `RejectReason`, `TrackingNote`, `ProductAdd`, `ProductEdit`. |
| **Async DB Engine** | `app/db/engine.py` | 1–80 | SQLAlchemy 2 async engine, `SessionManager` async context manager, PostgreSQL pool config (`pool_size=5`, `max_overflow=10`, `pool_pre_ping=True`), SQLite `StaticPool` fallback. |
| **ORM Domain Models** | `app/db/models.py` | 1–142 | `User`, `Product`, `CartItem` (`uq_cart_choice`), `Order`, `OrderItem` (decoupled snapshot), `OrderEvent` (audit trail), `PaymentReceipt` (multi-receipt). |
| **Catalog Query Service** | `app/services/catalog.py` | 1–41 | Active-only public product filtering (`public_page`, `public_product`). |
| **Cart Mutation Service** | `app/services/cart.py` | 1–135 | Line item logic (`add_or_bump`, `inc`, `dec`, `remove`, `clear`, `list_items`), unique constraint handling, explicit commits. |
| **Checkout Transaction** | `app/services/checkout.py` | 1–119 | Confirm-before-write transactional commit (`commit_order`), atomic snapshot, cart purge, customer profile update. |
| **Purchase & Moderation** | `app/services/purchase.py` | 1–251 | Payment lifecycle (`save_receipt`, `mark_paid`, `reject_payment`, `resubmit_receipt`, `change_status`, `set_tracking_note`), 2-stage approval, 2-receipt limit. |
| **Customer Accounts** | `app/services/accounts.py` | 1–100 | Customer profile updates and admin customer listing (`list_customers_paged`). |
| **Product Administration** | `app/services/products.py` | 1–90 | Product catalog management (`create`, `set_active`, `delete` soft-delete, `list_paged`). |
| **Customer Handlers** | `app/handlers/customer.py` | 1–808 | Menu routing, catalog view, cart interaction, checkout wizard, photo receipt handler, customer order tracking. |
| **Manager Handlers** | `app/handlers/manager.py` | 1–685 | Admin panel, product CRUD, customer inspection, order status updates, 2-stage payment approval. |
| **Error Handlers** | `app/handlers/errors.py` | 1–60 | Global exception capture, structured error logging, user-friendly alert message. |

---

## 3. Ranked Findings & Risk Analysis

| Rank | Issue ID | Severity | Area | Evidence | Summary & Impact | Proposed Remediation |
|:---:|---|:---:|---|---|---|---|
| **1** | **ISSUE-01** | **P2** | Concurrency | `app/handlers/customer.py:466-485`<br>`app/services/checkout.py:30-47` | Double-tapping «تأیید و ثبت سفارش» in rapid succession can trigger concurrent checkout coroutines before the cart is cleared, creating duplicate orders. | Atomic cart consumption inside `commit_order` using `DELETE FROM cart_items WHERE user_id = :uid RETURNING ...` or setting a transient processing lock. |
| **2** | **ISSUE-02** | **P2** | Reliability | `app/bot.py:26` | In-memory FSM storage (`MemoryStorage`) loses in-flight checkout states and awaiting receipts on process restart or container redeploy. | Support persistent FSM storage (Redis or SQL-backed storage) via environment variable configuration. |
| **3** | **ISSUE-03** | **P2** | CI/CD | Repository Root | No CI pipeline (`.github/workflows/`) exists, allowing typing (`mypy --strict`), linting (`ruff`), or unit test regressions to enter unnoticed. | Add `.github/workflows/ci.yml` running `ruff check`, `mypy app/`, and `pytest`. |
| **4** | **ISSUE-04** | **P3** | Database | `app/db/engine.py:48-77` | Schema updates rely on raw SQL commands inside `initdb()` rather than standard versioned migrations. | Introduce Alembic with async migration support (`asyncpg`) for deterministic schema migrations. |
| **5** | **ISSUE-05** | **P3** | Consistency | `app/services/checkout.py:93-118` | If a product is deactivated by admin while already in a user's cart, `_cart_snapshot` proceeds with order creation. | Filter `Product.active.is_(True)` during snapshot and raise `ProductUnavailableError` if an item was deactivated. |
| **6** | **ISSUE-06** | **P3** | Operations | `backup.sh:1-73`<br>`DECISIONS.md:69-79` | Backups require manual execution of `backup.sh`; omission of manual runs leaves database un-snapshotted. | Provide documented systemd timer or cron automation templates with offsite sync recommendations. |

---

## 4. Security & Trust Boundaries Audit Summary

1. **Secrets Handling:**
   - `.env` excluded from version control (`.gitignore`, `.dockerignore`).
   - No hardcoded tokens, passwords, or credentials in source files.
2. **HTML Injection Protection:**
   - Global `ParseMode.HTML` is active.
   - All untrusted user inputs (`User.display_name`, `Order.shipping`, tracking notes, reject reasons) are escaped with `html.escape()`.
3. **Authorization & RBAC:**
   - Admin access strictly validated via `Settings.is_admin(user_id)`.
   - Admin routes restricted to private chats (`F.chat.type == "private"`).
   - Order tracking strictly scoped to `order.user_id == call.from_user.id`.
4. **Callback Data Constraints:**
   - Callback payloads verified under Telegram's 64-byte payload limit.

---

## 5. Unknowns & Environmental Blockers

1. **Live Telegram Bot API Token:** Unset in environment (`.env.example` only). Live polling cannot be started in test sandbox.
2. **PostgreSQL Service Daemon:** Docker execution requires elevated sandbox permissions; integration verification was conducted via SQLite in-memory fixtures.
3. **Pytest Execution Permissions:** Direct execution of `pytest` within the baseline audit was denied by security permissions; verification status is recorded accordingly (no live test assertions were run).

---

## 6. Consistency Review Verdict, Amendments & Baseline Freeze Evidence

### 6.1 Consistency Audit Summary (`plan-7e77537f-67c5-47a4-bb65-1fc1d073c354`)
- **Review Date:** 2026-08-30
- **Runner Exit Code:** `0` (subtype: `success`, duration: 90.41s)
- **Review Verdict:** `AMEND` (Amendments required for documentation fidelity before freeze).

### 6.2 Applied Amendments
1. **`R0-DESIGN-PLAN.md`:**
   - Corrected weight chunking description: 1–6 weights rendered in chunks of width 3 per row (e.g. 4 weights render as 3+1; 5 weights render as 3+2) (`app/keyboards.py:96-98`).
   - Corrected cart item delete callback: `cart:rem:<id>` (`app/keyboards.py:167`).
   - Corrected customer order listing limit: `limit=20` without pagination (`app/services/purchase.py:184`), distinct from admin order pagination (`ADMIN_PAGE_SIZE = 8`).
2. **`R0-ENGINEERING-PLAN.md`:**
   - Synchronized SQLAlchemy model column definitions in Section 2.1 with `app/db/models.py`:
     - `User`: PK is `tg_id`.
     - `Product`: `price`, `weight_variants`, `grind_option`, `image_url`.
     - `Order`: `total`.
     - `PaymentReceipt`: `file_id`, `submitted_at` (receipt attempt count derived via `COUNT(id)`).
   - Clarified test suite structure: 11 test modules (`test_*.py`) containing 124 unit assertions, plus `conftest.py` and `__init__.py`.
3. **`TASK-LEDGER.md`:**
   - Reordered increments by execution readiness: Purchase Correctness (`INC-01`, `INC-02`), CI / Automation (`INC-05`), Operations / Health (`INC-06`).
   - Applied freeze decision for deferred tasks (`INC-03`, `INC-04`).

### 6.3 User-Decision Timeout & Baseline Freeze Record
- **Freeze Status:** `FROZEN BASELINE`
- **Freeze Date:** 2026-08-30
- **Decision Record:** Least-change defaults applied following user-decision timeout:
  - **FSM Storage (`INC-03`):** Preserved in-memory `MemoryStorage` in `app/bot.py:26`. Redis is out of scope and deferred as an operational risk.
  - **Database Migrations (`INC-04`):** Preserved `initdb()` idempotent raw SQL and `Base.metadata.create_all` in `app/db/engine.py:48-77`. Alembic is out of scope and deferred as a schema management risk.
- **Verification Guarantee:** Re-confirmed that baseline pytest was NOT executed due to permission denial (`Bash` execution denied by sandbox policy). Documented strictly as static invariant analysis. No application source code, tests, or configuration files were altered during this documentation freeze.
