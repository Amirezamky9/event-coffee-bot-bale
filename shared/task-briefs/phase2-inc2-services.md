# Bale Coffee Bot — Phase 2, Increment 2: Service Layer & Domain Logic

## Objective

Implement the complete service layer and domain logic with TDD. This increment builds on the scaffolding from Increment 1.

## Inputs

### Design documents
- `/opt/data/projects/event-coffee-bot-bale/docs/spec.md` — Handler/service contracts
- `/opt/data/projects/event-coffee-bot-bale/docs/architecture.md` — Service architecture
- `/opt/data/projects/event-coffee-bot-bale/docs/payment-api.md` — Payment service design

### Telegram reference (service layer)
- `/opt/data/projects/event-coffee-bot-v2/app/services/catalog.py` — Product paging
- `/opt/data/projects/event-coffee-bot-v2/app/services/cart.py` — Cart operations
- `/opt/data/projects/event-coffee-bot-v2/app/services/checkout.py` — Order commitment
- `/opt/data/projects/event-coffee-bot-v2/app/services/purchase.py` — Payment/receipt flow
- `/opt/data/projects/event-coffee-bot-v2/app/services/accounts.py` — User management
- `/opt/data/projects/event-coffee-bot-v2/app/services/products.py` — Admin CRUD

### Current Bale project state
- `/opt/data/projects/event-coffee-bot-bale/app/db/models.py` — Data models (from Inc 1)
- `/opt/data/projects/event-coffee-bot-bale/app/db/engine.py` — SessionManager (from Inc 1)
- `/opt/data/projects/event-coffee-bot-bale/app/config.py` — Settings (from Inc 1)

## Scope — What to build

### 1. `app/services/__init__.py` — Package init

### 2. `app/services/catalog.py` — Product catalog
- `public_page(session, page, per_page)` — Active products with pagination
- `public_product(session, product_id)` — Single active product detail
- Reference: `event-coffee-bot-v2/app/services/catalog.py`

### 3. `app/services/cart.py` — Cart management
- `add_or_bump(session, user_id, product_id, weight, grind, qty)` — Add/increment
- `inc(session, user_id, product_id, weight, grind)` — Increment qty
- `dec(session, user_id, product_id, weight, grind)` — Decrement qty (remove if 0)
- `remove(session, user_id, product_id, weight, grind)` — Remove item
- `clear(session, user_id)` — Clear all items
- `list_items(session, user_id)` — List cart items with product details
- `total(session, user_id)` — Calculate cart total
- Reference: `event-coffee-bot-v2/app/services/cart.py`

### 4. `app/services/checkout.py` — Order commitment
- `commit_order(session, user_id, payment_method)` — Atomic order creation
  - Pessimistic locking (`SELECT ... FOR UPDATE`)
  - Inventory reservation (`order_reserved_grams`)
  - Snapshot order items
  - Create initial `OrderEvent`
  - Returns `Order` or raises
- Reference: `event-coffee-bot-v2/app/services/checkout.py`

### 5. `app/services/purchase.py` — Payment handling (dual-mode)
- **Card-to-Card (Rail A):**
  - `save_receipt(session, order_id, file_id, unique_id)` — Save receipt photo
  - `record_delivery(session, order_id, admin_id)` — Track admin delivery
  - `mark_paid(session, order_id, admin_id, note)` — Approve payment
  - `reject_payment(session, order_id, admin_id, reason)` — Reject with reason
  - `cancel_pending_payment(session, order_id)` — Cancel
- **Bale Native Payment (Rail B):**
  - `handle_pre_checkout(session, pre_checkout_query)` — Validate before payment
  - `handle_successful_payment(session, successful_payment)` — Process paid order
  - `verify_transaction(session, order_id, transaction_id)` — Inquiry verification
  - `reconcile_mismatch(session, order_id, expected, actual)` — Handle mismatches
- Reference: `event-coffee-bot-v2/app/services/purchase.py` + `payment-api.md`

### 6. `app/services/accounts.py` — User management
- `upsert_user(session, bale_id, username, display_name)` — Create/update user
- `get_user(session, bale_id)` — Get user by Bale ID
- `list_customers(session, page, per_page)` — Paginated customer list
- `search_customers(session, query)` — Search by name/phone
- Reference: `event-coffee-bot-v2/app/services/accounts.py`

### 7. `app/services/products.py` — Admin product CRUD
- `create(session, name, description, price, weight_variants, grind_option, image_url)` — Create product
- `list_paged(session, page, per_page, include_inactive)` — Paginated list
- `get(session, product_id)` — Get product
- `edit(session, product_id, **fields)` — Edit fields
- `set_active(session, product_id, active)` — Activate/deactivate
- `delete(session, product_id)` — Soft-delete (active=False)
- Reference: `event-coffee-bot-v2/app/services/products.py`

### 8. `app/services/bale_payment.py` — Bale-specific payment client
- `BalePaymentClient` class:
  - `inquire_transaction(token, transaction_id)` — Direct HTTP call to `/inquireTransaction`
  - `create_invoice(...)` — Build invoice parameters
  - `validate_pre_checkout(query, order)` — Validate pre-checkout query
- Reference: `payment-api.md` Section 2

### 9. `app/validation.py` — Input validation
- `normalize_persian_digits(s)` — Convert Persian/Arabic digits to ASCII
- `validate_name(s)` — Name validation
- `validate_phone(s)` — Iranian phone validation
- `validate_postal_code(s)` — Postal code validation
- `validate_address(s)` — Address validation
- Reference: `event-coffee-bot-v2/app/validation.py`

### 10. `app/texts.py` — Persian string constants
- All UI strings (catalog, cart, checkout, payment, admin, errors)
- Reference: `event-coffee-bot-v2/app/texts.py`

### 11. `app/keyboards.py` — Keyboard builders
- Inline keyboard builders for all flows
- Callback data format: `prefix:action:id` (≤64 bytes, ASCII)
- Reference: `event-coffee-bot-v2/app/keyboards.py`

### 12. `app/states.py` — FSM states
- `Checkout` — name, last_name, phone, postal_code, address
- `Payment` — method_selection, awaiting_receipt
- `RejectReason` — reason text
- `TrackingNote` — tracking text
- `ProductAdd` — name, description, price, weight, grind, image
- `ProductEdit` — field selection, value
- `CustomerSearch` — query
- Reference: `event-coffee-bot-v2/app/states.py`

## TDD Approach

For each service module:
1. Write tests first (RED)
2. Implement minimum to pass (GREEN)
3. Refactor (REFACTOR)

Test files to create:
- `tests/test_catalog.py`
- `tests/test_cart.py`
- `tests/test_checkout.py`
- `tests/test_purchase.py` (both C2C and Bale Pay)
- `tests/test_accounts.py`
- `tests/test_products.py`
- `tests/test_bale_payment.py`
- `tests/test_validation.py`

## Acceptance Criteria

1. All service functions have corresponding tests
2. `pytest` passes (all new + existing 24 tests)
3. `ruff check .` passes clean
4. `mypy --strict app/` passes clean
5. Payment tests cover: idempotency, replay prevention, amount mismatch, concurrency
6. Cart tests cover: add, increment, decrement, remove, clear, total
7. Checkout tests cover: confirm-before-write, pessimistic locking, inventory reservation
8. No secrets in any file

## Forbidden Scope

- **NO handler implementation** (customer.py, manager.py, errors.py remain stubs) — next increment
- **NO bot.py changes** — already done in Inc 1
- **NO Docker/CI changes** — already done in Inc 1
- **NO live Bale API calls** — mock/test only

## Evidence Paths

- `/opt/data/projects/event-coffee-bot-bale/shared/evidence/inc2-test-results.txt`
- `/opt/data/projects/event-coffee-bot-bale/shared/evidence/inc2-lint.txt`
- `/opt/data/projects/event-coffee-bot-bale/shared/evidence/inc2-mypy.txt`
- `/opt/data/projects/event-coffee-bot-bale/shared/evidence/inc2-exitcode`
- `/opt/data/projects/event-coffee-bot-bale/shared/evidence/inc2-summary.log`
