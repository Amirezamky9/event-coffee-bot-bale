# Engineering Evidence: Product / Admin Increment

**Document ID:** `EVIDENCE-ADMIN-PRODUCT`
**Status:** VERIFIED
**Date:** 2026-08-30
**Increment:** Product / Admin Management & Access Control
**Baseline Reference:** `docs/engineering/TASK-LEDGER.md` (INC-07)

---

## 1. Executive Summary

This increment implements and verifies the bounded Product/Admin scope for the `event-coffee-bot-v2` Telegram store bot. It resolves access control vulnerabilities, enforces private-chat boundaries for all admin callbacks, establishes a safe two-stage confirmation pattern for destructive product soft-deletion, normalizes Persian/Arabic digits in product inputs, and guarantees consistency between product lifecycle states and public catalog/checkout operations while preserving frozen R0 architecture decisions (`MemoryStorage`, `initdb()`, INC-01, INC-02).

---

## 2. Changes Implemented

### 2.1 Access Control & Private-Chat Restrictions
- **File:** `app/handlers/manager.py`
  - Added router-level callback query filter: `router.callback_query.filter(F.message.chat.type == "private")` ensuring admin callbacks are restricted to private chats alongside message commands.
  - Verified and ensured authorization enforcement (`get_settings().is_admin(user_id)`) across entry command `/admin`, all sub-menu callbacks (`admin:menu`, `admin:products`, `admin:prod:*`, `admin:add_product`, `admin:customers`, `admin:orders`), and FSM wizard step handlers.
  - Unauthorized callback queries receive an explicit error toast (`texts.ERROR_NOT_ADMIN` via `call.answer(..., show_alert=True)`).

### 2.2 Product Mutation Safety & Two-Stage Delete Confirmation
- **Files:** `app/texts.py`, `app/keyboards.py`, `app/handlers/manager.py`
  - Added centralized Persian strings: `ADMIN_CONFIRM_DELETE_PRODUCT` explaining that deletion hides the product from the shop while preserving historical order snapshots.
  - Added `admin_product_confirm_delete_keyboard(pid)` with explicit confirmation (`admin:prod:{pid}:delete_confirm`), cancel (`admin:prod:{pid}:view`), and back to products list navigation.
  - Updated `admin_product_detail` handler in `app/handlers/manager.py`:
    - `action == "delete"`: Renders confirmation message with confirmation keyboard; does not mutate database.
    - `action == "delete_confirm"`: Executes `products.delete(session, pid)` (soft-deactivation `active = False`) and redirects to the product list.
    - `action == "view"`: Restores product detail view without deleting.

### 2.3 Persian & Arabic Digit Normalization
- **Files:** `app/handlers/manager.py`, `app/validation.py`
  - Imported `normalize_digits` in `app/handlers/manager.py`.
  - Applied `normalize_digits` to product price inputs (`ProductAdd.price`, `ProductEdit.value` for price) converting Persian (`۰-۹`) and Arabic (`٠-٩`) digits to ASCII before integer conversion.
  - Applied `normalize_digits` and Persian comma (`،`) normalization to weight variants inputs (`ProductAdd.weights`, `ProductEdit.value` for weights) before splitting.

### 2.4 Keyboard Navigation & Callback Safety
- **Files:** `app/keyboards.py`, `tests/test_keyboards.py`
  - Added `‹ بازگشت به لیست محصولات` navigation button (`ADMIN_PRODUCTS`) to `admin_product_detail_keyboard` and `admin_product_confirm_delete_keyboard`.
  - All admin callback payloads remain ASCII, strictly namespaced, and under the 64-byte Telegram limit.
  - Verified with updated keyboard layout assertions in `tests/test_keyboards.py`.

---

## 3. Verification & Acceptance Criteria

### 3.1 Acceptance Criteria Matrix

| Criterion | Description | Status | Evidence |
|:---|:---|:---:|:---|
| **AC-01** | Unauthorized users are denied on `/admin` message command and all admin callbacks | **PASS** | `test_unauthorized_user_denied_on_admin_entry`, `test_unauthorized_user_denied_on_all_admin_callbacks` |
| **AC-02** | Unauthorized users cannot advance admin FSM state handlers | **PASS** | `test_unauthorized_user_ignored_on_admin_fsm_messages` |
| **AC-03** | Product addition wizard handles happy path, skips, and Persian numerals | **PASS** | `test_admin_add_product_happy_path` |
| **AC-04** | Product addition rejects invalid names, prices, and weights | **PASS** | `test_admin_add_product_validation_errors` |
| **AC-05** | Product editing supports field updates and digit normalization | **PASS** | `test_admin_edit_product_validation_and_digit_normalization` |
| **AC-06** | Product soft-deletion requires two-stage confirmation before deactivating | **PASS** | `test_admin_product_delete_requires_confirmation` |
| **AC-07** | Soft-deleted / inactive products are hidden from public catalog and blocked at checkout (INC-02) | **PASS** | `test_admin_product_toggle`, `test_admin_soft_delete_keeps_row`, `tests/test_checkout.py` |
| **AC-08** | Admin FSM flows support text cancellation (`/cancel`, `انصراف`, `بازگشت`) | **PASS** | `test_admin_fsm_cancellation_by_text` |
| **AC-09** | All admin sub-screens have back navigation and compliant callback payloads | **PASS** | `tests/test_keyboards.py` |

### 3.2 Verification Commands & Exit Codes

1. **Focused Admin & Product Tests:**
   ```bash
   uv run pytest tests/test_admin_products.py
   ```
   - **Exit Code:** `0`
   - **Result:** `13 passed in 3.32s`

2. **Full Test Suite (140 Tests):**
   ```bash
   uv run pytest
   ```
   - **Exit Code:** `0`
   - **Result:** `140 passed in 6.54s`

3. **Code Style & Linting:**
   ```bash
   uv run ruff check app/ tests/
   ```
   - **Exit Code:** `0`
   - **Result:** `All checks passed!`

4. **Static Type Checking:**
   ```bash
   uv run mypy app/
   ```
   - **Exit Code:** `0`
   - **Result:** `Success: no issues found in 23 source files`

---

## 4. Modified Paths

- `app/texts.py`
- `app/keyboards.py`
- `app/handlers/manager.py`
- `tests/test_keyboards.py`
- `tests/test_admin_products.py`
- `docs/engineering/TASK-LEDGER.md`
- `docs/engineering/evidence/admin-product.md`

---

## 5. Scope Boundaries, Gaps & Remaining Risks

1. **Inventory Reservation & Stock Tracking:** Current schema does not include numeric inventory stock quantities on `Product`. Product availability is managed via boolean `Product.active` (toggled manually or via soft-delete). Multi-unit concurrent stock reservations are not part of R0 schema and remain out-of-scope.
2. **Persistent FSM Storage:** In-memory storage (`MemoryStorage`) is maintained per frozen R0 decision; restart clears in-flight admin wizard FSM sessions without corrupting database state.
