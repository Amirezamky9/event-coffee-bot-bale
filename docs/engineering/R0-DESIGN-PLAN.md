# R0 Design Plan: EVENT Coffee Telegram Store (v2)

**Document ID:** `R0-DESIGN-PLAN`
**Status:** FROZEN BASELINE
**Freeze Date:** 2026-08-30
**Decision Record:** User-decision timeout default applied: preserve `MemoryStorage` (no Redis); preserve `initdb`/`Base.metadata.create_all`/raw SQL migration (no Alembic). Architecture frozen for incremental execution.
**Target Platform:** Telegram Bot (aiogram 3.30, Python 3.12)
**Target Market & Locale:** Iran (fa-IR, Rial currency, Iranian phone/postal standards)

---

## 1. Product Summary & Vision

EVENT Coffee Telegram Store (`event-coffee-bot-v2`) is a specialized Telegram bot designed to deliver a streamlined coffee e-commerce experience for the Iranian market. The platform supports product catalog browsing, customizable grind and weight selection, persistent cart management, multi-step shipping data collection with instant editing, manual card-to-card payment receipt moderation, and order tracking.

---

## 2. Customer Purchase Journey

### 2.1 Catalog Browsing & Variant Selection
1. **Entry:** Customer triggers `/start` or taps the main menu button (`menu:catalog`).
2. **Catalog View:** Product cards are displayed with 5 items per page (`keyboards.py:40`). Only active products (`Product.active == True`) are visible.
3. **Product Detail (`pd:<id>`):**
   - Renders product title, description, baseline price, and grind availability.
   - Dynamic weight selector: 1 to 6 weight buttons rendered in chunks of width 3 per row (e.g. 4 weights render as 3 in Row 1 + 1 in Row 2; 5 weights as 3 + 2).
   - Grind option toggle: `دانه (آسیاب‌نشده)` or `آسیاب‌شده` (when grind is supported).
   - Quantity adjustment stepper: `[➖] [qty] [➕]`.
4. **Cart Addition:** `cart:add:<id>:<weight>:<grind>:<qty>` adds or updates the item in the customer's cart.

### 2.2 Cart Management
1. **Cart View (`menu:cart`):** Displays itemized list of selected items (name, weight, grind, unit price, quantity, row total) and order grand total.
2. **Line Controls:**
   - Incremental bump `[➕]` (`cart:inc:<id>`) and decrement `[➖]` (`cart:dec:<id>`). Decrementing below 1 removes the row.
   - Delete line `[🗑]` (`cart:rem:<id>`).
3. **Cart Persistence:** Items are persisted in the database (`CartItem` table) with unique constraint `(user_id, product_id, weight, grind)`.

### 2.3 Checkout Wizard & In-Place Editing
1. **Initiation (`cart:checkout`):** FSM collects shipping details sequentially:
   - `first_name`: Customer first name (2–50 chars, no control chars).
   - `last_name`: Customer last name (2–50 chars).
   - `phone`: Iranian mobile number (`09xxxxxxxxx`, normalized from Persian/Arabic digits).
   - `postal_code`: 10-digit Iranian postal code (normalized).
   - `address`: Detailed street address (minimum 5 characters, HTML escaped).
2. **Review Screen (`Checkout.review`):**
   - Displays full order summary, item list, calculated total, and shipping address.
   - **Self-Contained Edit Loop:** Customer can tap `[ویرایش]` (`checkout:edit`) to select any single field (`first_name`, `last_name`, `phone`, `postal_code`, `address`), input the correction, and return directly to `Checkout.review` without restarting the wizard.
3. **Confirm-Before-Write Order Submission (`checkout:confirm`):**
   - Verifies cart is non-empty.
   - Atomically snapshots cart items into `OrderItem` rows (immutable name and price snapshots).
   - Creates `Order` with status `new`.
   - Records initial `OrderEvent(event="created")`.
   - Updates `User` contact information (`phone`, `postal_code`, `address`).
   - Clears `CartItem` rows.
   - Transitions customer FSM to `Payment.awaiting_receipt`.

### 2.4 Payment & Receipt Submission
1. **Payment Instructions:** Displays total amount in Rial, card payment details, copyable card number, and support contact.
2. **Receipt Upload:** Customer uploads a photo receipt.
   - Receipt is saved to `PaymentReceipt` table.
   - Limit: Maximum 2 receipt attempts per order (`MAX_RECEIPTS_PER_ORDER = 2`).
   - Admin notification is dispatched containing receipt photo and approval/rejection actions.
3. **Cancellation (`payment:cancel`):** Cancels the order (`Order.status = "cancelled"`), records `OrderEvent`, and clears FSM.

### 2.5 Customer Order Tracking (`O1`)
1. **Order List (`menu:orders`):** Customer views historical orders (up to 20, limit=20 without pagination) with status badges. (Admin order listing uses page size 8).
2. **Order Detail (`my:detail:<id>`):** Displays order summary, item snapshots, shipping details, tracking notes (if shipped), and audit timeline. Access is strictly scoped to the order owner (`order.user_id == user_id`).
3. **Receipt Resubmission:** If payment was rejected and attempts remain (`attempt < 2`), customer receives a `[ارسال مجدد فیش]` button (`payment:resubmit:<id>`) to upload a corrected receipt.

---

## 3. Administrator & Operations UX

### 3.1 Authentication & Gating
- Gated by `Settings.is_admin(user_id)` reading `TELEGRAM_ADMIN_IDS`.
- Enforced in private chats only (`F.chat.type == "private"`). Unauthorized access attempts receive an access denied notice.

### 3.2 Product Catalog Administration (`ProductAdd` / `ProductEdit`)
- **Product Listing:** Admin views all products (8 per page) with active/inactive indicators.
- **Product Creation Wizard (`ProductAdd`):** Sequential FSM for name, description (or `/skip`), price in Rial, weights (comma-separated list), grind toggle (`بله`/`خیر`), and image upload (or `/skip`).
- **Product Editing:** Toggle active status, edit name, edit description, edit price, or edit available weights.
- **Soft-Delete:** Deactivating a product retains historical relational integrity for existing `OrderItem` entries.

### 3.3 Two-Stage Payment Moderation
1. **Receipt Review:** Admin receives incoming receipt notification with customer name, order ID, amount, and inline actions `[تأیید پرداخت]` and `[رد پرداخت]`.
2. **Approve Action (`admin:pay:approve:<id>`):**
   - Prompts for admin confirmation before committing.
   - Enforces transition guard: Order must be in `new` status (prevents double-approval).
   - Sets `Order.status = "paid"`, records `OrderEvent(event="paid")`, and sends confirmation alert to customer.
3. **Reject Action (`admin:pay:reject:<id>`):**
   - Prompts admin for rejection reason via FSM (`RejectReason.reason`).
   - Sets `Order.status = "payment_rejected"`, records `OrderEvent`, and alerts customer with the reason and resubmit link if attempts remain.

### 3.4 Order Fulfillment & Status Management
- **Order Filters:** Admin filters orders by status (`all`, `new`, `paid`, `confirmed`, `shipped`, `done`, `cancelled`).
- **Status Lifecycle Transitions:** `paid` → `confirmed` → `shipped` → `done`.
- **Shipping Dispatch (`TrackingNote.note`):** When moving order to `shipped`, admin is prompted to enter postal tracking barcode / courier notes. Note is saved to `Order.tracking_note` and dispatched to the customer.

---

## 4. Explicit Scope & Boundaries

### In-Scope (R0 Proposed Baseline)
- Single-process Telegram polling store bot.
- Iranian localization (Persian digit normalization, phone regex `09xxxxxxxxx`, 10-digit postal code validation, Rial integer pricing).
- In-memory FSM checkout wizard with single-field edit loop.
- Confirm-before-write transactional order commitment.
- Card-to-card manual receipt upload and 2-stage admin approval.
- Maximum 2 receipt submission attempts per order.
- Customer self-service order tracking with ownership verification.
- Admin product CRUD with soft-deletion.
- Database audit event logging (`OrderEvent`).
- Database backup scripts (`backup.sh`) with retention and validation.

### Out-of-Scope & Deferred Risks (Frozen Baseline)
- Automated online payment gateways (Zarinpal, IDPay, Shaparak direct IPG).
- Live inventory / stock quantity decrement counters.
- Redis-backed persistent FSM storage (Deferred risk: `MemoryStorage` preserved per baseline decision).
- Versioned database migrations via Alembic (Deferred risk: `initdb()` idempotent raw SQL preserved).
- Discount codes, coupons, or affiliate referral tracking.
- Multi-currency / internationalization beyond Persian (fa-IR) and Rial.
- Web dashboard or REST API backend (bot-only interface).
- Automated off-site cloud backup synchronization (S3/B2).
