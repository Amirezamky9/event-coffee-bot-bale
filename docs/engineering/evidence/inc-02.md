# INC-02 Implementation & Verification Evidence: Inactive Product Checkout Guard

**Document ID:** `INC-02-EVIDENCE`
**Execution Timestamp:** 2026-08-30
**Target Environment:** Python 3.12.14 · aiogram 3.30 · SQLite (test) / PostgreSQL 16 · SQLAlchemy 2 (async) · uv
**Scope:** `app/services/checkout.py`, `app/handlers/customer.py`, `tests/test_checkout.py`

---

## 1. Implementation Summary

To ensure inactive/missing products in an existing cart cannot be purchased, do not silently discard cart items, and do not create partial orders:
1. **Domain Exception (`ProductUnavailableError`):** Added `ProductUnavailableError` in `app/services/checkout.py`.
2. **Pre-Consumption Validation & Safe Rollback:**
   - In `app/services/checkout.py`, `_consume_cart_snapshot` checks all cart items against `Product.active` before draining rows.
   - If any product in the user's cart is inactive or missing (orphaned), `ProductUnavailableError` is raised immediately.
   - Cart rows are preserved on error, no `Order`, `OrderItem`, or `OrderEvent` rows are written, and `session.rollback()` is explicitly executed on any exception in `commit_order`.
3. **Customer Handler Integration:**
   - In `app/handlers/customer.py` (`checkout_confirm`), caught `checkout.ProductUnavailableError`.
   - Displays `texts.TOAST_PRODUCT_GONE` toast alert (`این محصول دیگر موجود نیست`), clears the checkout FSM, and re-renders the cart so the customer can review and adjust cart items without exposing internal system details.
4. **Preserved Guarantees:**
   - Preserved INC-01 atomic double-checkout protection and user locks.
   - Preserved confirm-before-write transactional integrity.
   - Preserved user isolation across distinct users.

---

## 2. Test Verification

### 2.1 Test Execution Commands & Results

#### Command 1: Focused Checkout Tests
- **Command:** `uv run pytest tests/test_checkout.py`
- **Exit Code:** `0`
- **Output:**
```
============================= test session starts ==============================
platform linux -- Python 3.12.14, pytest-9.1.1, pluggy-1.6.0
rootdir: /opt/data/projects/event-coffee-bot-v2
configfile: pyproject.toml
plugins: asyncio-1.4.0
asyncio: mode=Mode.AUTO, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collected 10 items

tests/test_checkout.py ..........                                        [100%]

============================== 10 passed in 3.71s ==============================
```

#### Command 2: Full Test Suite
- **Command:** `uv run pytest`
- **Exit Code:** `0`
- **Output:**
```
============================= test session starts ==============================
platform linux -- Python 3.12.14, pytest-9.1.1, pluggy-1.6.0
rootdir: /opt/data/projects/event-coffee-bot-v2
configfile: pyproject.toml
testpaths: tests
plugins: asyncio-1.4.0
asyncio: mode=Mode.AUTO, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collected 130 items

tests/test_admin_products.py ...                                         [  2%]
tests/test_cart.py .......                                               [  7%]
tests/test_catalog.py .......                                            [ 13%]
tests/test_checkout.py ..........                                        [ 20%]
tests/test_checkout_edit_flow.py ......                                  [ 25%]
tests/test_fsm_cancel.py ......                                          [ 30%]
tests/test_keyboards.py ...........................                      [ 50%]
tests/test_order_tracking.py .......                                     [ 56%]
tests/test_purchase.py ...................                               [ 70%]
tests/test_rendering.py ....                                             [ 73%]
tests/test_validation.py ..................................              [100%]

============================= 130 passed in 5.68s ==============================
```

#### Command 3: Linter & Static Type Check
- **Command:** `uv run ruff check app/ tests/ && uv run mypy app/`
- **Exit Code:** `0`
- **Output:**
```
All checks passed!
Success: no issues found in 23 source files
```

---

## 3. Invariants Verified by Automated Tests

| Invariant | Test Function | Result |
|---|---|:---:|
| Normal checkout creates 1 order and drains cart atomically | `test_commit_order_writes_order_items_clears_cart` | `PASS` |
| Empty cart raises `CartEmptyError` without writing rows | `test_commit_order_with_empty_cart_raises` | `PASS` |
| Confirm-before-write invariant | `test_no_write_before_confirm` | `PASS` |
| User isolation during normal checkout | `test_single_commit_point` | `PASS` |
| Repeated checkout raises `CartEmptyError` with no duplicates | `test_repeated_checkout_raises_cart_empty_error_no_duplicates` | `PASS` |
| Concurrent same-user checkout creates 1 order | `test_concurrent_same_user_checkout_creates_one_order` | `PASS` |
| Inactive product in cart raises `ProductUnavailableError`, writes 0 rows, preserves cart | `test_checkout_inactive_product_raises_and_preserves_cart` | `PASS` |
| Missing/orphaned product raises `ProductUnavailableError`, writes 0 rows, preserves cart | `test_checkout_missing_product_raises_and_preserves_cart` | `PASS` |
| Mixed active/inactive cart rejected atomically (no partial orders, full cart kept) | `test_checkout_mixed_active_and_inactive_products_rejected_atomically` | `PASS` |
| User isolation preserved: user with inactive product fails, other user checkout succeeds | `test_checkout_user_isolation_with_inactive_rejection` | `PASS` |
