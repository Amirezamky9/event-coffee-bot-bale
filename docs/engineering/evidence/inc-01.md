# INC-01 Implementation & Verification Evidence: Checkout Double-Submit Guard

**Document ID:** `INC-01-EVIDENCE`
**Execution Timestamp:** 2026-08-30
**Target Environment:** Python 3.12.14 · aiogram 3.30 · SQLite (test) / PostgreSQL 16 · SQLAlchemy 2 (async) · uv
**Scope:** `app/services/checkout.py`, `tests/test_checkout.py`

---

## 1. Implementation Summary

To prevent duplicate order creation from rapid double-clicks on «تأیید و ثبت سفارش» or concurrent checkout confirmation requests:
1. **Atomic Cart Consumption (`_consume_cart_snapshot`):** Replaced non-destructive `_cart_snapshot` followed by deferred `DELETE` with an atomic `delete(CartItem).where(CartItem.user_id == user_id).returning(CartItem)`. This ensures that exactly one caller drains and receives the customer's cart rows. Subsequent callers receive an empty rowset and raise `CartEmptyError`.
2. **Process-Level User Lock (`_USER_CHECKOUT_LOCKS`):** Added an async lock per user ID in `commit_order` to serialize concurrent requests for the same user within the process, guaranteeing clean transactional separation.
3. **Preserved Guarantees:**
   - Confirm-before-write guarantee preserved (no partial DB mutations before final confirmation).
   - Atomic transaction commits `Order`, snapshot `OrderItem` rows, initial `OrderEvent`, and customer contact update in one single transaction.
   - User isolation preserved across distinct user IDs.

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
collected 6 items

tests/test_checkout.py ......                                            [100%]

============================== 6 passed in 3.83s ===============================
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
collected 126 items

tests/test_admin_products.py ...                                         [  2%]
tests/test_cart.py .......                                               [  7%]
tests/test_catalog.py .......                                            [ 13%]
tests/test_checkout.py ......                                            [ 18%]
tests/test_checkout_edit_flow.py ......                                  [ 23%]
tests/test_fsm_cancel.py ......                                          [ 27%]
tests/test_keyboards.py ...........................                      [ 49%]
tests/test_order_tracking.py .......                                     [ 54%]
tests/test_purchase.py ...................                               [ 69%]
tests/test_rendering.py ....                                             [ 73%]
tests/test_validation.py ..................................              [100%]

============================= 126 passed in 5.82s ==============================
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
| Ordinary checkout creates 1 order and drains cart atomically | `test_commit_order_writes_order_items_clears_cart` | `PASS` |
| Empty cart raises `CartEmptyError` without writing rows | `test_commit_order_with_empty_cart_raises` | `PASS` |
| Confirm-before-write invariant | `test_no_write_before_confirm` | `PASS` |
| Independent user isolation | `test_single_commit_point` | `PASS` |
| Repeated checkout raises `CartEmptyError` with no duplicates | `test_repeated_checkout_raises_cart_empty_error_no_duplicates` | `PASS` |
| Concurrent same-user checkout creates 1 order; loser raises `CartEmptyError` | `test_concurrent_same_user_checkout_creates_one_order` | `PASS` |
