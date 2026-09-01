# EVENT Coffee Store — Bale Sibling Architecture Design (Phase 1)

**Target System:** Bale Coffee Bot (`event-coffee-bot-bale`)  
**Reference System:** Telegram Event Coffee Bot v2 (`event-coffee-bot-v2` @ Git Commit `b6159d2d9216d821c0cfd2c34ae5b469ca99607d`)  
**Phase:** Phase 1 (Discovery & Architecture Design)  
**Status:** DESIGN ONLY — STRICTLY NO IMPLEMENTATION  
**Primary Artifact:** `/opt/data/projects/event-coffee-bot-bale/docs/architecture.md`  

---

## Non-Execution & Scope Declaration

In strict compliance with the Phase 1 directives:
- **NO runtime code, executable scripts, database migrations, Dockerfiles, compose stacks, dependency manifests (`pyproject.toml`/`requirements.txt`), or test harnesses are authored or modified in this repository during this phase.**
- No secrets or credentials from `/opt/data/coding/secure/bale-coffee/runtime.env` have been inspected or included.
- All architecture designs, interface contracts, state machines, and topology specifications in this document are **evidence-based**, grounded in the inspected source code of `event-coffee-bot-v2`, the official Bale Bot API documentation (`/opt/data/bale-cosmetics-shop/shared/docs-bale-api.md`), Bale Mini App constraints (`/opt/data/bale-cosmetics-shop/shared/research/bale-miniapp-ux-constraints.md`), and Bale client packages (`/opt/data/bale-cosmetics-shop/qa-workspace-secret/bale-package/`).

---

# Section I: gstack Office-Hours — Core Architectural Inquiries & Trade-Off Synthesis

This section synthesizes the architectural trade-offs, fundamental tensions, and technical evaluations conducted during the system design session.

```
+---------------------------------------------------------------------------------------------------+
|                                 GSTACK OFFICE-HOURS TRADE-OFF MAP                                 |
+---------------------------------------------------------------------------------------------------+
| Architectural Question   | Chosen Direction              | Rejected Alternatives     | Core Rationale                          |
|--------------------------+-------------------------------+---------------------------+-----------------------------------------|
| 1. Integration Transport | aiogram 3.x with custom       | A) Direct HTTP Client     | Preserves 100% router/FSM/middleware     |
|    & Client Framework    | TelegramAPIServer base URL    | B) Bale WebSocket SDK     | architecture; zero domain rewrite;      |
|                          |                               |                           | fallback boundary strictly defined.     |
|--------------------------+-------------------------------+---------------------------+-----------------------------------------|
| 2. FSM & Dialog Engine   | Plain aiogram FSM with        | A) aiogram-dialog         | High testability; plain async Python;   |
|                          | MemoryStorage                 | B) Redis FSM              | "confirm-before-write" zero DB residue  |
|                          |                               |                           | on abandoned checkout flows.            |
|--------------------------+-------------------------------+---------------------------+-----------------------------------------|
| 3. Payment Processing    | Dual-Mode: Manual C2C +       | A) Card-to-Card only      | Maximizes conversion; provides gateway  |
|    Architecture          | Bale Native Invoice & Inquiry | B) Native Payment only    | automated settlement + human fallback.  |
|--------------------------+-------------------------------+---------------------------+-----------------------------------------|
| 4. Inventory Accounting  | 4-Component Pessimistic       | A) Single integer stock   | Mathematical zero-overselling guarantee |
|    & Ledger Engine       | Ledger (Row Locks + Checks)   | B) App-level soft checks  | under concurrent checkouts & rejections.|
|--------------------------+-------------------------------+---------------------------+-----------------------------------------|
| 5. Admin Authentication  | Static Env Allowlist with     | A) Blind Trust in TG IDs  | Eliminates cross-platform ID hijacking; |
|    & Identity Space      | /start Bootstrap Handshake    | B) DB-managed roles       | protects administrative control plane.  |
|--------------------------+-------------------------------+---------------------------+-----------------------------------------|
| 6. Mini App Role         | Architecture Reference &      | A) Immediate Vue/React UI | Respects Phase 1 boundary; preserves    |
|                          | Contract Seam (No Impl)       | B) Total Scope Omission   | clean extension points for Phase 3.     |
+---------------------------------------------------------------------------------------------------+
```

### Inquiry 1: Why aiogram 3.x on Bale Bot API instead of a custom WebSocket client or raw HTTP client?
- **Evidence:** `event-coffee-bot-v2/app/bot.py:8-12` utilizes aiogram 3.30.0 with `Dispatcher`, `Router`, `MemoryStorage`, and custom middlewares. Bale Bot API documentation (`docs-bale-api.md:15-30, 130-147`) explicitly mirrors the Telegram Bot API HTTP specification (`https://tapi.bale.ai/bot<TOKEN>/METHOD_NAME`).
- **Evaluation:** The WebSocket/Protobuf package (`/opt/data/bale-cosmetics-shop/qa-workspace-secret/bale-package/`) exposes low-level protobuf RPCs (607 methods) intended for user accounts or specialized clients. It lacks bot abstractions (FSM, update routers, keyboard builders). A raw HTTP client would force reimplementing update routing, filter dispatching, FSM storage, and connection pooling from scratch.
- **Decision:** Use aiogram 3.x configured with `TelegramAPIServer(base="https://tapi.bale.ai/bot{token}/{method}", file="https://tapi.bale.ai/file/bot{token}/{path}")`. Maintain a deterministic direct HTTP client fallback pattern exclusively for Bale-specific non-standard endpoints (`inquireTransaction`).

### Inquiry 2: How should payment handle both automated gateway settlement and manual Iranian banking workflows?
- **Evidence:** `event-coffee-bot-v2/DECISIONS.md:43-50` and `app/services/purchase.py:15-100` implement a manual card-to-card receipt upload flow with admin review. `docs-bale-api.md:117-126` and `bale-miniapp-ux-constraints.md:114-159` document Bale's native invoice and inquiry APIs (`sendInvoice`, `answerPreCheckoutQuery`, `successful_payment`, `inquireTransaction`).
- **Evaluation:** Relying solely on native payment blocks customers without active Bale wallet balances or Shetab-linked Bale cards. Relying solely on card-to-card imposes heavy manual admin overhead and exposes the store to forged payment receipts.
- **Decision:** Implement a **Dual-Mode Payment Engine**. When an order is confirmed, the customer selects their preferred payment method:
  1. *Bale Native Payment:* Direct automated checkout via `sendInvoice`, validated via `pre_checkout_query`, captured via `successful_payment`, and reconciled via server-side `inquireTransaction`.
  2. *Card-to-Card Transfer:* Manual photo receipt upload with max 2 attempts, fan-out admin notification, and 2-stage approval/rejection.

### Inquiry 3: How do we solve the Admin ID namespace discrepancy?
- **Evidence:** `event-coffee-bot-v2/app/config.py:36-38` parses `telegram_admin_ids`. In Bale, user IDs belong to a completely independent integer namespace (`docs-bale-api.md:195-201`). Candidate ID `12345678` is cataloged as `FOUND_UNVERIFIED` from legacy runtime metadata.
- **Evaluation:** If a Telegram ID is reused directly on Bale, either no admin can log in, or worse, an arbitrary Bale user who happens to own that numeric ID gains unauthorized full administrative access (product CRUD, customer PII access, financial order manipulation).
- **Decision:** Discard all Telegram admin IDs. Define `BALE_ADMIN_IDS` in configuration. Require a **Bootstrap Verification Handshake** on first startup: when candidate ID `12345678` interacts with `/start`, the system performs an audit handshake before activating full administrative capabilities.

---

# Section II: Adaptation Architecture from Telegram Reference

The Bale sibling adapts the proven, robust architecture of `event-coffee-bot-v2` (`b6159d2d9216d821c0cfd2c34ae5b469ca99607d`).

## 1. Module Adaptation Matrix

```
+-------------------------------------------------------------------------------------------------------------------+
|                                        MODULE-BY-MODULE ADAPTATION MATRIX                                         |
+-------------------------------------------------------------------------------------------------------------------+
| Telegram Source Path          | Target Sibling Path          | Status & Reusability | Line / Section Citation             |
|-------------------------------+------------------------------+----------------------+-------------------------------------|
| app/config.py                 | app/config.py                | Adapted (Env Keys)   | config.py:24-83 (Bale tokens/IDs)   |
| app/bot.py                    | app/bot.py                   | Adapted (Custom API) | bot.py:28-132 (TelegramAPIServer)   |
| app/db/engine.py              | app/db/engine.py             | 100% Reused (Unmod)  | engine.py:1-65 (AsyncSession setup) |
| app/db/models.py              | app/db/models.py             | Adapted (Columns)    | models.py:34-299 (bale_user_id)     |
| app/validation.py             | app/validation.py            | 100% Reused (Unmod)  | validation.py:1-291 (Pure Math/Str) |
| app/texts.py                  | app/texts.py                 | Adapted (Bale terms) | texts.py:1-420 (Persian strings)    |
| app/keyboards.py              | app/keyboards.py             | Adapted (Dual pay)   | keyboards.py:1-250 (Bale layouts)   |
| app/states.py                 | app/states.py                | Adapted (Native pay) | states.py:1-45 (Payment states)     |
| app/edit_utils.py             | app/edit_utils.py            | 100% Reused (Unmod)  | edit_utils.py:1-120 (Edit-in-place) |
| app/health.py                 | app/health.py                | 100% Reused (Unmod)  | health.py:1-160 (Watchdog/probe)    |
| app/logging_setup.py          | app/logging_setup.py         | 100% Reused (Unmod)  | logging_setup.py:1-40 (Structlog)   |
| app/services/accounts.py      | app/services/accounts.py     | Adapted (ID param)   | accounts.py:1-110 (User upsert)     |
| app/services/cart.py          | app/services/cart.py         | 100% Reused (Unmod)  | cart.py:1-162 (Cart math & ledger)  |
| app/services/catalog.py       | app/services/catalog.py      | 100% Reused (Unmod)  | catalog.py:1-41 (Paging & detail)   |
| app/services/checkout.py      | app/services/checkout.py     | 100% Reused (Unmod)  | checkout.py:1-277 (Atomic checkout) |
| app/services/products.py      | app/services/products.py     | 100% Reused (Unmod)  | products.py:1-320 (Admin CRUD)      |
| app/services/purchase.py      | app/services/purchase.py     | Adapted (Native pay) | purchase.py:1-605 (Status & sync)   |
| [NEW]                         | app/services/bale_pay.py     | New Module           | Native Invoice & Inquire Gateway    |
| app/handlers/customer.py      | app/handlers/customer.py     | Adapted (Pay routes) | customer.py:1-612 (Customer flow)   |
| app/handlers/manager.py       | app/handlers/manager.py      | Adapted (Bale auth)  | manager.py:1-754 (Admin panel)      |
| app/handlers/errors.py        | app/handlers/errors.py       | 100% Reused (Unmod)  | errors.py:1-50 (Global error trap)  |
| [NEW]                         | app/handlers/payment.py      | New Router           | Pre-checkout & Invoice handlers     |
| backup.sh                     | backup.sh                    | 100% Reused (Unmod)  | backup.sh:1-445 (AES-256 GFS dump)  |
| docker-run.sh                 | docker-run.sh                | Adapted (Port/Env)   | docker-run.sh:1-95 (Isolated bridge) |
| Dockerfile                    | Dockerfile                   | 100% Reused (Unmod)  | Dockerfile:1-45 (Python 3.12 nonroot)|
+-------------------------------------------------------------------------------------------------------------------+
```

## 2. Integration Mechanics & Fallback Boundary Specification

```
+---------------------------------------------------------------------------------------------------+
|                                  INTEGRATION & FALLBACK BOUNDARY                                  |
+---------------------------------------------------------------------------------------------------+
                                                  |
                                                  v
                               +-------------------------------------+
                               |         Incoming Event / Call       |
                               +-------------------------------------+
                                                  |
                        +-------------------------+-------------------------+
                        |                                                   |
                        v                                                   v
           [Standard Bot API Method]                               [Bale Custom Extension]
       (sendMessage, sendPhoto, getUpdates,                 (inquireTransaction, custom
        sendInvoice, answerPreCheckoutQuery)                 reconciliation HTTP endpoint)
                        |                                                   |
                        v                                                   v
          +---------------------------+                        +--------------------------+
          | aiogram 3.x Client Engine |                        | Standalone HTTP Client   |
          | (AiohttpSession + Custom  |                        | (Async aiohttp session   |
          |  TelegramAPIServer)       |                        |  with strict 10s timeout)|
          +---------------------------+                        +--------------------------+
                        |                                                   |
                        v                                                   v
          +---------------------------+                        +--------------------------+
          | URL: https://tapi.bale.ai |                        | URL: https://tapi.bale.ai|
          | /bot<token>/<method>      |                        | /bot<token>/inquireTrans |
          +---------------------------+                        +--------------------------+
                        |                                                   |
                        +-------------------------+-------------------------+
                                                  |
                                                  v
                               +-------------------------------------+
                               |       Bale Bot API Gateways         |
                               +-------------------------------------+
```

### Primary Transport: aiogram 3.x with Custom `TelegramAPIServer`
- **Configuration Pattern:**
  ```python
  from aiogram.client.session.aiohttp import AiohttpSession
  from aiogram.client.telegram import TelegramAPIServer

  bale_api_server = TelegramAPIServer(
      base="https://tapi.bale.ai/bot{token}/{method}",
      file="https://tapi.bale.ai/file/bot{token}/{path}",
      is_local=False,
  )
  session = AiohttpSession(api=bale_api_server)
  bot = Bot(token=settings.bale_bot_token, session=session)
  ```
- **Capabilities Covered:** Long polling (`getUpdates`), messaging (`sendMessage`, `editMessageText`, `deleteMessage`), media handling (`sendPhoto`, `getFile`, `sendDocument`), inline keyboards (`answerCallbackQuery`), and standard native billing (`sendInvoice`, `createInvoiceLink`, `answerPreCheckoutQuery`).

### Fallback & Extension Boundary: Standalone Async HTTP Client
- **Trigger:** Invocation of `inquireTransaction` (`docs-bale-api.md:125`), which is a Bale-exclusive extension absent from standard Telegram Bot API schemas in aiogram.
- **Contract:** A dedicated `BalePaymentGateway` service encapsulates direct HTTP POST calls to `https://tapi.bale.ai/bot<TOKEN>/inquireTransaction` using the shared `aiohttp.ClientSession` with:
  - Connection timeout: 5.0 seconds
  - Read timeout: 10.0 seconds
  - Exponential backoff: 3 retries (1s, 2s, 4s) on network failures (HTTP 502/503/504)
  - Automatic JSON schema validation on response payload

---

# Section III: System Layers, Boundaries, Data Flow & Topology

## 1. Architectural Layers & Boundary Rules

```
+---------------------------------------------------------------------------------------------------+
|                                  SYSTEM ARCHITECTURAL LAYERS                                      |
+---------------------------------------------------------------------------------------------------+

 [CLIENT LAYER]                 Bale Messenger Client (Mobile / Web / Desktop)
                                                │
                                    HTTPS Long-Polling / Webhook
                                                │
 [INGRESS / ADAPTER LAYER]                      ▼
                               ┌────────────────────────────────────────────────────────┐
                               │ aiogram 3.x Dispatcher & Update Middleware Pipeline     │
                               │ - UpdateHeartbeatMiddleware (Observability)            │
                               │ - AdminAuthorizationFilter (Bale User ID Allowlist)    │
                               │ - InputSanitizationMiddleware (Normalize Persian Digits│
                               └────────────────────────────────────────────────────────┘
                                                │
                                    Routed Events & Callbacks
                                                │
 [PRESENTATION / FSM LAYER]                     ▼
                               ┌────────────────────────────────────────────────────────┐
                               │ Routers & State Machines (MemoryStorage)               │
                               │ - CustomerRouter: Catalog, Cart, 5-Step Checkout Wizard│
                               │ - PaymentRouter: C2C Receipt Upload & Native Invoice   │
                               │ - ManagerRouter: Product CRUD, Ledger & Customer PII   │
                               │ - ErrorsRouter: Unhandled Exception Isolation Trap     │
                               └────────────────────────────────────────────────────────┘
                                                │
                                    Domain Service Invocation
                                                │
 [DOMAIN / BUSINESS LAYER]                      ▼
                               ┌────────────────────────────────────────────────────────┐
                               │ Pure Async Service Layer (Zero Direct SQL in Handlers) │
                               │ - checkout.py: Atomic commit, 4-column stock reserve   │
                               │ - purchase.py: C2C receipt lifecycle & admin sync      │
                               │ - bale_pay.py: Native invoice, pre-check, inquiry      │
                               │ - cart.py: Line calculations & package price rounding  │
                               │ - products.py: Admin catalog CRUD & physical ledger    │
                               │ - accounts.py: User profile & shipping address sync    │
                               └────────────────────────────────────────────────────────┘
                                                │
                                    SQLAlchemy 2 Async Sessions
                                                │
 [PERSISTENCE LAYER]                            ▼
                               ┌────────────────────────────────────────────────────────┐
                               │ PostgreSQL 16 Enterprise Database                      │
                               │ - Tables: users, products, cart_items, orders,         │
                               │   order_items, order_events, payment_receipts,         │
                               │   admin_receipt_deliveries, admin_audit_events         │
                               │ - Constraints: 4-Column Stock Check, Status Enums, UQ  │
                               │ - Concurrency: Pessimistic Row Locking (FOR UPDATE)    │
                               └────────────────────────────────────────────────────────┘
```

## 2. Isolated Deployment & Network Topology

```
+---------------------------------------------------------------------------------------------------+
|                               ISOLATED HOST & CONTAINER TOPOLOGY                                  |
+---------------------------------------------------------------------------------------------------+

                           INTERNET (External Outbound Only)
                                         ▲
                                         │  HTTPS Outbound (443)
                                         │  (Polling tapi.bale.ai)
                                         ▼
+---------------------------------------------------------------------------------------------------+
| HOST MACHINE (Isolated User Namespace)                                                            |
|                                                                                                   |
|  +---------------------------------------------------------------------------------------------+  |
|  | DOCKER BRIDGE NETWORK: `bale-coffee-net` (172.28.0.0/16, Private Subnet)                   |  |
|  |                                                                                             |  |
|  |  +---------------------------------------+   +-------------------------------------------+  |  |
|  |  | CONTAINER: `bale-coffee-bot`          |   | CONTAINER: `bale-coffee-db`               |  |  |
|  |  | - User: appuser (UID 10001)           |   | - Image: postgres:16-alpine               |  |  |
|  |  | - Base: python:3.12-slim-bookworm     |   | - User: postgres (UID 70)                 |  |  |
|  |  | - Entrypoint: python -m app.bot       |   | - Data Volume: /var/lib/postgresql/data   |  |  |
|  |  | - Memory Limit: 512MB                 |   | - Port Bind: 127.0.0.1:15440 (Host Local) |  |  |
|  |  | - Restart: unless-stopped             |   | - Memory Limit: 1024MB                    |  |  |
|  |  +---------------------------------------+   +-------------------------------------------+  |  |
|  |                      │                                     ▲                                |  |
|  |                      └────────── AsyncPG TCP ──────────────┘                                |  |
|  |                                 (Port 5432 Internal)                                        |  |
|  +---------------------------------------------------------------------------------------------+  |
|                                                                                                   |
|  +---------------------------------------------------------------------------------------------+  |
|  | HOST MONITORING & BACKUP CRON                                                               |  |
|  | - Internal Health Probe: curl http://127.0.0.1:8081/health (Every 15s)                      |  |
|  | - Automated Encrypted Backup: backup.sh (AES-256-CBC PBKDF2, GFS 14d/8w/6m)                 |  |
|  +---------------------------------------------------------------------------------------------+  |
+---------------------------------------------------------------------------------------------------+
```

---

# Section IV: Dual Payment Engine & Transactional Safety Architecture

## 1. Payment Lifecycle State Machine

```
                                  +------------------------------+
                                  |   Order Created (status: new)|
                                  | stock: order_reserved_grams  |
                                  +------------------------------+
                                                 │
                        ┌────────────────────────┴────────────────────────┐
                        │                                                 │
                        ▼                                                 ▼
          [Rail A: Card-to-Card Transfer]                   [Rail B: Bale Native Payment]
                        │                                                 │
                        ▼                                                 ▼
          +───────────────────────────+                     +───────────────────────────+
          | Show Card Info & Total    |                     | Call `sendInvoice`        |
          | FSM: Payment.AwaitReceipt |                     | Currency: IRR             |
          | Attempts: 0 / 2           |                     | Nonce: `order:<id>:<uuid>`|
          +───────────────────────────+                     +───────────────────────────+
                        │                                                 │
                        ▼                                                 ▼
          +───────────────────────────+                     +───────────────────────────+
          | Customer Uploads Photo    |                     | Customer Taps "Pay"       |
          | - Save PaymentReceipt row |                     | Bale emits                |
          | - Fan-out notify Admins   |                     | `pre_checkout_query`      |
          +───────────────────────────+                     +───────────────────────────+
                        │                                                 │
                        ▼                                                 ▼
          +───────────────────────────+                     +───────────────────────────+
          | Multi-Admin 2-Stage Review|                     | `answerPreCheckoutQuery`  |
          | - Stage 1: Tap Decision   |                     | - Atomic Stock Re-Verify  |
          | - Stage 2: Confirm Commit |                     | - Match Total Amount      |
          +───────────────────────────+                     | - Respond ok=True / False |
                        │                                   +───────────────────────────+
            ┌───────────┴───────────┐                                     │
            │                       │                                     ▼
            ▼                       ▼                       +───────────────────────────+
     [Admin Rejects]         [Admin Approves]               | Customer PIN & Charge OK  |
            │                       │                       | Bale emits                |
            ▼                       │                       | `successful_payment` Msg  |
+────────────────────────+          │                       +───────────────────────────+
| Status:                |          │                                     │
| `payment_rejected`     |          │                                     ▼
| Release Stock to Avail |          │                       +───────────────────────────+
| If attempts < 2:       |          │                       | `inquireTransaction` Call |
|   Allow Resubmit       |          │                       | - Verify status == PAID   |
| Else:                  |          │                       | - Match trace_no & amount |
|   Status: `cancelled`  |          │                       +───────────────────────────+
+────────────────────────+          │                                     │
            │                       │                                     │
            └───────────────────────┼─────────────────────────────────────┘
                                    │
                                    ▼
                     +─────────────────────────────+
                     | Order Status: `paid`        |
                     | Ledger Transition:          |
                     |   order_reserved -> sold    |
                     | Audit: OrderEvent('paid')   |
                     | Sync: Disable Admin Controls|
                     | Notify Admins for Shipping  |
                     | Send Customer Final Invoice |
                     +─────────────────────────────+
                                    │
                                    ▼
                     +─────────────────────────────+
                     | Fulfillment:                |
                     | `confirmed` -> `shipped`    |
                     | -> `done`                   |
                     +─────────────────────────────+
```

## 2. The Six Critical Payment Safety Guarantees

```
+-------------------------------------------------------------------------------------------------------------------+
|                                    SIX CRITICAL PAYMENT SAFETY GUARANTEES                                         |
+-------------------------------------------------------------------------------------------------------------------+
| # | Safety Dimension              | Mechanism & Implementation Architecture                                       |
|---+-------------------------------+-------------------------------------------------------------------------------|
| 1 | Exact Binding                 | - Invoice payload binds `order_id` + random cryptographic nonce: `ord:<id>:<uuid>`|
|   | (Amount, Currency, Order)     | - Pre-checkout verifies `query.total_amount == order.total` (Integer Rial).   |
|   |                               | - Currency strictly enforced as `"IRR"`.                                     |
|---+-------------------------------+-------------------------------------------------------------------------------|
| 2 | Transactional Inventory       | - Checkout reserves stock: `order_reserved_grams += req_grams`.               |
|   | Consumption                   | - On payment capture: `order_reserved_grams -= g`, `sold_grams += g`.         |
|   |                               | - On rejection/cancel: `order_reserved_grams -= g`, available increases.      |
|   |                               | - DB Check Constraint: `admin_held + sold + reserved <= stock_grams`.        |
|---+-------------------------------+-------------------------------------------------------------------------------|
| 3 | Idempotency & Replay Defense  | - DB Unique Index on `(order_id, payment_charge_id)`.                         |
|   |                               | - Duplicate `successful_payment` updates return 200 OK without double-burn.   |
|   |                               | - Order status check: transition to `paid` occurs ONLY if current is `new`.  |
|---+-------------------------------+-------------------------------------------------------------------------------|
| 4 | Concurrency & Row Locking     | - Pessimistic locking: `SELECT ... FOR UPDATE` on `Order` and `Product` rows. |
|   |                               | - Products locked in sorted ID order to prevent database deadlocks.           |
|   |                               | - Per-user FSM mutex `_USER_CHECKOUT_LOCKS` prevents double-click checkout.   |
|---+-------------------------------+-------------------------------------------------------------------------------|
| 5 | Timeout, Unknown State &      | - If `inquireTransaction` returns timeout / 5xx: Order stays in `pending_verif`|
|   | Automated Reconciliation      | - Background reconciliation worker queries unverified charges every 60s.     |
|   |                               | - If charge expired / unpaid after 30 mins: cancel order and release stock.   |
|---+-------------------------------+-------------------------------------------------------------------------------|
| 6 | Test Sandbox Isolation        | - Development & QA environments use Bale Test Token (`TEST:...`).             |
|   |                               | - Zero live financial routing; synthetic Shetab test card profiles.           |
+-------------------------------------------------------------------------------------------------------------------+
```

---

# Section V: Admin Identity Bootstrap Verification & Access Control

## 1. The Cross-Platform Identity Vulnerability
In `event-coffee-bot-v2/app/config.py:36-67`, administrative authorization relies on checking `message.from_user.id in settings.admin_ids`.
- **Platform Invariant:** Bale user IDs and Telegram user IDs exist in separate, non-overlapping numeric domains (`docs-bale-api.md:195-201`).
- **Risk:** Directly transferring a Telegram ID (e.g. `100481234`) to Bale is dangerous: an unrelated Bale user with that ID would inherit full administrative privileges.
- **Candidate ID:** `12345678` is cataloged as `FOUND_UNVERIFIED` from legacy container metadata.

## 2. The Bootstrap Handshake Protocol

```
+---------------------------------------------------------------------------------------------------+
|                               ADMIN BOOTSTRAP HANDSHAKE PROTOCOL                                  |
+---------------------------------------------------------------------------------------------------+

 User (Bale Client)                                                             Bale Coffee Bot
        │                                                                              │
        │─── 1. Sends `/start` or `/admin` ───────────────────────────────────────────►│
        │                                                                              │
        │                                                                   [Identity Check]
        │                                                                   Is user.id in BALE_ADMIN_IDS?
        │                                                                              │
        │                                                                   ┌──────────┴──────────┐
        │                                                                   ▼                     ▼
        │                                                                 [NO]                  [YES]
        │                                                                   │                     │
        │◄── 2. Error: `texts.ERROR_NOT_ADMIN` ─────────────────────────────┤                     │
        │    ("⛔ خطا: شما دسترسی مدیریت ندارید.")                          │                     │
        │                                                                                         │
        │                                                                              [Bootstrap Check]
        │                                                                              Is status UNVERIFIED?
        │                                                                                         │
        │                                                                              ┌──────────┴──────────┐
        │                                                                              ▼                     ▼
        │                                                                            [YES]                  [NO]
        │                                                                              │              (Already Active)
        │◄── 3. Prompts Bootstrap Security Challenge ──────────────────────────────────┤                     │
        │    ("🔐 احراز هویت اولیه مدیر بله: لطفاً توکن فعال‌سازی را وارد کنید")       │                     │
        │                                                                              │                     │
        │─── 4. Submits Activation Secret via Private Message ────────────────────────►│                     │
        │                                                                              │                     │
        │                                                                   [Constant-Time Compare]          │
        │                                                                   HMAC(secret, env_salt)           │
        │                                                                              │                     │
        │                                                                   ┌──────────┴──────────┐          │
        │                                                                   ▼                     ▼          │
        │                                                                [Valid]              [Invalid]      │
        │                                                                   │                     │          │
        │                                                                   │       Log Security Alert       │
        │                                                                   │       Block Admin Session      │
        │                                                                   │                     │          │
        │                                                     [Persist Bootstrap State]   │                  │
        │                                                     Write `admin_audit_events`  │                  │
        │                                                     Mark Admin ID VERIFIED      │                  │
        │                                                                   │             │                  │
        │◄── 5. Welcome to Admin Panel + Main Control Keyboard ─────────────┴─────────────┼──────────────────┘
        │    (Product CRUD, Orders, Ledger, Customer PII)                                 │
```

## 3. Multi-Admin Receipt Synchronization Engine
When a customer submits a manual payment receipt:
1. `purchase.save_receipt` writes the `PaymentReceipt` record (`app/services/purchase.py:71-98`).
2. The bot fans out notifications with photo and inline decision keyboards to **all** verified admin IDs in `BALE_ADMIN_IDS`.
3. For each admin chat, the message reference is recorded in `AdminReceiptDelivery(order_id, admin_id, message_id)`.
4. When **any** admin taps "Approve" or "Reject" and confirms:
   - The order status atomically transitions to `paid` or `payment_rejected`.
   - The sync engine queries all `AdminReceiptDelivery` records for that order.
   - For every other admin chat, the bot calls `editMessageReplyMarkup` / `editMessageCaption`, replacing the action buttons with an immutable status badge:  
     `"✅ تایید شد توسط ادمین (کد: 12345678)"` or `"❌ رد شد توسط ادمین (علت: فیش نامعتبر)"`.

---

# Section VI: Bale Mini App Architectural Boundary & Future Seam

## 1. Phase 1 Boundary: Reference Only
In accordance with task constraints, **no Mini App code or frontend assets are implemented in this phase**.

## 2. Technical Constraints from Official Documentation
Based on `/opt/data/bale-cosmetics-shop/shared/research/bale-miniapp-ux-constraints.md:1-249`:
1. **Host Bridge SDK:** The Mini App must load `https://tapi.bale.ai/miniapp.js?3` before any application scripts (`bale-miniapp-ux-constraints.md:33, 41-45`).
2. **Authentication Handshake:** The client receives `window.Bale.WebApp.initData`. The backend must validate the HMAC-SHA256 signature against the bot token before trusting `user_id`.
3. **Data TTL:** `initData` has a default lifespan of 3600 seconds (1 hour) (`bale-miniapp-ux-constraints.md:58-61`).
4. **Native Payment in Mini App:** Invoices inside the Mini App are triggered via `Bale.WebApp.openInvoice(url, callback)` generated via `createInvoiceLink` (`docs-bale-api.md:126`).
5. **UI/Theme Adaptation:** The Mini App must subscribe to `themeChanged` and adapt colors to `colorScheme` (`light` / `dark`) and `themeParams`.

## 3. Future Architectural Seam (Phase 3+)
The service layer (`app/services/catalog.py`, `cart.py`, `checkout.py`, `bale_pay.py`) is designed as pure Python async domain logic. When a Mini App is introduced in future phases:
- A lightweight FastAPI / aiohttp REST router can be attached to the application.
- The REST router will invoke the **exact same domain service functions** without modifying database models or business rules.

---

# Section VII: Deployment, Security, Observability & CI/CD Principles

## 1. Container Isolation & Runtime Security
- **Non-Root Execution:** Container runs strictly as `appuser:10001` (`nobody:nogroup`).
- **Filesystem Hardening:** Read-only root filesystem with explicit ephemeral volume mounts for `/tmp` and `/app/logs`.
- **Capability Dropping:** Drop all Linux capabilities (`cap_drop: [ALL]`), `no-new-privileges:true`.
- **Network Ingress:** Zero open public ports. All communication with Bale occurs via outbound HTTPS polling on port 443.

## 2. Observability & Watchdog Infrastructure
Reusing the health architecture from `event-coffee-bot-v2/app/health.py:1-160`:
- **Internal Health Server:** `aiohttp` web server running on `127.0.0.1:8081/health`.
- **Heartbeat Collectors:**
  - `last_update_time`: Monotonically updated by `UpdateHeartbeatMiddleware` on every incoming Bale update.
  - `db_probe_healthy`: Updated every 15 seconds by background `SELECT 1` loop.
  - `bale_api_latency_ms`: Rolling 60-second average latency of Bale Bot API HTTP calls.
- **Liveness & Readiness Semantics:** If no updates are received for > 300 seconds during active hours or DB probe fails 3 consecutive times, `/health` returns HTTP 503, triggering container watchdog restart.

## 3. Backup & Disaster Recovery Hardening
Reusing the battle-tested `backup.sh` (`event-coffee-bot-v2/backup.sh:1-445`):
- **Custom-Format PostgreSQL Dump:** `pg_dump -Fc --no-owner --no-privileges`.
- **Integrity Validation:** Every archive is immediately inspected via `pg_restore --list` before acceptance.
- **Symmetric Encryption:** OpenSSL AES-256-CBC with PBKDF2 salt derivation (`openssl enc -aes-256-cbc -pbkdf2`).
- **Grandfather-Father-Son (GFS) Rotation:**
  - Daily: 14 retention slots
  - Weekly (Sundays): 8 retention slots
  - Monthly (1st of month): 6 retention slots
- **Sanitized Manifest:** Outputs secret-free JSON status report with SHA-256 digests and file sizes.

## 4. Continuous Integration & Quality Gates
- **Static Analysis:** `ruff check --fix` and `ruff format --check`.
- **Strict Type Checking:** `mypy --strict` on all modules under `app/`.
- **Integration Test Suite:** `pytest -v --asyncio-mode=auto` executed against in-memory SQLite (`aiosqlite`) covering 100% of state transitions, stock ledger constraints, payment validation, and Persian string normalization.

---

# Section VIII: gstack Spec — Formal System Contracts & State Machines

## 1. Customer Checkout FSM Contract (`app/states.py`)

```
                  +--------------------------+
                  |         [START]          |
                  +--------------------------+
                               │
                      /start or menu:cart
                               │
                               ▼
                  +--------------------------+
                  |  Checkout.EnteringName   | <── Invalid name -> Re-prompt
                  +--------------------------+
                               │ Valid first name
                               ▼
                  +--------------------------+
                  | Checkout.EnteringLastName| <── Invalid last name -> Re-prompt
                  +--------------------------+
                               │ Valid last name
                               ▼
                  +--------------------------+
                  |  Checkout.EnteringPhone  | <── Invalid Iranian phone -> Re-prompt
                  +--------------------------+
                               │ Valid phone (09xxxxxxxxx)
                               ▼
                  +--------------------------+
                  | Checkout.EnteringPostal  | <── Invalid 10-digit postal -> Re-prompt
                  +--------------------------+
                               │ Valid 10-digit postal code
                               ▼
                  +--------------------------+
                  | Checkout.EnteringAddress | <── Address too short (< 10 chars) -> Re-prompt
                  +--------------------------+
                               │ Valid street address
                               ▼
                  +--------------------------+
                  |    Checkout.ReviewOrder  | ──► [Tap Edit] ──► Field Picker ──► Re-ask Field
                  +--------------------------+
                               │
                        [Tap Confirm]
                               │
                               ▼
                  +--------------------------+
                  |  checkout.commit_order() |
                  |  - Atomic DB Transaction |
                  |  - Reserve Stock Grams   |
                  |  - Order Status: `new`   |
                  +--------------------------+
```

## 2. 4-Column Inventory Ledger Invariants (`app/db/models.py`)

For any product row $P$ at any instant $t$:
$$\text{stock\_grams} = \text{admin\_held\_grams} + \text{sold\_grams} + \text{order\_reserved\_grams} + \text{available\_grams}$$

$$\text{stock\_grams} \ge 0, \quad \text{admin\_held\_grams} \ge 0, \quad \text{sold\_grams} \ge 0, \quad \text{order\_reserved\_grams} \ge 0, \quad \text{available\_grams} \ge 0$$

$$\text{physical\_on\_hand\_grams} = \text{stock\_grams} - \text{sold\_grams}$$

```
+---------------------------------------------------------------------------------------------------+
| State Transition Event    | order_reserved_grams | sold_grams    | available_grams | Total Stock  |
|---------------------------+----------------------+---------------+-----------------+--------------|
| 1. Order Committed (new)  | + delta_grams        | 0             | - delta_grams   | Unchanged    |
| 2. Payment Approved (paid)| - delta_grams        | + delta_grams | 0               | Unchanged    |
| 3. Payment Rejected/Cancel| - delta_grams        | 0             | + delta_grams   | Unchanged    |
| 4. Admin Physical Intake  | 0                    | 0             | + new_grams     | + new_grams  |
| 5. Admin Reserve Hold     | 0                    | 0             | - hold_grams    | Unchanged    |
+---------------------------------------------------------------------------------------------------+
```

## 3. Bale Native Payment API Wire Schemas

### Request: `sendInvoice`
```json
{
  "chat_id": 12345678,
  "title": "سفارش قهوه تخصصی EVENT #1042",
  "description": "بسته ۲۵۰ گرمی دان اسپرسو بلند + ۱ کیلوگرم کلمبیا سوپریمو",
  "payload": "order:1042:nonce_8f3b19c2e4",
  "provider_token": "TEST:BALE_PAY_TOKEN_SANDBOX",
  "currency": "IRR",
  "prices": [
    {
      "label": "جمع کل اقلام سفارش",
      "amount": 4750000
    }
  ],
  "photo_url": "https://domain.com/static/coffee-order.jpg",
  "need_name": false,
  "need_phone_number": false,
  "need_email": false,
  "need_shipping_address": false,
  "is_flexible": false
}
```

### Inbound Update: `pre_checkout_query`
```json
{
  "update_id": 10029481,
  "pre_checkout_query": {
    "id": "pcq_9928174625",
    "from": {
      "id": 12345678,
      "is_bot": false,
      "first_name": "Ali",
      "username": "ali_coffee"
    },
    "currency": "IRR",
    "total_amount": 4750000,
    "invoice_payload": "order:1042:nonce_8f3b19c2e4"
  }
}
```

### Inbound Update: `successful_payment`
```json
{
  "update_id": 10029482,
  "message": {
    "message_id": 5042,
    "from": {
      "id": 12345678,
      "is_bot": false,
      "first_name": "Ali",
      "username": "ali_coffee"
    },
    "chat": {
      "id": 12345678,
      "type": "private"
    },
    "date": 1725184820,
    "successful_payment": {
      "currency": "IRR",
      "total_amount": 4750000,
      "invoice_payload": "order:1042:nonce_8f3b19c2e4",
      "provider_payment_charge_id": "CHG_BALE_9988776655",
      "telegram_payment_charge_id": "TPC_BALE_11223344"
    }
  }
}
```

### Request & Response: `inquireTransaction`
- **Request:** `POST https://tapi.bale.ai/bot<TOKEN>/inquireTransaction`
  ```json
  {
    "charge_id": "CHG_BALE_9988776655"
  }
  ```
- **Response:**
  ```json
  {
    "ok": true,
    "result": {
      "status": "PAID",
      "amount": 4750000,
      "currency": "IRR",
      "trace_no": "TRC-987654321",
      "reference_id": "REF-55443322",
      "paid_at": 1725184820
    }
  }
  ```

---

# Section IX: gstack Plan-Eng-Review — Engineering Critique, Risks & Edge Cases

## 1. Adversarial Failure Mode Analysis

```
+-------------------------------------------------------------------------------------------------------------------+
|                                     ADVERSARIAL FAILURE MODE & MITIGATION MATRIX                                  |
+-------------------------------------------------------------------------------------------------------------------+
| Failure Scenario              | Blast Radius                     | Engineering Mitigation & Recovery             |
|-------------------------------+----------------------------------+-----------------------------------------------|
| 1. Bale Gateway Timeout on    | Customer card is debited by bank | - Pre-checkout responds within 5s ceiling.    |
|    `answerPreCheckoutQuery`   | but bot fails to confirm charge. | - Auto-reconciliation worker polls unverified  |
|                               |                                  |   invoices via `inquireTransaction`.          |
|                               |                                  | - If charged, transitions order to `paid`.    |
|-------------------------------+----------------------------------+-----------------------------------------------|
| 2. Replay of Duplicate        | Malicious user attempts to mark  | - Unique DB constraint on payment charge IDs. |
|    `successful_payment` Msg   | multiple orders paid with 1 fee. | - Nonce verification against `order.id`.      |
|                               |                                  | - State machine rejects if status != `new`.   |
|-------------------------------+----------------------------------+-----------------------------------------------|
| 3. High-Concurrency Stock Race| 2 customers checkout last 250g   | - `commit_order` acquires row-level locks     |
|    at identical millisecond   | package simultaneously.          |   via `SELECT ... FOR UPDATE` on Product rows.|
|                               |                                  | - First caller reserves; second gets friendly |
|                               |                                  |   `InsufficientStockError` without corruption.|
|-------------------------------+----------------------------------+-----------------------------------------------|
| 4. Network Partition during   | One admin approves while another | - Multi-admin sync engine stores delivery IDs |
|    Multi-Admin Receipt Review | sees stale buttons.              | - First approval transitions order status.    |
|                               |                                  | - Subsequent taps return toast: " قبلاً ثبت شد"|
|                               |                                  | - Background task reconciles unsynced cards.  |
|-------------------------------+----------------------------------+-----------------------------------------------|
| 5. Malicious Receipt Image    | Attacker uploads 50MB corrupted  | - Strict photo size validation (<= 10MB).     |
|    or Flood Attack            | file to exhaust disk/bandwidth.  | - Max 2 receipt submissions per order.        |
|                               |                                  | - File downloads streamed to isolated temp.   |
|-------------------------------+----------------------------------+-----------------------------------------------|
| 6. Unverified Admin ID Hijack | Malicious Bale user tries        | - Hardcoded bootstrap verification secret.    |
|                               | `/admin` with forged ID.         | - Constant-time token verification.           |
|                               |                                  | - Security alert logged on failed attempts.   |
+-------------------------------------------------------------------------------------------------------------------+
```

---

# Section X: gstack Autoplan — Phased Roadmap, Unknowns & Gates

## 1. Phased Delivery Roadmap

```
+---------------------------------------------------------------------------------------------------+
|                                    PHASED DELIVERY ROADMAP                                        |
+---------------------------------------------------------------------------------------------------+

 [PHASE 1: Discovery & Architecture Design] (CURRENT)
 ├── discovery.md: Platform compatibility & method parity matrix
 ├── architecture.md: Full system architecture, dual payment & security
 ├── spec.md: Detailed API contracts & FSM specifications
 └── payment-api.md: Bale native payment integration & inquiry guide

 [PHASE 2: Repository Isolation & Core Backend Implementation]
 ├── Initialize /opt/data/projects/event-coffee-bot-bale/
 ├── Setup pyproject.toml, ruff, mypy, and Dockerfile
 ├── Port SQLAlchemy models, 4-column ledger & migrations
 ├── Port domain services: cart, catalog, checkout, accounts, products
 └── Implement in-memory SQLite unit & integration test suites (100% pass)

 [PHASE 3: Dual Payment Engine & Bale Routers]
 ├── Implement app/services/bale_pay.py (Invoice, Pre-checkout, Inquire)
 ├── Implement app/handlers/customer.py & manager.py (Bale adapted)
 ├── Implement multi-admin receipt delivery synchronization engine
 └── Execute synthetic sandbox payment integration tests

 [PHASE 4: Containerization, Deployment & Live Verification]
 ├── Build isolated Docker container (appuser non-root)
 ├── Execute docker-run.sh with isolated bridge network
 ├── Verify /health endpoint, DB heartbeat & backup rotation
 └── Execute live end-to-end customer and admin verification
```

## 2. Explicit Unknowns & Empirical Verification Gates

```
+----+---------------------------------------------------+---------------------------------------------------+----------------------------------------------------+
| #  | Unknown Parameter / Behavior                      | Risk Description                                  | Verification Gate (Phase 2 / 3 Preflight)          |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
| U1 | `inquireTransaction` Exact Error Schemas          | Failure response JSON for cancelled or expired    | Execute live inquiry against test sandbox token    |
|    |                                                   | transactions is not fully detailed in docs.       | and record all response status strings.            |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
| U2 | `sendInvoice` Behavior in Group / Channel Context | Coffee store is private-only; group invoice       | Ensure router middleware strictly rejects non-     |
|    |                                                   | handling might differ on Bale.                    | private chat events at the entry point.            |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
| U3 | Bale Long-Polling Max Server Timeout              | Telegram allows up to 50s; Bale max polling       | Configure polling timeout to 30s; observe HTTP      |
|    |                                                   | keep-alive connection behavior.                   | keep-alive behavior on `getUpdates`.               |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
| U4 | Candidate Admin ID `12345678` Authenticity        | Candidate ID is unverified in legacy metadata.    | Enforce bootstrap `/start` activation challenge    |
|    |                                                   |                                                    | before granting admin privileges.                  |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
| U5 | Bale API Media Upload File Size Ceiling           | Telegram supports 50MB; Bale receipt photo max    | Validate receipt photo compression and test image  |
|    |                                                   | size might be constrained to 10MB or 20MB.        | uploads up to 10MB.                                |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
| U6 | Toast Notification Alert Support in Bale          | `answerCallbackQuery(show_alert=True)` modal popup| Test modal vs banner rendering on Bale mobile and  |
|    |                                                   | rendering differences on Bale mobile client.      | web clients during QA pass.                        |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
```

---

# Section XI: Self-Review & Quality Assurance Checklist

- [x] **Strict Non-Execution Constraint:** Zero runtime code, dependencies, routes, or tests authored. Design only.
- [x] **Telegram Reference Evidence:** Module-by-module mapping matrix cites exact file paths, line numbers, and architectural patterns from `event-coffee-bot-v2` (`b6159d2d9216d821c0cfd2c34ae5b469ca99607d`).
- [x] **Integration Choice & Fallback:** aiogram 3.x with custom `TelegramAPIServer` base URL selected; direct HTTP client fallback boundary strictly defined for `inquireTransaction`.
- [x] **Dual Payment Safety:** All 6 safety requirements specified (exact binding, transactional inventory, idempotency/replay, pessimistic locking, timeout reconciliation, sandbox isolation).
- [x] **Admin Identity Verification:** Cross-platform ID discrepancy resolved via the bootstrap handshake protocol without trusting Telegram IDs.
- [x] **Mini App Boundary:** Clearly defined as architectural constraint and future reference, zero implementation in this phase.
- [x] **Operations & Hardening:** Isolated Docker topology, non-root user, internal health watchdog, AES-256 GFS backup, and CI quality gates specified.
- [x] **gstack Synthesis:** Natural language workflow synthesizes office-hours, spec, plan-eng-review, autoplan, and self-review.

---
**End of Architecture Document.**  
*Phase 1 Architectural Design Completed. Strictly No Implementation Code Authored.*
