# Bale Bot Payment API Specification & Integration Design

**Target System:** Bale Coffee Bot (`event-coffee-bot-bale`)  
**Reference System:** Telegram Event Coffee Bot v2 (`event-coffee-bot-v2` @ Git SHA `b6159d2d9216d821c0cfd2c34ae5b469ca99607d`)  
**Phase:** Phase 1 (Discovery & Architecture Design)  
**Status:** SPECIFICATION & DESIGN ONLY — STRICTLY NO IMPLEMENTATION  
**Document Path:** `/opt/data/projects/event-coffee-bot-bale/docs/payment-api.md`  

---

## 1. Scope and "NO IMPLEMENTATION" Declaration

### 1.1 Strict Non-Execution & Documentation Boundary
In strict accordance with the Phase 1 directives:
- **NO runtime code, executable scripts, database migrations, Dockerfiles, docker-compose configurations, dependencies (`pyproject.toml` / `requirements.txt`), routes, or test suites are implemented in this repository.**
- This document serves exclusively as an **authoritative, evidence-based technical specification and architectural contract** for the Bale payment subsystem.
- No environment credentials, live bot tokens, or private payment provider tokens from `/opt/data/coding/secure/bale-coffee/runtime.env` have been read, logged, or included.
- All technical specifications, schemas, parameters, and protocol behaviors are grounded strictly in verifiable evidence from:
  1. Bale Official Bot API Documentation (`/opt/data/bale-cosmetics-shop/shared/docs-bale-api.md:117-126, 155-164, 227-260`)
  2. Bale API Payment Section Scraped Evidence (`/opt/data/bale-cosmetics-shop/shared/evidence/backend-quality/bale-docs-payment-section.txt:1-43`)
  3. Bale Mini App UX & Payment Constraints (`/opt/data/bale-cosmetics-shop/shared/research/bale-miniapp-ux-constraints.md:114-159`)
  4. Bale Client Protobuf & RPC Package (`/opt/data/bale-cosmetics-shop/qa-workspace-secret/bale-package/`)
  5. Telegram Reference Source Code (`/opt/data/projects/event-coffee-bot-v2/app/services/checkout.py`, `purchase.py`, `app/handlers/customer.py`, `manager.py`, `app/db/models.py`, `DECISIONS.md`, and `ARCHITECTURE.md`).

---

## 2. Bale Payment Architecture & Dual-Mode Overview

The coffee bot operates a **Dual-Mode Payment Architecture** to accommodate customer payment preferences in the Iranian banking ecosystem:
1. **Rail A: Manual Card-to-Card Transfer (C2C):** Customer transfers funds via Shetab banking card, uploads a photo receipt (max 2 attempts), and admins review the receipt via a 2-stage approval/rejection interface with multi-admin delivery synchronization.
2. **Rail B: Bale Native Payment Gateway:** Automated settlement utilizing Bale's Bot Payment API (`sendInvoice`, `createInvoiceLink`, `pre_checkout_query`, `successful_payment`, and `inquireTransaction`).

```
+---------------------------------------------------------------------------------------------------+
|                                  DUAL-MODE PAYMENT TOPOLOGY & FLOW                                |
+---------------------------------------------------------------------------------------------------+
                                                  │
                                                  ▼
                                     +--------------------------+
                                     | Customer Confirms Order  |
                                     |   (Order Created: new)   |
                                     |  Reserved Stock in Grams |
                                     +--------------------------+
                                                  │
                        ┌─────────────────────────┴─────────────────────────┐
                        │                                                   │
                        ▼                                                   ▼
           [Rail A: Card-to-Card Transfer]                     [Rail B: Bale Native Payment]
                        │                                                   │
                        ▼                                                   ▼
          +---------------------------+                        +--------------------------+
          | Show Bank Card & Amount   |                        | Execute `sendInvoice`    |
          | FSM: AwaitingReceipt      |                        | Currency: IRR            |
          | Photo Upload (Max 2 tries)|                        | Nonce: `ord:<id>:<uuid>` |
          +---------------------------+                        +--------------------------+
                        │                                                   │
                        ▼                                                   ▼
          +---------------------------+                        +--------------------------+
          | Multi-Admin Review Sync   |                        | Customer Taps "Pay"      |
          | - Admin Approves (Stage 2)|                        | Inbound `pre_checkout`   |
          | - Admin Rejects -> Resub  |                        +--------------------------+
          +---------------------------+                                     │
                        │                                                   ▼
                        │                                      +--------------------------+
                        │                                      | `answerPreCheckoutQuery` |
                        │                                      | - Verify Stock & Amount  |
                        │                                      | - Respond ok=True / False|
                        │                                      +--------------------------+
                        │                                                   │
                        │                                                   ▼
                        │                                      +--------------------------+
                        │                                      | Customer Completes Pay   |
                        │                                      | `successful_payment` Msg |
                        │                                      +--------------------------+
                        │                                                   │
                        │                                                   ▼
                        │                                      +--------------------------+
                        │                                      | `inquireTransaction` Call|
                        │                                      | - Verify Status == PAID  |
                        │                                      | - Match Amount & Trace   |
                        │                                      +--------------------------+
                        │                                                   │
                        └─────────────────────┬─────────────────────────────┘
                                              │
                                              ▼
                               +-----------------------------+
                               | Order Status: `paid`        |
                               | Stock: reserved -> sold     |
                               | Admin Shipping Notification |
                               | Customer Invoice Receipt    |
                               +-----------------------------+
```

---

## 3. Bale Invoice API: `sendInvoice` & `createInvoiceLink`

### 3.1 Endpoint & Protocol Specifications
- **`sendInvoice` Endpoint:** `POST https://tapi.bale.ai/bot<TOKEN>/sendInvoice`
- **`createInvoiceLink` Endpoint:** `POST https://tapi.bale.ai/bot<TOKEN>/createInvoiceLink`
- **Transport & Headers:** HTTPS, `Content-Type: application/json; charset=utf-8`
- **Client Implementation:** Dispatched via aiogram 3.x `TelegramAPIServer` (`base="https://tapi.bale.ai/bot{token}/{method}"`).

### 3.2 Parameter Specification Matrix

| Parameter | Type | Required? | Default / Constraints | Evidence & Architectural Function |
| :--- | :--- | :--- | :--- | :--- |
| `chat_id` | Integer | **Yes** (only `sendInvoice`) | 64-bit signed integer | Bale user ID or chat ID to receive the invoice (`docs-bale-api.md:119, 195-205`). Omitted in `createInvoiceLink`. |
| `title` | String | **Yes** | 1–32 characters | Invoice header, e.g., `"سفارش قهوه تخصصی EVENT #1042"` (`bale-miniapp-ux-constraints.md:144`). |
| `description` | String | **Yes** | 1–255 characters | Summary of order items and weights (`bale-miniapp-ux-constraints.md:145`). |
| `payload` | String | **Yes** | 1–128 bytes | Internal tracking token. Must bind `order_id` + cryptographic nonce: `f"ord:{order.id}:{secrets.token_hex(8)}"`. |
| `provider_token` | String | **Yes** | Non-empty string | Merchant payment token issued by Bale / banking provider (`bale-miniapp-ux-constraints.md:120, 147`). |
| `currency` | String | **Yes** | `"IRR"` | Iranian Rial currency code. Three-letter ISO 4217 code (`bale-docs-payment-section.txt:9`, `bale-miniapp-ux-constraints.md:117`). |
| `prices` | Array of `LabeledPrice` | **Yes** | Min 1 item | List of price components. Each object has `{"label": str, "amount": int}` (`docs-bale-api.md:121`). |
| `photo_url` | String | Optional | Valid HTTP/HTTPS URL | Product/order preview image URL (`bale-miniapp-ux-constraints.md:151`). |
| `photo_size` | Integer | Optional | Bytes | Photo file size in bytes. |
| `photo_width` | Integer | Optional | Pixels | Photo display width. |
| `photo_height` | Integer | Optional | Pixels | Photo display height. |
| `need_name` | Boolean | Optional | `false` | We collect customer name via 5-step FSM checkout before invoice generation. |
| `need_phone_number`| Boolean | Optional | `false` | Collected and validated via FSM (`app/validation.py:251-267`). |
| `need_email` | Boolean | Optional | `false` | Email not required for physical coffee delivery. |
| `need_shipping_address`| Boolean | Optional | `false` | Shipping address is persisted during checkout wizard (`app/services/checkout.py:72`). |
| `is_flexible` | Boolean | Optional | `false` | `false` for fixed total price. |
| `start_parameter` | String | Optional | 1–64 bytes | Deep-linking parameter for bot start. |
| `provider_data` | String | Optional | JSON string | Arbitrary extra data passed to payment provider (`bale-miniapp-ux-constraints.md:150`). |

### 3.3 Currency, Precision & Amount Math
- **Currency Invariant:** `currency = "IRR"` (Iranian Rial).
- **Unit Precision:** Plain integer Rial. Float or fractional values are **strictly forbidden** to prevent rounding truncation errors (`DECISIONS.md:29-33`).
- **Package Price Calculation (Rial):**
  Derived from base price per kilogram with half-up integer rounding:
  $$\text{unit\_price} = \left\lfloor \frac{\text{base\_price\_per\_kg} \times \text{weight\_grams} \times (100 + \text{markup\_percent})}{1000 \times 100} + 0.5 \right\rfloor$$
  $$\text{order\_total\_irr} = \sum (\text{unit\_price}_i \times \text{qty}_i)$$

### 3.4 Wire Request Example: `sendInvoice`
```json
{
  "chat_id": 12345678,
  "title": "سفارش قهوه #1042",
  "description": "بسته ۲۵۰ گرمی دان اسپرسو بلند + ۱ کیلوگرم دان کلمبیا",
  "payload": "ord:1042:a7b8c9d0e1f23456",
  "provider_token": "TEST:BALE_PROVIDER_SECRET",
  "currency": "IRR",
  "prices": [
    {
      "label": "جمع اقلام سفارش",
      "amount": 4750000
    }
  ],
  "photo_url": "https://cdn.domain.com/static/coffee-order-1042.jpg",
  "need_name": false,
  "need_phone_number": false,
  "need_email": false,
  "need_shipping_address": false,
  "is_flexible": false
}
```

### 3.5 Documented vs. Unknown Invoice Behaviors
- **Documented:**
  - `sendInvoice` returns a `Message` object containing the `Invoice` sub-object (`docs-bale-api.md:257`).
  - `createInvoiceLink` returns a direct URL string (`https://ble.ir/...`) (`docs-bale-api.md:120, 126`).
  - `prices` amounts must match the integer sum of order items.
- **Explicit Unknowns (Empirical Verification Required in Phase 2/3):**
  - **[UNKNOWN]** Invoice expiration TTL: Whether Bale automatically expires unpaid invoices after a fixed interval (e.g. 15, 30, or 60 minutes) or retains them indefinitely until paid/cancelled.
  - **[UNKNOWN]** Maximum allowable value for `prices[].amount`: Whether Bale enforces a per-transaction Shetab limit (e.g. 500,000,000 IRR) at the API validation layer.
  - **[UNKNOWN]** Group / Channel invoice behavior: While the coffee bot operates strictly in private chats, the behavior of `sendInvoice` if dispatched to a group chat is undocumented.

---

## 4. Pre-Checkout Verification: `pre_checkout_query` & `answerPreCheckoutQuery`

### 4.1 Inbound `pre_checkout_query` Update Object
When a customer clicks the "Pay" button on a Bale invoice, the Bale payment server delivers an `Update` containing `pre_checkout_query` before capturing funds (`docs-bale-api.md:141, 163`).

```json
{
  "update_id": 98765432,
  "pre_checkout_query": {
    "id": "pcq_live_0192837465",
    "from": {
      "id": 12345678,
      "is_bot": false,
      "first_name": "Ali",
      "username": "ali_coffee"
    },
    "currency": "IRR",
    "total_amount": 4750000,
    "invoice_payload": "ord:1042:a7b8c9d0e1f23456"
  }
}
```

#### Field Specification (`docs-bale-api.md:123, 163`, `bale-docs-payment-section.txt:15-17`):
- `id` (String): Unique pre-checkout transaction query identifier. **Crucial:** In Bale wallet payments, this ID is the unique transaction identifier (`bale-docs-payment-section.txt:12, 16, 38`).
- `from` (`User`): User attempting the payment (`id`, `first_name`, `username`).
- `currency` (String): Must equal `"IRR"`.
- `total_amount` (Integer): Total payment amount in Rial.
- `invoice_payload` (String): The exact payload originally bound in `sendInvoice`.

### 4.2 Pre-Checkout Validation Contract
Upon receiving `pre_checkout_query`, the bot backend executes a strict atomic database validation pipeline:
1. **Payload Extraction & Nonce Match:**
   - Parse `invoice_payload`: tokens = `payload.split(":")`.
   - Verify prefix is `"ord"`, extract `order_id = int(tokens[1])`, extract `nonce = tokens[2]`.
2. **Order Existence & State Check:**
   - Query `Order` where `id == order_id` with pessimistic lock (`SELECT ... FOR UPDATE`).
   - Verify order status is `new` (or `awaiting_payment`). If status is already `paid`, `cancelled`, or `payment_rejected`, reject.
3. **Exact Amount & Currency Match:**
   - Verify `pre_checkout_query.total_amount == order.total`.
   - Verify `pre_checkout_query.currency == "IRR"`.
4. **Inventory Reservation Verification:**
   - Query `Product` rows for all items in `order.items`.
   - Verify that reserved stock is intact: `Product.order_reserved_grams >= item.allocated_grams`.
5. **Customer Identity Match:**
   - Verify `pre_checkout_query.from.id == order.user_id`.

### 4.3 Outbound `answerPreCheckoutQuery` Specification
- **Endpoint:** `POST https://tapi.bale.ai/bot<TOKEN>/answerPreCheckoutQuery`
- **Parameters (`docs-bale-api.md:122`):**
  - `pre_checkout_query_id` (String, Required): The `id` from the inbound query.
  - `ok` (Boolean, Required): `true` if transaction is approved; `false` if rejected.
  - `error_message` (String, Optional): Human-readable error message in Persian displayed to the user if `ok == false` (max 255 chars).

#### Wire Payloads:
- **Approval Payload:**
  ```json
  {
    "pre_checkout_query_id": "pcq_live_0192837465",
    "ok": true
  }
  ```
- **Rejection Payload (e.g. Stock Expired / Mismatch):**
  ```json
  {
    "pre_checkout_query_id": "pcq_live_0192837465",
    "ok": false,
    "error_message": "متأسفانه موجودی این سفارش منقضی شده یا قیمت تغییر یافته است."
  }
  ```

### 4.4 Deadlines & Timeout Rules
- **Documented Rule:** Receiving `pre_checkout_query` does **NOT** finalize the payment; it only authorizes Bale to proceed with debiting funds (`bale-docs-payment-section.txt:17`).
- **Processing Deadline:** The bot MUST answer `pre_checkout_query` promptly. Standard Telegram Bot API timeout is 10 seconds.
- **[UNKNOWN] Bale-Specific Timeout Ceiling:** The exact timeout threshold enforced by Bale before failing the user's payment screen is not explicitly defined in docs. **Design Guard:** The backend must execute the database check within a strict **3.0-second internal timeout**. If the database query exceeds 3.0s, the handler automatically returns `ok=false` to prevent hanging the customer's payment UI.

---

## 5. Payment Capture: `successful_payment` Message Handling

### 5.1 Inbound `SuccessfulPayment` Schema
When payment is captured by Bale, the bot receives a standard `Message` update where `message.successful_payment` is populated (`docs-bale-api.md:245, 258`, `bale-docs-payment-section.txt:8-14`).

```json
{
  "update_id": 98765433,
  "message": {
    "message_id": 6120,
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
    "date": 1725184850,
    "successful_payment": {
      "currency": "IRR",
      "total_amount": 4750000,
      "invoice_payload": "ord:1042:a7b8c9d0e1f23456",
      "telegram_payment_charge_id": "pcq_live_0192837465",
      "provider_payment_charge_id": "BALE_TRC_9988776655"
    }
  }
}
```

### 5.2 Field Semantics & Distinction Matrix
Based on official scraped documentation (`bale-docs-payment-section.txt:8-14, 38-42`):

| Field Name | Type | Persian Description in Official Docs | Architectural Semantics & Usage |
| :--- | :--- | :--- | :--- |
| `currency` | String | `واحد قیمت. ریال (IRR)` | Must be `"IRR"`. |
| `total_amount` | Integer | `قیمت کل` | Total amount charged in integer Rial. |
| `invoice_payload` | String | `اطلاعات صورتحساب که در متد sendInvoice ارسال شده است.` | Bound order token (`ord:<id>:<nonce>`). |
| `telegram_payment_charge_id` | String | `شناسه یکتای پرداخت. در پرداخت‌های کیف‌پولی معادل فیلد id در PreCheckoutQuery است.` | **Primary Unique Transaction ID.** This is the exact identifier used for `inquireTransaction(transaction_id=...)`. |
| `provider_payment_charge_id` | String | `شماره پیگیری تراکنش در صورتی که پرداخت از طریق کیف پول بله بوده باشد.` | **Gateway Bank Trace Number** (شماره پیگیری). Used for accounting records and customer receipts. |

### 5.3 Server-Side State Transition & Inventory Conversion
Upon receiving `successful_payment`:
1. Parse `invoice_payload` and verify order status.
2. In a single atomic database transaction:
   - Transition `Order.status`: `new` $\to$ `paid`.
   - Record `OrderEvent(event='paid', actor_type='bale_native', note='Bale Native Payment Confirmed')`.
   - Update 4-column inventory ledger:
     $$\text{order\_reserved\_grams} \leftarrow \text{order\_reserved\_grams} - \Delta \text{grams}$$
     $$\text{sold\_grams} \leftarrow \text{sold\_grams} + \Delta \text{grams}$$
     $$\text{available\_grams} \leftarrow \text{available\_grams} \quad (\text{remains unchanged})$$
3. Invoke `inquireTransaction` for post-settlement verification (Section 6).
4. Send customer payment confirmation badge and detailed receipt.
5. Notify verified administrators with order fulfillment details.

---

## 6. Transaction Inquiry Extension: `inquireTransaction`

### 6.1 Platform Extension Overview
- **Origin:** Bale-exclusive Bot API extension. Does **NOT** exist in standard Telegram Bot API (`docs-bale-api.md:125`, `bale-docs-payment-section.txt:19-25`).
- **Purpose:** Allows the bot backend to query the authoritative status, exact amount, and settlement details of a specific transaction directly from Bale servers.
- **Client Transport:** Must be invoked via direct HTTP POST request (or custom aiogram client method).

### 6.2 Request Wire Contract
- **HTTP Endpoint:** `POST https://tapi.bale.ai/bot<TOKEN>/inquireTransaction`
- **Headers:** `Content-Type: application/json; charset=utf-8`
- **Parameters (`bale-docs-payment-section.txt:22-25`):**
  - `transaction_id` (String, Required): The unique transaction ID. As proven in `bale-docs-payment-section.txt:38-41`, this corresponds to `SuccessfulPayment.telegram_payment_charge_id` (or `PreCheckoutQuery.id`).

```json
{
  "transaction_id": "pcq_live_0192837465"
}
```

### 6.3 Response Wire Contract: `Transaction` Object
As documented verbatim in `bale-docs-payment-section.txt:26-36`:

```json
{
  "ok": true,
  "result": {
    "id": "pcq_live_0192837465",
    "status": "paid",
    "userID": 12345678,
    "amount": 4750000,
    "createdAt": 1725184850
  }
}
```

#### Field Definition Table:

| Field Name | Type | Description | Allowed Values / Range |
| :--- | :--- | :--- | :--- |
| `id` | String | Unique transaction identifier | Matches input `transaction_id`. |
| `status` | String | Current transaction processing stage | - `pending`: Transaction is processing.<br>- `paid`: Transaction successfully completed.<br>- `failed`: Transaction failed / bank error.<br>- `rejected`: Rejected by bot or customer. |
| `userID` | Integer | Bale user ID of payer | 64-bit signed integer. |
| `amount` | Integer | Total transaction amount | Plain integer in Rial (`IRR`). |
| `createdAt` | Integer | Creation timestamp | Unix epoch seconds. |

### 6.4 Strictly Proven Facts vs. Explicit Unknowns for `inquireTransaction`

#### Grounded Facts (Source-Backed):
1. **Method Name:** `inquireTransaction` (`docs-bale-api.md:125`, `bale-docs-payment-section.txt:19`).
2. **Mandatory Parameter:** `transaction_id` (String) (`bale-docs-payment-section.txt:23`).
3. **Transaction ID Source:** `SuccessfulPayment.telegram_payment_charge_id` == `PreCheckoutQuery.id` (`bale-docs-payment-section.txt:38-41`).
4. **Status Values:** `pending`, `paid`, `failed`, `rejected` (`bale-docs-payment-section.txt:28-32`).
5. **Amount Unit:** Plain integer Rial matching `order.total` (`bale-docs-payment-section.txt:34, 42`).

#### Explicit Unknowns (Empirical Preflight Gates Required):
- **[UNKNOWN] HTTP Error Codes & Error Response Schemas:**
  The documentation does not detail the exact JSON payload returned when `transaction_id` is invalid, expired, or not found (e.g. whether it returns HTTP 400/404 with `{"ok": false, "error_code": 404, "description": "Transaction not found"}`).
- **[UNKNOWN] Rate Limiting on `inquireTransaction`:**
  Whether Bale limits inquiry calls to a specific rate (e.g. 5 requests per second per bot).
- **[UNKNOWN] Additional Provider Fields:**
  Whether `Transaction` in live runtime includes optional extra fields such as `trace_no`, `reference_id`, or `card_pan_mask`.

---

## 7. Verification, Reconciliation & Safe Failure Architecture

```
+---------------------------------------------------------------------------------------------------+
|                                  PAYMENT RECONCILIATION WORKFLOW                                  |
+---------------------------------------------------------------------------------------------------+
                                                  │
                                                  ▼
                                 +----------------------------------+
                                 | `successful_payment` Received   |
                                 +----------------------------------+
                                                  │
                                                  ▼
                                 +----------------------------------+
                                 | Attempt `inquireTransaction`     |
                                 | (Timeout: 5.0s, Max 3 Retries)   |
                                 +----------------------------------+
                                                  │
                        ┌─────────────────────────┴─────────────────────────┐
                        │                                                   │
                        ▼                                                   ▼
            [Inquiry Returns status='paid']                   [Inquiry Network Timeout / 5xx]
            [Amount Matches order.total]                                    │
                        │                                                   ▼
                        │                                     +---------------------------+
                        │                                     | Set Order Status:         |
                        │                                     | `pending_verif`           |
                        │                                     | Stock remains RESERVED    |
                        │                                     | Enqueue Reconciler Job    |
                        │                                     +---------------------------+
                        │                                                   │
                        │                                                   ▼
                        │                                     +---------------------------+
                        │                                     | Background Reconciler     |
                        │                                     | Sweeps every 60s          |
                        │                                     | Exponential backoff       |
                        │                                     +---------------------------+
                        │                                                   │
                        │                               ┌───────────────────┴───────────────────┐
                        │                               │                                       │
                        │                               ▼                                       ▼
                        │                   [Reconciler Confirms Paid]            [Reconciler Confirms Failed]
                        │                               │                         [Or Timeout > 30 Mins]
                        │                               │                                       │
                        ▼                               ▼                                       ▼
         +-----------------------------+ +-----------------------------+          +---------------------------+
         | Order Status: `paid`        | | Order Status: `paid`        |          | Order Status: `cancelled` |
         | Stock: reserved -> sold     | | Stock: reserved -> sold     |          | Stock: reserved -> avail  |
         | Complete Order Fulfillment  | | Complete Order Fulfillment  |          | Log Reconciliation Alert  |
         +-----------------------------+ +-----------------------------+          +---------------------------+
```

### 7.1 Immediate Verification vs. Graceful Degradation
1. **Happy Path:** When `successful_payment` arrives, the handler calls `inquireTransaction`. If status is `paid` and amount matches, order transitions to `paid` immediately.
2. **Gateway Failure / Network Partition:** If `inquireTransaction` encounters an HTTP 502/503/504 or network timeout:
   - **DO NOT cancel the order.**
   - **DO NOT release reserved inventory.**
   - Mark order status as `pending_verif` (or record `OrderEvent('inquiry_retry_queued')`).
   - The customer is notified: `"پرداخت شما در حال استعلام و تأیید نهایی است..."`

### 7.2 Background Reconciliation Engine (`_inquiry_sweep`)
A background periodic worker inspects unverified orders:
- **Sweep Cadence:** Executes every 60 seconds.
- **Query Filter:** `SELECT * FROM orders WHERE status = 'pending_verif' AND created_at >= NOW() - INTERVAL '30 minutes'`.
- **Retry Schedule:** Exponential backoff per order: 10s, 30s, 60s, 120s, 300s.
- **Terminal Actions:**
  - If inquiry succeeds (`status == 'paid'`): Transition `pending_verif` $\to$ `paid`, convert inventory `reserved` $\to$ `sold`, notify customer and admin.
  - If inquiry confirms failure (`status in ('failed', 'rejected')`): Transition `pending_verif` $\to$ `payment_rejected`, release reserved inventory back to `available_grams`.
  - If unverified after 30 minutes: Mark `cancelled`, release inventory, emit high-priority admin alert.

---

## 8. Payment Safety, Concurrency & Anti-Fraud Engine

### 8.1 The Six Mandatory Payment Safety Guarantees

```
+-------------------------------------------------------------------------------------------------------------------+
|                                    SIX CRITICAL PAYMENT SAFETY GUARANTEES                                         |
+-------------------------------------------------------------------------------------------------------------------+
| # | Safety Requirement            | Architectural Mechanism & Concrete Implementation                             |
|---+-------------------------------+-------------------------------------------------------------------------------|
| 1 | Exact Binding                 | - Payload binds `order_id` + random cryptographic nonce: `ord:<id>:<uuid>`    |
|   | (Amount, Currency, Order)     | - Pre-checkout verifies `query.total_amount == order.total` (Integer Rial).   |
|   |                               | - Currency strictly enforced as `"IRR"`.                                     |
|---+-------------------------------+-------------------------------------------------------------------------------|
| 2 | Transactional Inventory       | - On checkout commit: `order_reserved_grams += G`, `available_grams -= G`.    |
|   | Consumption                   | - On payment capture: `order_reserved_grams -= G`, `sold_grams += G`.         |
|   |                               | - On rejection/cancel: `order_reserved_grams -= G`, `available_grams += G`.  |
|   |                               | - DB Check Constraint: `admin_held + sold + reserved + available = stock`.   |
|---+-------------------------------+-------------------------------------------------------------------------------|
| 3 | Idempotency & Replay Defense  | - DB Unique constraint on `(order_id, payment_charge_id)`.                    |
|   |                               | - Duplicate `successful_payment` updates return 200 OK without double-burn.   |
|   |                               | - State machine rejects transition if order status != `new` / `pending_verif`.|
|---+-------------------------------+-------------------------------------------------------------------------------|
| 4 | Concurrency & Row Locking     | - Pessimistic locking: `SELECT ... FOR UPDATE` on `Order` and `Product` rows. |
|   |                               | - Products locked in sorted ID order to prevent database deadlocks.           |
|   |                               | - Per-user FSM lock (`_USER_CHECKOUT_LOCKS`) prevents double-tap checkout.    |
|---+-------------------------------+-------------------------------------------------------------------------------|
| 5 | Timeout, Unknown State &      | - If inquiry times out, order enters `pending_verif` without dropping stock.  |
|   | Automated Reconciliation      | - Background worker sweeps unverified transactions with exponential backoff.  |
|   |                               | - Automatic stock release only upon confirmed cancellation / 30m timeout.     |
|---+-------------------------------+-------------------------------------------------------------------------------|
| 6 | Test Sandbox Isolation        | - Development strictly uses Bale Test Provider Token (`TEST:...`).            |
|   |                               | - Synthetic Shetab test card profiles; zero live financial routing.          |
+-------------------------------------------------------------------------------------------------------------------+
```

### 8.2 Card-to-Card (C2C) vs. Native Gateway Distinction

| Dimension | Rail A: Card-to-Card (Manual C2C) | Rail B: Bale Native Payment Gateway |
| :--- | :--- | :--- |
| **Trigger Method** | Customer selects "کارت به کارت" (`pay:mode:c2c:<id>`) | Customer selects "پرداخت آنلاین بله" (`pay:mode:native:<id>`) |
| **Proof of Payment** | Photo image uploaded by user (`photo` message) | Webhook `successful_payment` + `inquireTransaction` |
| **Submission Limits** | Strictly max 2 attempts per order (`MAX_RECEIPTS_PER_ORDER = 2`) | Single invoice lifecycle with pre-checkout validation |
| **Approval Mechanism**| Manual 2-stage review by verified human admin | Automated server-side inquiry and ledger conversion |
| **Multi-Admin Sync** | Sync engine edits all admin delivery cards to status badges | Single notification sent to admins for shipping/prep |
| **Rejection Handling**| Admin inputs rejection reason; user resubmits or cancels | Gateway rejects during pre-checkout or bank PIN failure |

---

## 9. API Capability & Protocol Mapping Matrix

| Feature / API Method | Origin / Support | Telegram Equivalent | Bale Status & Protocol Notes |
| :--- | :--- | :--- | :--- |
| `sendInvoice` | Bale Bot API (`docs-bale-api.md:119`) | `sendInvoice` | **Supported (Bale Native).** Currency must be `"IRR"`. Plain integer Rial. |
| `createInvoiceLink` | Bale Bot API (`docs-bale-api.md:120`) | `createInvoiceLink` | **Supported (Bale Native).** Generates deep-link checkout URL. |
| `answerPreCheckoutQuery`| Bale Bot API (`docs-bale-api.md:122`) | `answerPreCheckoutQuery`| **Supported (Bale Native).** Stock & amount validation gateway. |
| `pre_checkout_query` | Bale Bot API Update (`docs-bale-api.md:141`)| `pre_checkout_query` | **Supported (Bale Native).** Pre-debit transaction check. |
| `successful_payment` | Bale Bot API Message (`docs-bale-api.md:245`)| `successful_payment` | **Supported (Bale Native).** Contains `telegram_payment_charge_id`. |
| `inquireTransaction` | Bale Custom Extension (`docs-bale-api.md:125`)| **None** (Bale Only) | **Bale-Specific Extension.** Queried via direct HTTP client with `transaction_id`. |
| `Transaction` Object | Bale Custom Schema (`bale-docs-payment-section.txt:26`)| **None** (Bale Only) | **Bale-Specific Schema.** Returns `status` (`pending`/`paid`/`failed`/`rejected`). |
| `refundStarPayment` | Telegram Stars Only | `refundStarPayment` | **Unsupported on Bale.** (Not applicable to Rial banking). |
| `shipping_query` | Telegram Shipping API | `shipping_query` | **Not Used.** Shipping address collected during 5-step FSM checkout. |

---

## 10. Verification Gates & Acceptance Test Cases

In accordance with Phase 1 directives, the following acceptance criteria define the validation suite for Phase 2/3 implementation. **No executable test code is authored in this phase.**

```
+-----------------------------------------------------------------------------------------------------------------------------------+
|                                            PAYMENT SUBSYSTEM ACCEPTANCE TEST MATRIX                                               |
+-----------------------------------------------------------------------------------------------------------------------------------+
| Test ID     | Category              | Injected Scenario / Action          | Expected System Response & Acceptance Criterion       |
|-------------+-----------------------+-------------------------------------+-------------------------------------------------------|
| TC-PAY-01   | Invoice Generation    | Customer confirms order #100        | `sendInvoice` called with `currency="IRR"`,           |
|             | (Exact Amount Binding)| (Total: 4,500,000 Rial).            | `prices=[{"label": "جمع کل", "amount": 4500000}]`,   |
|             |                       |                                     | and payload `ord:100:<nonce>`.                        |
|-------------+-----------------------+-------------------------------------+-------------------------------------------------------|
| TC-PAY-02   | Forgery Attack        | Inbound `pre_checkout_query` with   | Backend validates amount mismatch; calls              |
|             | (Amount Tampering)    | `total_amount = 1000000` (Order=4.5M| `answerPreCheckoutQuery(ok=False, error_message=...)`.|
|             |                       |                                     | Order remains in `new`; zero stock deducted.          |
|-------------+-----------------------+-------------------------------------+-------------------------------------------------------|
| TC-PAY-03   | Forgery Attack        | Inbound `pre_checkout_query` with   | Nonce verification fails; backend rejects query with  |
|             | (Invalid Nonce)       | forged payload `ord:100:fake_nonce`.| `ok=False`; logs security alert `forged_invoice_nonce`.|
|-------------+-----------------------+-------------------------------------+-------------------------------------------------------|
| TC-PAY-04   | Stock Depletion Race  | Order #100 reserved last 250g. Admin| Pre-checkout checks stock availability; returns       |
|             | (Pre-Checkout Check)  | held stock before user taps Pay.    | `ok=False, error_message="موجودی به اتمام رسید"`.     |
|-------------+-----------------------+-------------------------------------+-------------------------------------------------------|
| TC-PAY-05   | Idempotency & Replay  | Duplicate `successful_payment` msg  | First message transitions `new` -> `paid`; duplicate  |
|             | (Duplicate Webhook)   | arrives with same `charge_id`.      | is swallowed idempotently; zero duplicate stock burn. |
|-------------+-----------------------+-------------------------------------+-------------------------------------------------------|
| TC-PAY-06   | Inquiry Verification  | `successful_payment` arrives;       | `inquireTransaction(transaction_id)` called; status   |
|             | (Settlement Check)    | backend invokes inquiry.            | confirmed `paid`; order transitions `paid`;           |
|             |                       |                                     | ledger converts `order_reserved` -> `sold_grams`.     |
|-------------+-----------------------+-------------------------------------+-------------------------------------------------------|
| TC-PAY-07   | Inquiry Timeout &     | `inquireTransaction` returns HTTP   | Order transitions to `pending_verif`; stock remains   |
|             | Safe Failure          | 504 Gateway Timeout.                | reserved; background reconciler queues order retry.   |
|-------------+-----------------------+-------------------------------------+-------------------------------------------------------|
| TC-PAY-08   | Reconciler Expiration | Order in `pending_verif` remains    | Reconciler marks order `cancelled`; stock released    |
|             | (30-Minute Timeout)   | unverified after 30 minutes.        | `reserved` -> `available_grams`; admin alert emitted. |
|-------------+-----------------------+-------------------------------------+-------------------------------------------------------|
| TC-C2C-01   | C2C Receipt Limit     | Customer attempts to upload a 3rd   | Upload blocked with toast `texts.RECEIPT_LIMIT_ERR`;  |
|             | (Max 2 Attempts)      | photo for order with 2 rejections.  | count strictly capped at `MAX_RECEIPTS_PER_ORDER = 2`.|
|-------------+-----------------------+-------------------------------------+-------------------------------------------------------|
| TC-SYNC-01  | Multi-Admin C2C Sync  | Admin 1 approves C2C receipt.       | Admin 1 card shows approval badge; Admin 2 card       |
|             | (Card Committal)      |                                     | automatically updates to remove action buttons.       |
+-----------------------------------------------------------------------------------------------------------------------------------+
```

---

## 11. Empirical Unknowns & Mandatory Preflight Verification Gates

The following items are cataloged as explicit unknowns to be empirically validated during Phase 2/3 preflight:

```
+----+---------------------------------------------------+---------------------------------------------------+----------------------------------------------------+
| #  | Unknown Parameter / Behavior                      | Risk Description                                  | Empirical Verification Gate (Phase 2 Preflight)    |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
| U1 | `inquireTransaction` Error Status Schemas         | JSON error structure for non-existent or expired  | Dispatch test inquiry with fictitious charge ID to |
|    |                                                   | transactions is not detailed in official docs.    | sandbox endpoint; record response HTTP code & JSON.|
|----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------|
| U2 | `sendInvoice` Lifetime & Auto-Expiration          | Whether Bale automatically expires unpaid invoices| Send sandbox invoice; measure if Bale UI allows    |
|    |                                                   | after N minutes.                                  | payment after 30, 60, and 120 minutes.             |
|----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------|
| U3 | `answerPreCheckoutQuery` Timeout Threshold        | Server-side timeout ceiling before Bale fails pay.| Benchmark pre-checkout response delays (1s to 10s) |
|    |                                                   |                                                    | in sandbox environment to determine exact ceiling. |
|----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------|
| U4 | Maximum Transaction Amount Limit (Shetab)         | Per-transaction Shetab limit at API layer.        | Test `sendInvoice` with amounts exceeding          |
|    |                                                   |                                                    | 100,000,000 IRR in sandbox.                        |
+----+---------------------------------------------------+----------------------------------------------------+----------------------------------------------------+
```

---
**End of Payment API Specification Document.**  
*Strict Discovery & Payment API Design Phase Completed. Strictly No Implementation Code Authored.*
