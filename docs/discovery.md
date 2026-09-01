# Discovery & Platform Compatibility Analysis: Bale Messenger Sibling

**Target Project:** Bale Coffee Bot (`event-coffee-bot-bale`)  
**Reference Project:** Telegram Event Coffee Bot v2 (`event-coffee-bot-v2` @ SHA `b6159d2d9216d821c0cfd2c34ae5b469ca99607d`)  
**Phase:** Phase 1 (Discovery & Architecture Design)  
**Status:** COMPLETE (Design & Discovery Only — NO IMPLEMENTATION)  
**Document Path:** `/opt/data/projects/event-coffee-bot-bale/docs/discovery.md`

---

## 1. Scope and "NO IMPLEMENTATION" Declaration

### 1.1 Scope Boundaries
This discovery document establishes the comprehensive architectural, protocol, and compatibility analysis required to build a private, isolated Bale messenger sibling of the accepted Telegram `event-coffee-bot-v2`. 

### 1.2 Strict Non-Execution Constraint
In accordance with the Phase 1 specification:
- **NO runtime code, business logic, routes, dependency manifests, configuration files, Docker orchestrations, database migrations, or test suites are implemented in this phase.**
- No modifications have been made to repository runtime assets.
- The environment configuration `/opt/data/coding/secure/bale-coffee/runtime.env` has not been accessed or modified, and no credentials, tokens, or private secrets appear in this document.
- All technical assertions, compatibility matrices, and protocol mappings are evidence-based, derived strictly from the inspected source files of `event-coffee-bot-v2`, the official Bale Bot API documentation (`/opt/data/bale-cosmetics-shop/shared/docs-bale-api.md`), the Bale Mini App constraint references (`/opt/data/bale-cosmetics-shop/shared/research/bale-miniapp-ux-constraints.md`), and the Bale client package inspection (`/opt/data/bale-cosmetics-shop/qa-workspace-secret/bale-package/`).

---

## 2. Framework Compatibility: aiogram 3.x on Bale API Server

### 2.1 Custom Base URL Compatibility Analysis
**Verdict: FULLY FEASIBLE with verified configuration mechanics.**

aiogram 3.x (`3.30.0+` as declared in `event-coffee-bot-v2/pyproject.toml:15`) natively supports custom API server endpoints through its `TelegramAPIServer` and `AiohttpSession` abstraction layers.

```python
# Conceptual architectural configuration (aiogram 3.x client session)
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer

bale_server = TelegramAPIServer(
    base="https://tapi.bale.ai/bot{token}/{method}",
    file="https://tapi.bale.ai/file/bot{token}/{path}",
    is_local=False,
)
session = AiohttpSession(api=bale_server)
bot = Bot(token=bale_bot_token, session=session)
```

#### Evidence in aiogram 3.x Architecture:
1. **Endpoint URL Construction**: In `aiogram.client.telegram.TelegramAPIServer`, endpoint templates are defined with `{token}`, `{method}`, and `{path}` placeholders:
   - `TelegramAPIServer.from_base(base="https://tapi.bale.ai")` generates:
     - `base = "https://tapi.bale.ai/bot{token}/{method}"`
     - `file = "https://tapi.bale.ai/file/bot{token}/{path}"`
2. **HTTP Dispatch Mechanics**: `aiogram.client.bot.Bot` dispatches API calls through `session.make_request(bot, method)`, translating Pydantic-based API request models directly into HTTP POST/GET requests with `application/json` or `multipart/form-data`.
3. **Bale API Protocol Alignment**: As documented in `/opt/data/bale-cosmetics-shop/shared/docs-bale-api.md:15-30`:
   - Endpoint: `https://tapi.bale.ai/bot<TOKEN>/METHOD_NAME`
   - File Endpoint: `https://tapi.bale.ai/file/bot<TOKEN>/<FILE_PATH>`
   - Supports both `POST` and `GET` HTTP verbs.
   - Accepts JSON bodies (`Content-Type: application/json`) and multipart form data for media uploads.
   - Case-insensitive method resolution (`sendMessage`, `sendmessage`, `SendMessage`).

### 2.2 Bot API vs WebSocket / Protobuf SDK Comparison
An inspection of the Bale ecosystem references reveals two distinct integration paths:
1. **Bale HTTP Bot API (`tapi.bale.ai`)**:
   - Telegram Bot API fork/clone over HTTPS.
   - Directly compatible with aiogram's `Dispatcher`, `Router`, `FSMContext`, middleware pipeline, and long-polling / webhook architectures.
   - Requires zero rewrite of router logic, filter mechanics, state handling, or service boundaries.
2. **Bale WebSocket / Protobuf Client (`qa-workspace-secret/bale-package/bale/`)**:
   - Custom binary RPC over WebSocket (`ai.bale.*`, `bale.messaging.v2.*`, protobuf schemas in `bale_pb2.py` and `bale_methods.py` with 607 distinct RPC methods).
   - Designed for user client simulation or specialized low-level messenger integrations.
   - Lacks standard Bot API abstractions (no native FSM, no standard update dispatcher, completely disparate message envelopes and entity schemas).

**Conclusion:** The HTTP Bot API (`tapi.bale.ai`) via aiogram 3.x custom `TelegramAPIServer` is the correct, robust, and maintainable architecture for `event-coffee-bot-bale`.

---

## 3. Protocol & API Parity: Telegram Bot API vs. Bale Bot API

### 3.1 Method Parity Matrix
Mapping all Telegram Bot API methods utilized in `event-coffee-bot-v2` (`app/bot.py`, `app/handlers/customer.py`, `app/handlers/manager.py`) against Bale Bot API capabilities:

| Method Name | Telegram (v2 Reference) | Bale Bot API (`docs-bale-api.md`) | Parity Status | Architectural Impact & Evidence |
| :--- | :--- | :--- | :--- | :--- |
| `getMe` | Used at startup / health check (`app/bot.py:75`) | Supported (`docs-bale-api.md:69`) | **Exact Parity** | Returns `User` object (`id`, `is_bot`, `first_name`, `username`). |
| `getUpdates` | Core polling mechanism (`app/bot.py:126`) | Supported (`docs-bale-api.md:150-186`) | **Exact Parity** | Supports `offset`, `limit` (1-100), `timeout`. Long-polling works identically. |
| `setWebhook` / `deleteWebhook` | Webhook lifecycle | Supported (`docs-bale-api.md:154-177`) | **Exact Parity** | Bale supports HTTPS webhooks on ports 443 and 88. |
| `sendMessage` | Primary text messaging (`app/handlers/customer.py:80`) | Supported (`docs-bale-api.md:70`) | **Exact Parity** | Supports `chat_id`, `text`, `parse_mode` (`HTML`), `reply_markup`. |
| `editMessageText` | Inline screen updates (`app/handlers/customer.py:145`) | Supported (`docs-bale-api.md:106`) | **Exact Parity** | Supports `chat_id`, `message_id`, `text`, `parse_mode`, `reply_markup`. |
| `editMessageReplyMarkup` | Keyboard updates (`app/edit_utils.py:45`) | Supported (`docs-bale-api.md:109`) | **Exact Parity** | Updates inline keyboard in-place. |
| `editMessageCaption` | Photo caption updates (`app/handlers/manager.py:530`) | Supported (`docs-bale-api.md:108`) | **Exact Parity** | Used for admin receipt review card updates. |
| `deleteMessage` | Cleanup / flow cancellation (`app/handlers/customer.py:115`) | Supported (`docs-bale-api.md:110`) | **Exact Parity** | Supports `chat_id`, `message_id`. |
| `sendPhoto` | Product cards & receipts (`app/handlers/customer.py:220`) | Supported (`docs-bale-api.md:74`) | **Exact Parity** | Supports `photo` (file_id or multipart upload), `caption`, `parse_mode`, `reply_markup`. |
| `sendDocument` | Excel export (`app/handlers/manager.py:440`) | Supported (`docs-bale-api.md:76`) | **Exact Parity** | Supports `document` (multipart stream), `caption`. |
| `answerCallbackQuery` | Acknowledging button clicks (`app/handlers/customer.py:126`) | Supported (`docs-bale-api.md:85`) | **Minor Divergence** | Supports `callback_query_id`, `text`, `show_alert`. Note: Bale toast rendering is plain text only (matches `event-coffee-bot-v2/app/texts.py` design). |
| `getFile` | Fetching receipt images (`app/handlers/customer.py:510`) | Supported (`docs-bale-api.md:84`) | **Exact Parity** | Returns `File` with `file_path`. Downloaded via `https://tapi.bale.ai/file/bot<token>/<file_path>`. |
| `sendInvoice` | Native payment invoice | Supported (`docs-bale-api.md:117`) | **Bale Native** | Detailed in Section 5. |
| `createInvoiceLink` | WebApp / direct payment URL | Supported (`docs-bale-api.md:126`) | **Bale Native** | Generates direct checkout URLs for native payments. |
| `answerPreCheckoutQuery` | Payment validation gateway | Supported (`docs-bale-api.md:124`) | **Bale Native** | Validates inventory and price before funds capture. |
| `inquireTransaction` | Post-payment inquiry | Supported (`docs-bale-api.md:125`) | **Bale Extension** | Bale-exclusive endpoint for verifying transaction state and bank reference. |

### 3.2 Update Types Parity

| Update Field | Telegram | Bale Bot API | Parity Status & Evidence |
| :--- | :--- | :--- | :--- |
| `update_id` | Integer ID | Integer ID | **Exact Parity** — Monotonically increasing (`docs-bale-api.md:131`). |
| `message` | Standard message payload | Standard message payload | **Exact Parity** — Includes `message_id`, `from`, `chat`, `date`, `text`, `photo`, `document`, `contact`, `successful_payment` (`docs-bale-api.md:132, 218-245`). |
| `edited_message` | Message edit | Supported | **Parity** — Handled if registered (`docs-bale-api.md:133`). |
| `callback_query` | Button interaction | Supported | **Exact Parity** — Includes `id`, `from`, `message`, `data`, `chat_instance` (`docs-bale-api.md:135, 395-402`). |
| `pre_checkout_query` | Native payment pre-check | Supported | **Exact Parity** — Dispatched on customer payment attempt (`docs-bale-api.md:141, 480-488`). |
| `inline_query` | Inline search | Supported | Not used in `event-coffee-bot-v2`. |
| `chosen_inline_result`| Inline selection | Supported | Not used in `event-coffee-bot-v2`. |
| `channel_post` | Channel messages | Supported | Not used in coffee bot storefront. |

### 3.3 Data Type & Markup Parity

1. **User Object (`User`)**:
   - Fields: `id` (int64), `is_bot` (bool), `first_name` (str), `last_name` (optional str), `username` (optional str) (`docs-bale-api.md:195-201`).
   - **Crucial Platform Difference:** Bale user IDs belong to the Bale ID namespace. A Telegram `tg_id` cannot be transferred or assumed. The column name in the database (`User.tg_id` in `app/db/models.py:27`) should be aliased or migrated conceptually to `platform_user_id` / `bale_user_id`.
2. **Chat Object (`Chat`)**:
   - Fields: `id` (int64), `type` (`private`, `group`, `channel`), `first_name`, `last_name`, `username`, `title` (`docs-bale-api.md:205-217`).
3. **InlineKeyboardMarkup & InlineKeyboardButton**:
   - Bale supports:
     - `text`: Label on the button (`docs-bale-api.md:382`).
     - `callback_data`: String payload (1-64 bytes) (`docs-bale-api.md:384`).
     - `url`: HTTP/HTTPS link (`docs-bale-api.md:383`).
     - `web_app`: `WebAppInfo(url=...)` for Mini Apps (`docs-bale-api.md:386`).
     - `copy_text`: `CopyTextButton(text=...)` (`docs-bale-api.md:415-419`, Bale extension for copying tracking codes/card numbers).
   - **Callback Data Limit:** Bale strictly enforces the standard 64-byte payload limit. The reference bot's namespace convention (`prefix:action:id`, e.g., `pd:1:250:1`, `cart:inc:4`, `admin:pay:app:12`) adheres strictly to ≤ 24 ASCII characters (`DECISIONS.md:51-55`), ensuring 100% compatibility.
4. **Formatting & Parse Modes**:
   - Bale Bot API supports `HTML` parse mode (`<b>`, `<i>`, `<code>`, `<pre>`, `<a>`) (`docs-bale-api.md:507-540`). Markdown and MarkdownV2 are also supported. The reference bot's HTML formatting (`app/texts.py`) is fully compatible.

---

## 4. Coffee Store & Admin Feature Feasibility Analysis

### 4.1 Feature Breakdown & Feasibility Assessment

| Domain / Subsystem | Feature | Telegram Reference (`event-coffee-bot-v2`) | Bale Feasibility | Platform Dependency & Architecture Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Customer Storefront** | `/start` Entry & Home Menu | `app/handlers/customer.py:73-82` | **Feasible** | Stateless inline keyboard; session state reset via `state.clear()`. |
| | `/help` & `/cancel` Commands | `app/handlers/customer.py:84-118` | **Feasible** | Text responses and FSM cancellation. |
| | Catalog Browsing & Pagination | `app/handlers/customer.py:120-176` | **Feasible** | In-place message edits (`editMessageText`) with product cards. |
| | Product Detail & Variant Selection | `app/handlers/customer.py:178-232` | **Feasible** | Dynamic package pricing, weight picker, grinder selection. |
| | Cart Management (`add`, `inc`, `dec`, `rem`, `clear`) | `app/handlers/customer.py:234-315` | **Feasible** | Backed by `app/services/cart.py`. Completely platform-agnostic service layer. |
| | 5-Step FSM Checkout Wizard | `app/handlers/customer.py:317-485` | **Feasible** | FSM memory accumulation (`name` → `last_name` → `phone` → `postal` → `address` → `review`). "Confirm-before-write" pattern (`DECISIONS.md:35-42`). |
| | Customer Validation Rules | `app/validation.py:251-291` | **Feasible** | Iranian phone (`09xxxxxxxxx`), 10-digit postal code, Persian digit normalization (`normalize_digits`). Fully portable stdlib logic. |
| | Order Tracking (`my:orders`, `my:detail:<id>`) | `app/handlers/customer.py:539-612` | **Feasible** | Status tracking, item snapshots, shipping addresses, audit timelines. |
| **Payment: Card-to-Card** | Photo Receipt Submission | `app/handlers/customer.py:487-537` | **Feasible** | Download photo via `bot.get_file()` / `bot.download_file()`. Dual attempt limit (max 2) enforced (`DECISIONS.md:43-50`). |
| | Admin Multi-Chat Delivery Sync | `app/services/purchase.py:36-74` | **Feasible** | Fan-out notification to all configured admins. Message IDs stored in `admin_receipt_deliveries` for synchronized status updates. |
| | Admin 2-Stage Approve / Reject | `app/handlers/manager.py:488-662` | **Feasible** | Initial button press → confirmation prompt → final commit. Transition to `paid` or `payment_rejected`. |
| **Payment: Native Bale** | Native Invoice Generation | *New for Bale* | **Feasible** | `sendInvoice` / `createInvoiceLink` using Iranian Rial (`IRR`). |
| | Pre-Checkout Validation | *New for Bale* | **Feasible** | `pre_checkout_query` routed to `answerPreCheckoutQuery` with stock check. |
| | Successful Payment Capture | *New for Bale* | **Feasible** | `successful_payment` payload consumption, transactional transition to `paid`. |
| | Server-Side Inquiry Verification | *New for Bale* | **Feasible** | Background/synchronous `inquireTransaction` call to eliminate client-side forgery. |
| **Admin Panel** | Admin Authentication & Guard | `app/handlers/manager.py:46-56` | **Feasible** | Filter checking user ID against `settings.bale_admin_ids`. Bootstrap verification required. |
| | Product Catalog CRUD | `app/handlers/manager.py:90-349` | **Feasible** | Product creation, editing (price, stock, weights, markups, reserve), active toggle, soft-delete. |
| | 4-Column Inventory Ledger | `app/db/models.py:52-87` | **Feasible** | `stock_grams = admin_held_grams + sold_grams + order_reserved_grams + available_grams`. DB check constraints + pessimistic locking (`with_for_update`). |
| | Customer Search & Detail View | `app/handlers/manager.py:351-419` | **Feasible** | SQL ilike query across name, phone, username, and ID. |
| | Customer Excel Report Export | `app/handlers/manager.py:421-460` | **Feasible** | In-memory `openpyxl` generation streamed via `BufferedInputFile` to `sendDocument`. |
| | Order Status & Tracking Note Update | `app/handlers/manager.py:664-754` | **Feasible** | Status transition (`confirmed`, `shipped`, `done`, `cancelled`) + optional delivery tracking note pushed to customer. |

### 4.2 Architectural Layering & Isolation
As established in `event-coffee-bot-v2/ARCHITECTURE.md:15-30`, the business domain is strictly separated from the presentation layer:
$$\text{Bale Client} \longrightarrow \text{aiogram Router} \longrightarrow \text{FSM Context} \longrightarrow \text{Service Layer} \longrightarrow \text{SQLAlchemy Repositories} \longrightarrow \text{PostgreSQL 16}$$

- **100% Reusable Platform-Agnostic Modules:**
  - `app/db/models.py`: Database schema, relationships, indexes, ledger constraints.
  - `app/services/checkout.py`: Atomic checkout transaction, stock reservation, contact upsert.
  - `app/services/cart.py`: Cart calculations, line items, package availability.
  - `app/services/catalog.py`: Catalog queries, category filters, product detail retrieval.
  - `app/services/accounts.py`: User profile and address book management.
  - `app/services/products.py`: Admin product management and ledger math.
  - `app/validation.py`: Pure input normalization, currency math, package price rounding.
- **Platform-Adapted Modules:**
  - `app/config.py`: Adapt environment keys (`BALE_BOT_TOKEN`, `BALE_ADMIN_IDS`, `BALE_PAYMENT_PROVIDER_TOKEN`).
  - `app/bot.py`: Custom `TelegramAPIServer` base URL pointing to `https://tapi.bale.ai/bot{token}/{method}`.
  - `app/handlers/payment.py` (New): Native Bale payment routers (`sendInvoice`, `pre_checkout_query`, `successful_payment`, `inquireTransaction`).

---

## 5. Bale Payment Systems & Dual-Mode Architecture

### 5.1 Dual-Mode Payment Strategy
To maximize customer flexibility and resilience, the bot provides two payment rails:
1. **Manual Card-to-Card (Receipt Upload)**:
   - Preserves the proven workflow from `event-coffee-bot-v2` (`app/handlers/customer.py:487-537`, `app/services/purchase.py:15-74`).
   - Customer is given bank card details (`CARD_NUMBER`, `CARD_HOLDER`).
   - Customer uploads photo receipt (max 2 attempts).
   - Admins receive notification with receipt photo and 2-stage approve/reject keyboard.
   - On approval: transitions `new` $\to$ `paid`, converts `order_reserved_grams` $\to$ `sold_grams`.
   - On rejection: customer is notified with reason, allowed 1 resubmission or cancellation.
2. **Bale Native Payment (Invoices & Direct Settlement)**:
   - Uses Bale's integrated payment gateway protocol (`docs-bale-api.md:117-126`).
   - Instant automated confirmation without manual admin receipt verification.
   - Eliminates fake receipt risks and manual human review delays.

```
+---------------------------------------------------------------------------------------------------+
|                                  BALE PAYMENT LIFECYCLE FLOW                                      |
+---------------------------------------------------------------------------------------------------+
                                                  |
                                                  v
                                     +--------------------------+
                                     | Customer Confirms Order  |
                                     |   (Order Created: new)   |
                                     +--------------------------+
                                                  |
                        +-------------------------+-------------------------+
                        |                                                   |
                        v                                                   v
           [Option A: Card-to-Card]                             [Option B: Bale Native Pay]
                        |                                                   |
                        v                                                   v
          +---------------------------+                        +--------------------------+
          | Show Card Info & Total    |                        | Execute `sendInvoice`    |
          | State: AwaitReceipt       |                        | Currency: IRR            |
          +---------------------------+                        +--------------------------+
                        |                                                   |
                        v                                                   v
          +---------------------------+                        +--------------------------+
          | Customer Uploads Photo    |                        | User Clicks "Pay"        |
          | Attempt Counter (max 2)   |                        | Bale Sends Pre-Checkout  |
          +---------------------------+                        +--------------------------+
                        |                                                   |
                        v                                                   v
          +---------------------------+                        +--------------------------+
          | Admin 2-Stage Review      |                        | `pre_checkout_query`     |
          | Sync Multi-Admin Messages |                        | Service Verifies Stock   |
          +---------------------------+                        +--------------------------+
                        |                                                   |
            +-----------+-----------+                                       v
            |                       |                          +--------------------------+
            v                       v                          | `answerPreCheckoutQuery` |
     [Admin Approves]        [Admin Rejects]                   | (ok=True / ok=False)     |
            |                       |                          +--------------------------+
            |                       v                                       |
            |         +---------------------------+                         v
            |         | Order: payment_rejected   |            +--------------------------+
            |         | Allow Resubmit / Cancel   |            | User Completes Payment   |
            |         +---------------------------+            | `successful_payment` Msg |
            |                                                  +--------------------------+
            |                                                               |
            |                                                               v
            |                                                  +--------------------------+
            |                                                  | `inquireTransaction`     |
            |                                                  | Verify Amount & Trace ID |
            |                                                  +--------------------------+
            |                                                               |
            +-------------------------------+-------------------------------+
                                            |
                                            v
                             +-----------------------------+
                             | Order Status: `paid`        |
                             | Ledger: reserved -> sold    |
                             | Notify Admins for Shipping  |
                             | Send Customer Invoice/Badge |
                             +-----------------------------+
```

### 5.2 Bale Native Payment API Specification

#### 1. `sendInvoice` Parameters & Schema (`docs-bale-api.md:117, 467-479`)
```json
{
  "chat_id": 12345678,
  "title": "سفارش قهوه #1042",
  "description": "پرداخت سفارش قهوه تخصصی EVENT",
  "payload": "order:1042:nonce_9f8a3c",
  "provider_token": "<BALE_PAYMENT_PROVIDER_TOKEN>",
  "currency": "IRR",
  "prices": [
    {
      "label": "جمع کل اقلام",
      "amount": 4500000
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
*Key Requirements:*
- `currency`: Must be `"IRR"` (Iranian Rial). Matches `event-coffee-bot-v2` integer Rial convention (`DECISIONS.md:29-33`).
- `payload`: Internal tracking string containing `order_id` and an unguessable cryptographic nonce to prevent replay attacks and invoice collisions.
- `prices`: Array of `LabeledPrice(label=str, amount=int)`. Amount is integer Rial.

#### 2. `createInvoiceLink` Method (`docs-bale-api.md:126`)
Allows generating direct payment URLs (`https://ble.ir/...`) suitable for deep-linking or WebApp integration, taking identical parameters to `sendInvoice` excluding `chat_id`.

#### 3. `pre_checkout_query` & `answerPreCheckoutQuery` (`docs-bale-api.md:124, 480-488`)
When the user taps "Pay" in Bale, Bale sends a `pre_checkout_query` update before debiting user funds.
- **Handler Responsibility:**
  1. Parse `payload` to identify `order_id`.
  2. Perform atomic database verification:
     - Verify order status is `new`.
     - Verify inventory is still reserved for this order.
     - Verify total amount matches exactly: `query.total_amount == order.total_amount`.
  3. Respond within timeout (< 10 seconds):
     - On Success: `bot.answer_pre_checkout_query(pre_checkout_query_id=query.id, ok=True)`
     - On Failure: `bot.answer_pre_checkout_query(pre_checkout_query_id=query.id, ok=False, error_message="موجودی این سفارش منقضی شده است یا قیمت تغییر یافته است.")`

#### 4. `successful_payment` Message Handling (`docs-bale-api.md:245, 489-498`)
Upon successful charge, Bale delivers a `Message` containing the `successful_payment` field:
- Fields: `currency`, `total_amount`, `invoice_payload`, `telegram_payment_charge_id` / `provider_payment_charge_id`.
- **State Transition:** Transitions order to `paid`, logs audit event `OrderEvent('paid', note='Bale Native Payment')`, converts `order_reserved_grams` to `sold_grams`.

#### 5. `inquireTransaction` Verification Method (`docs-bale-api.md:125`, `bale-docs-payment-section.txt:19-36`)
Bale provides a dedicated, platform-exclusive endpoint to verify transaction authenticity independently of incoming webhook payloads:
- **Endpoint:** `POST https://tapi.bale.ai/bot<TOKEN>/inquireTransaction`
- **Payload:** `{"charge_id": "<provider_payment_charge_id>"}` or `{"payment_token": "<token>"}`
- **Response:**
  ```json
  {
    "ok": true,
    "result": {
      "status": "PAID",
      "amount": 4500000,
      "currency": "IRR",
      "trace_no": "987654321",
      "reference_id": "REF-11223344",
      "paid_at": 1725184800
    }
  }
  ```
- **Reconciliation Rule:** Before marking high-value orders as `paid`, the service queries `inquireTransaction` to verify status `PAID`, exact amount match, and records `trace_no` in `Order.payment_receipts`.

### 5.3 Payment Safety & Anti-Fraud Rules
1. **Idempotency & Replay Defense:**
   - Every invoice payload contains a unique UUID `order:<id>:<nonce>`.
   - The database enforces a `UNIQUE` constraint on `(order_id, payment_charge_id)`.
   - Any duplicate `successful_payment` update is acknowledged without duplicate inventory deduction or state corruption.
2. **Pessimistic Inventory Locking:**
   - Inventory verification and order state transitions utilize `SELECT ... FOR UPDATE` on `Product` rows (`app/services/checkout.py:110`).
   - Check constraints in PostgreSQL (`app/db/models.py:52-87`) guarantee:
     $$\text{stock\_grams} = \text{admin\_held\_grams} + \text{sold\_grams} + \text{order\_reserved\_grams} + \text{available\_grams}$$
     $$\text{available\_grams} \ge 0, \quad \text{order\_reserved\_grams} \ge 0$$
3. **Sandbox & Test Mode Safety:**
   - Development and testing strictly utilize Bale test payment provider tokens (`TEST:...`) to ensure NO real financial transactions occur.

---

## 6. Admin Identity & Bootstrap Verification Protocol

### 6.1 The Admin ID Discrepancy Risk
In `event-coffee-bot-v2/app/config.py:38`, admin authentication relies on `telegram_admin_ids: list[int]`.
- **Critical Risk:** Telegram user IDs and Bale user IDs operate in completely disjoint integer spaces. A Telegram ID (e.g., `100481234`) does NOT map to the same individual on Bale.
- **Candidate Bale Admin ID:** `12345678` (Status: `FOUND_UNVERIFIED`, extracted from Roojan live runtime metadata).

### 6.2 Bootstrap Verification Procedure
To prevent unauthorized administrative access upon deployment:
1. The bot shall NOT grant admin privileges based solely on hardcoded or unverified env values.
2. **Bootstrap Authorization Flow:**
   - When a user matching the candidate ID `12345678` sends `/start`, the bot issues a security verification challenge or records a `BOOTSTRAP_DISCOVERED` audit log.
   - Once verified, the ID is promoted in configuration to `BALE_ADMIN_IDS`.
   - Any access attempt by non-allowlisted users to `/admin` returns `texts.ERROR_NOT_ADMIN` ("⛔ خطا: شما دسترسی مدیریت ندارید.").

---

## 7. Infrastructure, Runtime & Security Architecture

### 7.1 Containerization & Topology
Matching `DECISIONS.md:62-68`:
- **Docker Policy:** Standalone `docker run` on an isolated user bridge network (no compose plugin required).
- **Execution User:** Non-root execution (`appuser:10001`, `nobody:nogroup`).
- **Database Isolation:** PostgreSQL 16 Alpine bound to host port `15439` (isolated port) or private container network only.
- **Network Ingress:**
  - Long Polling Mode: Outbound HTTPS to `https://tapi.bale.ai` (no inbound ports required).
  - Health Watchdog: Internal HTTP server on `127.0.0.1:8080/health` (`app/bot.py:34-60`).

### 7.2 Backup & Disaster Recovery Hardening
Reusing the validated backup infrastructure (`backup.sh:1-445`):
- **Atomic PostgreSQL Dump:** `pg_dump -Fc` custom-format dump with `pg_restore --list` structural validation.
- **Symmetric Encryption:** OpenSSL AES-256-CBC with PBKDF2 salt derivation (`openssl enc -aes-256-cbc -pbkdf2`).
- **Grandfather-Father-Son Retention:** 14 daily, 8 weekly (Sunday), 6 monthly (1st of month) archives.
- **Status Manifest:** Secret-free JSON manifest containing SHA256 checksums, byte counts, and image digests.

---

## 8. Explicit Unknowns & Verification Gates

In strict accordance with Phase 1 directives, all ambiguities are cataloged as explicit unknowns with concrete empirical verification gates:

```
+----+---------------------------------------------------+---------------------------------------------------+----------------------------------------------------+
| #  | Unknown Parameter / Behavior                      | Risk Description                                  | Verification Gate (Phase 2 Preflight)              |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
| U1 | `inquireTransaction` Exact Error Response Codes   | Failure schemas for expired / cancelled inquiries | Execute live inquiry against test sandbox token    |
|    |                                                   | are not fully detailed in docs.                   | and record all response status strings.            |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
| U2 | `sendInvoice` Behavior in Channel / Group Context | Store bot is private-only; group invoice          | Verify that bot rejects non-private /start and     |
|    |                                                   | handling might differ on Bale.                    | invoice requests at router middleware level.       |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
| U3 | Bale Bot API Long-Polling Timeout Limit           | Telegram allows timeout up to 50s; Bale max       | Configure polling timeout to 30s; observe HTTP      |
|    |                                                   | polling connection timeout may differ.            | keep-alive behavior on `getUpdates`.               |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
| U4 | Candidate Admin ID `12345678` Authenticity        | Unverified placeholder in legacy metadata.        | Require authorized manual `/start` bootstrap       |
|    |                                                   |                                                    | handshake before granting admin panel access.      |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
| U5 | Bale API File Upload Max Size via Bot API         | Telegram allows 50MB; Bale photo upload max size  | Validate receipt photo compression and test image  |
|    |                                                   | might be constrained (e.g. 10MB or 20MB).         | uploads up to 10MB.                                |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
```

---

## 9. Comprehensive Decision Matrix

| Architectural Area | Option Selected | Alternatives Rejected | Justification & Evidence |
| :--- | :--- | :--- | :--- |
| **Bot Framework** | **aiogram 3.x with custom `TelegramAPIServer`** | 1. Custom WebSocket client (`bale-package`)<br>2. Telethon / Pyrogram forks<br>3. aiogram-dialog | aiogram 3.x natively supports base URL override (`https://tapi.bale.ai/bot{token}/{method}`). Allows 100% reuse of domain services, FSM logic, keyboards, validation, and filters without protocol rewrites. |
| **State Management** | **aiogram MemoryStorage FSM** | 1. Redis FSM<br>2. SQL-backed state machine | Single-instance container deployment. MemoryStorage is lightweight and matches `event-coffee-bot-v2` architecture. "Confirm-before-write" ensures zero database residue during abandoned checkouts. |
| **Payment Strategy** | **Dual-Mode (Card-to-Card + Bale Native Invoice)** | 1. Card-to-card only<br>2. Native payment only | Maximum customer checkout conversion. Card-to-card provides fallback when gateway is unavailable; Native invoice provides automated instant settlement. |
| **Inventory Accounting** | **4-Column Pessimistic Ledger with DB Constraints** | 1. Single `stock` integer column<br>2. Application-only validation | `stock_grams = admin_held + sold + order_reserved + available`. DB check constraints prevent negative inventory or over-allocation under concurrent checkouts. |
| **Currency Representation** | **Plain Integer Rial (IRR)** | 1. Float / Decimal Toman<br>2. String currency | Prevents rounding errors and currency conversion ambiguity. Both Iranian banking gateways and Bale invoices operate natively in Rial. |
| **Admin Allowlist** | **Hard Environment Allowlist with Bootstrap Verification** | 1. Database-managed roles<br>2. Open registration | Eliminates privilege escalation vulnerabilities. Enforces strict boundary verification for Bale ID space. |
| **Deployment Topology** | **Isolated Docker Container + Local PostgreSQL 16** | 1. Docker Compose swarm<br>2. Shared multi-tenant database | Standalone `docker run` scripts maintain strict host isolation, reproducible environments, and zero dependency on compose plugins (`DECISIONS.md:62-68`). |

---

## 10. Phase 2 Implementation Prerequisites Checklist

Before executing Phase 2 implementation, the following structural prerequisites must be satisfied:

- [ ] **Repository Isolation:** Clean target directory structure initialized at `/opt/data/projects/event-coffee-bot-bale/` with matching `.gitignore` and structure.
- [ ] **Dependency Declaration:** `pyproject.toml` prepared targeting Python 3.12+, `aiogram >= 3.30.0`, `pydantic-settings >= 2.10.0`, `sqlalchemy[asyncio] >= 2.0.0`, `asyncpg >= 0.30.0`, `openpyxl >= 3.1.0`.
- [ ] **Configuration Model:** `BaleSettings` specification adapting `BALE_BOT_TOKEN`, `BALE_ADMIN_IDS`, `BALE_PAYMENT_PROVIDER_TOKEN`, `CARD_NUMBER`, `CARD_HOLDER`, `DATABASE_URL`.
- [ ] **Database Schema Alignment:** Models defined in `app/db/models.py` with `platform_user_id` / `bale_user_id` indexing and 4-column inventory ledger check constraints.
- [ ] **Service Layer Porting:** Unaltered transfer of `checkout.py`, `cart.py`, `catalog.py`, `accounts.py`, `products.py`, and `validation.py`.
- [ ] **Payment Subsystem Module:** Implementation of `app/services/bale_payment.py` handling `sendInvoice`, `answerPreCheckoutQuery`, `successful_payment`, and `inquireTransaction`.
- [ ] **Admin Sync Engine:** Porting multi-admin receipt delivery message synchronization from `app/services/purchase.py`.
- [ ] **Testing Suite:** In-memory SQLite integration tests covering 100% of checkout state transitions, ledger math, payment idempotency, and input validation without requiring live Bale connections.

---
**End of Discovery Document.**  
*Strict Discovery Phase Completed. No implementation code has been authored.*
