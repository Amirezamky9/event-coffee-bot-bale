# Executable Specification: Bale Messenger Coffee Bot Sibling (Phase 1)

**Target System:** Bale Coffee Bot (`event-coffee-bot-bale`)  
**Reference System:** Telegram Event Coffee Bot v2 (`event-coffee-bot-v2` @ SHA `b6159d2d9216d821c0cfd2c34ae5b469ca99607d`)  
**Phase:** Phase 1 (Discovery & Architecture Design)  
**Document Status:** COMPLETE SPECIFICATION — STRICTLY NO IMPLEMENTATION  
**Target Path:** `/opt/data/projects/event-coffee-bot-bale/docs/spec.md`  

---

## 1. Scope, Non-Goals, Assumptions & References

### 1.1 "NO IMPLEMENTATION" Declaration
In strict compliance with Phase 1 directives:
- **NO runtime code, executable scripts, database migrations, Dockerfiles, docker-compose configurations, dependencies (`pyproject.toml` / `requirements.txt`), or test harnesses are implemented in this phase.**
- This document serves exclusively as an **executable specification and contract definition** for Phase 2 implementation.
- No secrets, tokens, or credentials from `/opt/data/coding/secure/bale-coffee/runtime.env` have been read, logged, or included.

### 1.2 System Scope
The Bale Coffee Bot sibling is an isolated, private messenger store operating on the Bale Bot API (`https://tapi.bale.ai`), delivering:
1. Full coffee catalog browsing with dynamic weight packaging and grind selection.
2. In-memory cart management with integer price calculations in Iranian Rial (IRR).
3. 5-step FSM customer checkout wizard with atomic order commitment and pessimistic stock reservation.
4. **Dual-Mode Payment Engine**:
   - *Rail A (Manual Card-to-Card):* Receipt photo upload (max 2 attempts) with multi-admin delivery sync and two-stage approval/rejection.
   - *Rail B (Bale Native Payment):* Automated invoice generation (`sendInvoice`), pre-checkout inventory validation (`answerPreCheckoutQuery`), funds capture (`successful_payment`), and post-settlement server inquiry (`inquireTransaction`).
5. Role-restricted Admin Panel: Product catalog CRUD, 4-column physical inventory ledger, customer PII lookup, Excel reports export, and delivery status updates.
6. Containerized, non-root execution topology with internal health monitoring watchdog and encrypted GFS backup system.

### 1.3 Non-Goals
- **No Mini App Web Frontend Implementation:** WebApp integration remains an architectural reference seam for future phases.
- **No WebSocket Client:** Low-level Protobuf RPC (`qa-workspace-secret/bale-package`) is rejected in favor of the HTTP Bot API.
- **No Direct Telegram ID Mapping:** Telegram user IDs are not trusted or transferred to Bale.
- **No Float Currency:** All monetary amounts are integer Iranian Rial (`IRR`).

### 1.4 Baseline Assumptions
1. **Transport Protocol:** aiogram 3.x configured with custom `TelegramAPIServer` (`base="https://tapi.bale.ai/bot{token}/{method}"`, `file="https://tapi.bale.ai/file/bot{token}/{path}"`).
2. **Persistence Engine:** PostgreSQL 16 with async SQLAlchemy 2.0 and `asyncpg` driver.
3. **Database Transactions:** Read Committed isolation level with explicit pessimistic locking (`SELECT ... FOR UPDATE`) on order commitment and payment capture.
4. **State Machine:** In-memory `aiogram.fsm.storage.memory.MemoryStorage` adhering to the "confirm-before-write" pattern.

### 1.5 Normative References
- Telegram Reference Architecture: `/opt/data/projects/event-coffee-bot-v2/ARCHITECTURE.md`
- Telegram Reference Decisions: `/opt/data/projects/event-coffee-bot-v2/DECISIONS.md`
- Phase 1 Discovery: `/opt/data/projects/event-coffee-bot-bale/docs/discovery.md`
- Phase 1 Architecture: `/opt/data/projects/event-coffee-bot-bale/docs/architecture.md`
- Bale Bot API Documentation: `/opt/data/bale-cosmetics-shop/shared/docs-bale-api.md`
- Bale Mini App UX Constraints: `/opt/data/bale-cosmetics-shop/shared/research/bale-miniapp-ux-constraints.md`

---

## 2. Endpoint, Update & Handler Contract Table

All interactions are routed through aiogram 3.x routers with strict type filters and chat privacy validation.

```
+------------------------------------------------------------------------------------------------------------------------------------------+
|                                                   BALE BOT HANDLER & CONTRACT TABLE                                                      |
+------------------------------------------------------------------------------------------------------------------------------------------+
| Scope / Domain   | Trigger / Route Filter        | Type / Method           | Input Parameters / Payload     | Expected System Action / Response       |
|------------------+-------------------------------+-------------------------+--------------------------------+-----------------------------------------|
| Customer Ingress | `/start` (private chat)       | Message (CommandStart)  | `message.from_user.id`         | Reset FSM; upsert user; send welcome +  |
|                  |                               |                         |                                | inline menu (`pad_start`).              |
| Customer Ingress | `/help` (private chat)        | Message (Command)       | `message.from_user.id`         | Reset FSM; display help text & support. |
| Customer Ingress | `/cancel` (private chat)      | Message (Command)       | FSM Active State               | Clear FSM state; return to home menu.   |
| Customer Catalog | `menu:catalog`                | CallbackQuery           | `callback_data`                | Render catalog page 1 (editMessageText).|
| Customer Catalog | `catalog:page:<page>`         | CallbackQuery           | `page: int`                    | Render target catalog page with nav.    |
| Customer Catalog | `product:view:<id>`           | CallbackQuery           | `id: int`                      | Render product card (photo/text) +      |
|                  |                               |                         |                                | weight selector (`product_detail` kb).  |
| Customer Catalog | `pd:<id>:<w>:<g>:<qty>`       | CallbackQuery           | `pid, weight, grind, qty`      | Update inline keyboard selection.       |
| Customer Cart    | `menu:cart`                   | CallbackQuery           | `callback_data`                | Fetch cart items; compute Rial totals;  |
|                  |                               |                         |                                | render cart summary + checkout button.  |
| Customer Cart    | `cart:add:<id>:<w>:<g>:<qty>` | CallbackQuery           | `pid, weight, grind, qty`      | Add/merge cart line item; toast alert.  |
| Customer Cart    | `cart:inc:<cart_id>`          | CallbackQuery           | `cart_id: int`                 | Increment quantity (max 20); update msg.|
| Customer Cart    | `cart:dec:<cart_id>`          | CallbackQuery           | `cart_id: int`                 | Decrement quantity (remove if 0).       |
| Customer Cart    | `cart:rem:<cart_id>`          | CallbackQuery           | `cart_id: int`                 | Delete cart line item; refresh cart.    |
| Customer Cart    | `cart:clear`                  | CallbackQuery           | `callback_data`                | Empty user's cart; render empty notice. |
| Customer Checkout| `cart:checkout`               | CallbackQuery           | `user_id`                      | Check stock; set state `EnteringName`.  |
| Customer Checkout| FSM: `EnteringName`           | Message (Text)          | `text: str` (First Name)       | Validate name (2-50 chars); ask Last.   |
| Customer Checkout| FSM: `EnteringLastName`       | Message (Text)          | `text: str` (Last Name)        | Validate name; ask Phone Number.        |
| Customer Checkout| FSM: `EnteringPhone`          | Message (Text)          | `text: str` (09xxxxxxxxx)      | Normalize digits; validate regex; ask.  |
| Customer Checkout| FSM: `EnteringPostal`         | Message (Text)          | `text: str` (10 digits)        | Normalize digits; validate postal code. |
| Customer Checkout| FSM: `EnteringAddress`        | Message (Text)          | `text: str` (min 10 chars)     | Validate address; set state `Review`.   |
| Customer Checkout| FSM: `ReviewOrder` -> confirm | CallbackQuery (`co:cnf`)| FSM data snapshot              | `commit_order()`: Atomic DB write,      |
|                  |                               |                         |                                | reserve stock; show payment method picker.|
| Customer Checkout| FSM: `ReviewOrder` -> edit    | CallbackQuery (`co:edt`)| `field_key: str`               | Transition to `Editing`; re-prompt field.|
| Payment: Choice  | `pay:mode:c2c:<order_id>`     | CallbackQuery           | `order_id: int`                | Show card info; state `AwaitingReceipt`.|
| Payment: Choice  | `pay:mode:native:<order_id>`  | CallbackQuery           | `order_id: int`                | Invoke `sendInvoice` via Bale API.      |
| Payment: C2C     | FSM: `AwaitingReceipt`        | Message (Photo)         | `photo: list[PhotoSize]`       | Check attempt limit (<=2); save receipt;|
|                  |                               |                         |                                | fan-out notify admins with photo + kb.   |
| Payment: Native  | `pre_checkout_query`          | PreCheckoutQuery Update | `id, payload, total_amount`    | Verify payload nonce, status `new`,     |
|                  |                               |                         |                                | stock availability; answer query <= 5s.  |
| Payment: Native  | `successful_payment`          | Message Update          | `charge_id, payload, total`    | Verify payload, invoke `inquireTrans`,  |
|                  |                               |                         |                                | transition `new` -> `paid`, sync ledger. |
| Admin Ingress    | `/admin` (private chat)       | Message (Command)       | `from_user.id in BALE_ADMINS`   | Check verified admin; render admin menu. |
| Admin Auth       | `BALE_ADMIN_IDS` allowlist   | Message/Callback         | `from_user.id: int`              | Explicit membership check; verify admin. |
| Admin CRUD       | `admin:prod:list`             | CallbackQuery           | `callback_data`                | Paginated list of products.              |
| Admin CRUD       | `admin:prod:add`              | CallbackQuery           | `callback_data`                | Start `ProductAdd` wizard FSM.           |
| Admin CRUD       | `admin:prod:edit:<id>:<field>`| CallbackQuery           | `pid: int, field: str`          | Set `ProductEdit` FSM state.             |
| Admin CRUD       | `admin:prod:toggle:<id>`      | CallbackQuery           | `pid: int`                      | Toggle `active` flag; refresh view.      |
| Admin C2C Review | `admin:c2c:app:<id>` (Stage 1)| CallbackQuery           | `order_id: int`                | Show "Confirm Approve?" keyboard.        |
| Admin C2C Review | `admin:c2c:app:c:<id>`(Stage 2| CallbackQuery           | `order_id: int`                | Atomic transition `paid`, sync all admins|
| Admin C2C Review | `admin:c2c:rej:<id>` (Stage 1)| CallbackQuery           | `order_id: int`                | Show "Confirm Reject?" keyboard.         |
| Admin C2C Review | `admin:c2c:rej:c:<id>`(Stage 2| CallbackQuery           | `order_id: int`                | Set FSM `RejectReason`; notify customer. |
| Admin Customer   | `admin:cust:search`           | CallbackQuery           | `callback_data`                | Set FSM `CustomerSearch.awaiting_query`. |
| Admin Export     | `admin:cust:export`           | CallbackQuery           | `callback_data`                | Stream openpyxl Excel via `sendDocument`.|
| Admin Order Mgmt | `admin:ord:status:<id>:<stat>`| CallbackQuery           | `order_id: int, status: str`   | Update status (`shipped`/`done`/`cancel`)|
| Media Download   | `getFile`                     | Bot API Method          | `file_id: str`                 | Download receipt from `tapi.bale.ai/file`|
| Health Probe     | `GET /health`                 | HTTP Internal Server    | None                           | JSON check: last update time, DB probe.  |
+------------------------------------------------------------------------------------------------------------------------------------------+
```

---

## 3. Data Models, Relationships & Invariant Contracts

The data model preserves the PostgreSQL schema from `event-coffee-bot-v2/app/db/models.py` while isolating the Bale user identifier space.

### 3.1 Entity Relationship Diagram

```
+------------------------------------+             +------------------------------------+
|               User                 |             |              Product               |
+------------------------------------+             +------------------------------------+
| PK  platform_user_id: BigInteger   |             | PK  id: Integer                    |
|     username: String(64) NULL      |             |     name: String(200)              |
|     display_name: String(128) NULL |             |     description: Text NULL         |
|     first_name: String(64) NULL    |             |     base_price_per_kg: Integer     |
|     last_name: String(64) NULL     |             |     price: Integer (Legacy snapshot|
|     phone: String(32) NULL         |             |     weight_variants: JSON          |
|     postal_code: String(16) NULL   |             |     package_markups: JSON          |
|     address: Text NULL             |             |     is_canonical: Boolean          |
|     created_at: DateTime(UTC)      |             |     stock_grams: Integer           |
+------------------------------------+             |     admin_held_grams: Integer      |
                 │ 1                               |     order_reserved_grams: Integer  |
                 │                                 |     sold_grams: Integer            |
                 ├─────────────────────────┐       |     grind_option: Boolean          |
                 │ 1                       │ 1     |     image_url: String(1024) NULL   |
                 ▼ N                       ▼ N     |     active: Boolean                |
+------------------------------------+     │       |     sort_order: Integer            |
|              CartItem              |     │       +------------------------------------+
+------------------------------------+     │                          │ 1
| PK  id: Integer                    |     │                          │
| FK  user_id: BigInteger            |     │                          │
| FK  product_id: Integer            ├─────┼──────────────────────────┤
|     weight: String(16) NULL        |     │                          │
|     weight_grams: Integer          |     │                          │
|     grind: String(16) NULL         |     │                          │
|     qty: Integer                   |     │                          │
+------------------------------------+     │                          │
                                           ▼ N                        ▼ N
                            +------------------------------------+   +------------------------------------+
                            |               Order                |   |             OrderItem              |
                            +------------------------------------+   +------------------------------------+
                            | PK  id: Integer                    |1─N| PK  id: Integer                    |
                            | FK  user_id: BigInteger            |   | FK  order_id: Integer (CASCADE)    |
                            |     status: String(24)             |   | FK  product_id: Integer NULL       |
                            |     total: Integer (Rial)          |   |     name: String(200)              |
                            |     allocated_grams: Integer       |   |     price: Integer                 |
                            |     tracking_note: Text NULL       |   |     unit_price: Integer            |
                            |     shipping: JSON                 |   |     markup_percent: Integer        |
                            |     created_at: DateTime(UTC)      |   |     weight: String(16) NULL        |
                            +------------------------------------+   |     weight_grams: Integer          |
                                       │ 1         │ 1               |     allocated_grams: Integer       |
                                       │           │                 |     grind: String(16) NULL         |
                                       ▼ N         ▼ N               |     qty: Integer                   |
+------------------------------------+   +------------------------------------+   +------------------------------------+
|           PaymentReceipt           |   |             OrderEvent             |   |       AdminReceiptDelivery         |
+------------------------------------+   +------------------------------------+   +------------------------------------+
| PK  id: Integer                    |   | PK  id: Integer                    |   | PK  id: Integer                    |
| FK  order_id: Integer (CASCADE)    |   | FK  order_id: Integer (CASCADE)    |   | FK  order_id: Integer (CASCADE)    |
|     file_id: Text                  |   |     event: String(32)              |   | FK  receipt_id: Integer NULL       |
|     unique_id: Text NULL           |   |     actor_type: String(16)         |   |     admin_id: BigInteger           |
|     submitted_at: DateTime(UTC)    |   |     actor_id: BigInteger           |   |     message_id: Integer            |
+------------------------------------+   |     delta_grams: Integer           |   +------------------------------------+
                                         |     note: Text NULL                |
                                         |     created_at: DateTime(UTC)      |
                                         +------------------------------------+
```

### 3.2 Invariant Constraints & Physical Ledger Math

#### 1. Identity Namespace Isolation:
- `User.platform_user_id` (BigInteger, Primary Key) maps directly to `message.from_user.id` on Bale.
- Telegram IDs are **never** injected into `platform_user_id`.

#### 2. 4-Column Inventory Ledger Invariants:
For every row in `products`, the database enforces check constraints:
$$\text{stock\_grams} = \text{admin\_held\_grams} + \text{sold\_grams} + \text{order\_reserved\_grams} + \text{available\_grams}$$

$$\text{stock\_grams} \ge 0, \quad \text{admin\_held\_grams} \ge 0, \quad \text{sold\_grams} \ge 0, \quad \text{order\_reserved\_grams} \ge 0, \quad \text{available\_grams} \ge 0$$

$$\text{admin\_held\_grams} + \text{sold\_grams} + \text{order\_reserved\_grams} \le \text{stock\_grams}$$

$$\text{physical\_on\_hand\_grams} = \text{stock\_grams} - \text{sold\_grams}$$

#### 3. Deterministic Rial Package Pricing:
Package price for variant $W$ grams with markup $M\%$ is computed with half-up rounding:
$$\text{unit\_price} = \left\lfloor \frac{\text{base\_price\_per\_kg} \times W \times (100 + M)}{1000 \times 100} + 0.5 \right\rfloor$$
$$\text{line\_total} = \text{unit\_price} \times \text{qty}$$

---

## 4. Payment Lifecycle State Machine & Safety Engine

```
+-----------------------------------------------------------------------------------------------------------------------------------+
|                                                 PAYMENT LIFECYCLE TRANSITION MATRIX                                               |
+-----------------------------------------------------------------------------------------------------------------------------------+
| Initial State     | Event / Action                | Target State        | Ledger Delta                     | Audit Event Record   |
|-------------------+-------------------------------+---------------------+----------------------------------+----------------------|
| [Cart Active]     | `commit_order()`              | `new`               | `reserved += G`, `avail -= G`    | `order_created`      |
| `new`             | Select Rail A (C2C)           | `new` (Awaiting C2C)| None                             | `payment_mode_c2c`   |
| `new`             | Select Rail B (Native)        | `new` (Inv Sent)    | None                             | `payment_mode_native`|
| `new`             | Customer uploads C2C Photo    | `new` (Receipt Sub) | None                             | `receipt_submitted`  |
| `new`             | Admin Approves C2C (Stage 2)  | `paid`              | `reserved -= G`, `sold += G`     | `paid` (C2C Approve) |
| `new`             | Admin Rejects C2C (attempts<2)| `payment_rejected`  | `reserved -= G`, `avail += G`    | `payment_rejected`   |
| `payment_rejected`| Customer Resubmits Photo (<=2)| `new` (Re-evaluate) | `reserved += G`, `avail -= G`    | `receipt_resubmitted`|
| `payment_rejected`| Customer Cancels / Max Exceed | `cancelled`         | None (Already released)          | `order_cancelled`    |
| `new`             | `pre_checkout_query` Received | `new` (Validating)  | None (Stock verified)            | `pre_checkout_ok`    |
| `new`             | `successful_payment` + Inquire| `paid`              | `reserved -= G`, `sold += G`     | `paid` (Bale Native) |
| `new`             | Gateway Timeout / Inquire Fail| `pending_verif`     | None (Hold stock)                | `inquiry_retry_queued|
| `pending_verif`   | Reconciler Confirms Paid      | `paid`              | `reserved -= G`, `sold += G`     | `reconciliation_paid`|
| `pending_verif`   | Reconciler Confirms Expired   | `cancelled`         | `reserved -= G`, `avail += G`    | `reconcil_cancelled` |
| `paid`            | Admin Marks Confirmed         | `confirmed`         | None                             | `status_confirmed`   |
| `confirmed`       | Admin Marks Shipped + Note    | `shipped`           | None                             | `status_shipped`     |
| `shipped`         | Admin Marks Done              | `done`              | None                             | `status_done`        |
| `new` / `paid`    | Any Disallowed Transition     | [REJECTED]          | Exception `BadTransition`        | `invalid_transition` |
+-----------------------------------------------------------------------------------------------------------------------------------+
```

### 4.1 Allowed vs. Disallowed Transitions
- **Strictly Allowed:**
  - `new` $\to$ `paid` (via Admin C2C approval OR Verified Native Payment)
  - `new` $\to$ `payment_rejected` (via Admin C2C rejection)
  - `payment_rejected` $\to$ `new` (via Valid Receipt Resubmission)
  - `payment_rejected` $\to$ `cancelled` (via Customer Cancel or Timeout)
  - `new` $\to$ `cancelled` (via Customer `/cancel` or Admin Cancel)
  - `paid` $\to$ `confirmed` $\to$ `shipped` $\to$ `done`
- **Disallowed Transitions (Enforced by `BadTransition` Exception):**
  - `paid` $\to$ `new` (Impossible to un-pay captured funds)
  - `paid` $\to$ `payment_rejected` (Cannot reject an already captured payment)
  - `cancelled` $\to$ `paid` (Cannot pay a cancelled order with released stock)
  - `done` $\to$ `new` / `shipped` / `cancelled` (Terminal state)

### 4.2 Exact Binding & Cryptographic Nonce
1. **Payload Structure:** `sendInvoice` `payload` parameter is formatted as:
   $$\text{payload} = \text{f"ord:\{order.id\}:\{secrets.token\_hex(8)\}"}$$
2. **Pre-Checkout Validation Binding:**
   - Match `payload.split(":")[1] == str(order.id)`.
   - Verify `update.pre_checkout_query.total_amount == order.total`.
   - Verify `update.pre_checkout_query.currency == "IRR"`.
   - If any condition fails, call `answerPreCheckoutQuery(ok=False, error_message=...)`.

### 4.3 Idempotency & Replay Prevention
1. **Charge ID Uniqueness:** A unique index is enforced on `order_events(event, note)` or dedicated table `order_payment_transactions(order_id, provider_charge_id)`.
2. **Duplicate Update Handling:** If a duplicate `successful_payment` arrives with an already-processed `provider_payment_charge_id`:
   - Return HTTP 200 OK / aiogram `True`.
   - Suppress redundant state transition and inventory ledger deduction.
   - Emit audit log `duplicate_payment_ignored`.

### 4.4 InquireTransaction Verification Contract
1. **Direct Verification Wire Request:**
   - `POST https://tapi.bale.ai/bot<TOKEN>/inquireTransaction`
   - Body: `{"charge_id": "<provider_payment_charge_id>"}`
2. **Verification Rules:**
   - Verify `response.ok == True`
   - Verify `response.result.status == "PAID"`
   - Verify `response.result.amount == order.total`
   - Verify `response.result.currency == "IRR"`
   - Extract and store `trace_no` in `Order.tracking_note` or `PaymentReceipt`.

---

## 5. Error Handling, Safe Failure & Gateway Deadlines

```
+-----------------------------------------------------------------------------------------------------------------------------------+
|                                                 ERROR HANDLING & RESILIENCE SPECIFICATION                                         |
+-----------------------------------------------------------------------------------------------------------------------------------+
| Error Condition               | Originating Layer       | Safe Immediate Behavior                 | System Recovery & Log Action  |
|-------------------------------+-------------------------+-----------------------------------------+-------------------------------|
| `answerPreCheckoutQuery`      | Bale Gateway Timeout    | Bot MUST respond within 5.0s ceiling.    | If timeout occurs, mark order |
| Deadline Exceeded (> 10s)     | Network Lag             | If DB check takes > 4s, abort and fail   | `pending_verif` and dispatch  |
|                               |                         | query safely (`ok=False`).              | background inquiry worker.    |
|-------------------------------+-------------------------+-----------------------------------------+-------------------------------|
| `inquireTransaction` Network  | HTTP 502 / 503 / 504 /  | Do NOT cancel order. Do NOT release     | Put order in `pending_verif`. |
| Failure or Connection Reset   | Timeout                 | stock. Keep in `pending_verif`.         | Retry inquiry with backoff    |
|                               |                         |                                         | (10s, 30s, 60s).              |
|-------------------------------+-------------------------+-----------------------------------------+-------------------------------|
| `inquireTransaction` Explicit | Gateway returns `FAILED`| Reject capture; transition order to     | Log security audit warning;   |
| Status Mismatch               | or amount != order.total| `payment_rejected`; release reserved.   | notify admin channel.         |
|-------------------------------+-------------------------+-----------------------------------------+-------------------------------|
| Concurrent Checkout Over-     | Customer Checkout Race  | `SELECT ... FOR UPDATE` row lock blocks | Second checkout receives      |
| allocation                    |                         | second transaction until first commits. | friendly `texts.OUT_OF_STOCK`.|
|-------------------------------+-------------------------+-----------------------------------------+-------------------------------|
| Receipt Upload Flood / Bad    | Malicious Customer      | Reject non-photo formats; enforce       | Reject with toast:            |
| Format                        | Payload                 | file size <= 10MB; max 2 attempts.      | "فقط تصویر فیش معتبر است".    |
|-------------------------------+-------------------------+-----------------------------------------+-------------------------------|
| Telegram API Server Down      | `tapi.bale.ai` Outage   | Exponential retry on `getUpdates` with   | Watchdog monitors latency;    |
|                               |                         | circuit breaker (1s to 30s).            | emits 503 after 300s outage.  |
|-------------------------------+-------------------------+-----------------------------------------+-------------------------------|
| Database Connection Loss      | PostgreSQL Container    | Session rollback; return generic error   | Health server fails probe;    |
|                               | Crash / Network Split   | message to user (`texts.DB_ERROR`).     | docker restarts container.    |
+-----------------------------------------------------------------------------------------------------------------------------------+
```

---

## 6. Test Strategy & Acceptance Criteria (No Executable Tests)

This test strategy defines formal acceptance test cases and criteria. In accordance with Phase 1 constraints, **no test code is authored**.

```
+-----------------------------------------------------------------------------------------------------------------------------------+
|                                                 ACCEPTANCE TEST MATRIX (SPECIFICATION)                                            |
+-----------------------------------------------------------------------------------------------------------------------------------+
| Test Case ID | Test Category         | Initial Preconditions                | Action / Injected Vector     | Mandatory Acceptance Criteria  |
|--------------+-----------------------+--------------------------------------+------------------------------+--------------------------------|
| TC-FORGE-01  | Forgery Attack        | Order #100 created (total: 5,000,000)| Attacker sends fake          | Pre-checkout rejected          |
|              | (Amount Mismatch)     | Rial, nonce `nonce_abc`).            | `pre_checkout_query` with    | (`ok=False`); order remains in |
|              |                       |                                      | amount: 1,000,000 Rial.      | `new`; 0 stock deducted.       |
|--------------+-----------------------+--------------------------------------+------------------------------+--------------------------------|
| TC-FORGE-02  | Forgery Attack        | Order #100 created (nonce `abc`).    | Attacker sends fake payload  | Pre-checkout rejected          |
|              | (Invalid Nonce)       |                                      | `ord:100:fake_nonce_xyz`.    | (`ok=False`); security event.  |
|--------------+-----------------------+--------------------------------------+------------------------------+--------------------------------|
| TC-REPLAY-01 | Replay Defense        | Order #100 successfully transitioned | Duplicate `successful_pay`   | Duplicate ignored; 200 OK; no  |
|              | (Duplicate Webhook)   | to `paid` with charge ID `CHG_111`.  | update arrives with `CHG_111`| double ledger deduction.       |
|--------------+-----------------------+--------------------------------------+------------------------------+--------------------------------|
| TC-RACE-01   | Concurrency Race      | Product P has exactly 250g available.| User A and User B tap        | User A succeeds (reserved);    |
|              | (Last Stock Unit)     | Both have 250g package in cart.      | "Confirm Order" at same ms.  | User B gets `InsufficientStock`|
|              |                       |                                      |                              | Available drops to 0, not -250.|
|--------------+-----------------------+--------------------------------------+------------------------------+--------------------------------|
| TC-C2C-01    | Receipt Limit Defense | Customer order #100 payment rejected | Customer attempts to upload  | 2nd upload accepted; 3rd       |
|              | (Max 2 Attempts)      | twice (2 receipts in DB).            | a 3rd receipt photo.         | blocked with `ReceiptLimitErr`.|
|--------------+-----------------------+--------------------------------------+------------------------------+--------------------------------|
| TC-SYNC-01   | Multi-Admin Sync      | Receipt delivered to Admin 1 (msg 10)| Admin 1 taps "Approve" and   | Admin 1 msg updated to badge;  |
|              | (Decision Committal)  | and Admin 2 (msg 20).                | confirms commit.             | Admin 2 msg edited to badge;   |
|              |                       |                                      |                              | Admin 2 buttons deactivated.   |
|--------------+-----------------------+--------------------------------------+------------------------------+--------------------------------|
| TC-AUTH-01   | Admin Allowlist       | Only explicitly configured Bale IDs | Unlisted user sends          | Access blocked; no enrollment  |
|              | (Unlisted ID Guard)   | can administer the store.           | `/admin` or `/start`.        | or promotion path exists.     |
|--------------+-----------------------+--------------------------------------+------------------------------+--------------------------------|
| TC-INQ-01    | Inquire Reconciliation| Native payment webhook delayed or    | Reconciler executes          | Status transitions to `paid`;  |
|              | (Unknown Response)    | dropped by network.                  | `inquireTransaction(CHG_123)`| ledger converts reserved->sold.|
+-----------------------------------------------------------------------------------------------------------------------------------+
```

---

## 7. Observability, Audit & Host Topology Requirements

### 7.1 Audit Logging Specifications
Every state-changing or security-critical action must insert an immutable row into `order_events` or `admin_audit_events`:
1. `order_created`: Order ID, user ID, total amount, reserved grams.
2. `receipt_submitted`: Order ID, file ID, timestamp, attempt number.
3. `receipt_approved` / `receipt_rejected`: Order ID, admin ID, decision note.
4. `pre_checkout_ok` / `pre_checkout_rejected`: Order ID, query ID, failure reason if any.
5. `paid`: Order ID, payment rail (`c2c` vs `bale_native`), provider charge ID, trace number.
6. `admin_access_verified`: Admin ID, IP/peer address, timestamp.

### 7.2 Internal Health Watchdog Engine
An internal HTTP health server operates on `127.0.0.1:8081/health`:
- **Metrics Collected:**
  - `last_update_timestamp`: Monotonically updated by `UpdateHeartbeatMiddleware`.
  - `db_probe_status`: Periodic `SELECT 1` async database ping (every 15s).
  - `unreconciled_orders_count`: Count of orders in `pending_verif` state.
- **Liveness Gate:** Returns HTTP 200 `{"status": "healthy"}` if `last_update` < 300s and DB probe is OK; returns HTTP 503 if unhealthy.

### 7.3 Encrypted GFS Backup Hardening
The deployment includes `backup.sh` running via host cron:
- **Format:** `pg_dump -Fc --no-owner --no-privileges`.
- **Encryption:** OpenSSL AES-256-CBC with PBKDF2 salt derivation.
- **Rotation Scheme:** 14 Daily + 8 Weekly (Sunday) + 6 Monthly (1st of month).
- **Sanitized Manifest:** Outputs secret-free JSON status report with SHA-256 digests.

---

## 8. Explicit Unknowns & Verification Gates

In accordance with Phase 1 directives, all items lacking definitive documentary proof are cataloged as explicit unknowns with mandatory verification gates:

```
+----+---------------------------------------------------+---------------------------------------------------+----------------------------------------------------+
| #  | Unknown Parameter / Behavior                      | Risk Description                                  | Mandatory Verification Gate (Phase 2 Preflight)    |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
| U1 | `inquireTransaction` Failure JSON Schemas         | Error payload structure for expired or cancelled  | Execute live inquiry against test sandbox token    |
|    |                                                   | payments is not fully detailed in docs.           | and record all response JSON fields.               |
|----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------|
| U2 | `sendInvoice` Behavior in Group / Channel Chats   | Store bot is private-only; group invoice          | Verify that bot middleware strictly rejects        |
|    |                                                   | handling might differ on Bale.                    | non-private chat updates at entry point.           |
|----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------|
| U3 | Bale Bot API Long-Polling Max Server Timeout      | Telegram supports 50s; Bale maximum keep-alive    | Test polling timeout with 30s ceiling; observe     |
|    |                                                   | polling duration is undocumented.                 | connection reset behavior.                         |
|----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------|
| U4 | Candidate Admin ID legacy candidate ID handling        | Legacy candidate IDs are not authorization sources.    | Verify explicit `BALE_ADMIN_IDS` membership    |
|    |                                                   |                                                    | before granting admin privileges.                  |
|----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------|
| U5 | Bale API File Upload Max Size via Bot API         | Telegram allows 50MB; Bale photo upload max size  | Validate receipt photo compression and test image  |
|    |                                                   | might be constrained to 10MB or 20MB.             | uploads up to 10MB.                                |
|----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------|
| U6 | Toast Notification Alert Support in Bale          | `answerCallbackQuery(show_alert=True)` modal popup| Test modal vs banner rendering on Bale mobile and  |
|    |                                                   | rendering differences on Bale mobile client.      | web clients during QA pass.                        |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
```

---
**End of Specification Document.**  
*Strict Discovery & Specification Phase Completed. No implementation code has been authored.*
