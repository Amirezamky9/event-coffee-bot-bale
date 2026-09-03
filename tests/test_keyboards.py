"""Keyboard builders: callback payloads encode selection (edit-in-place),
stay ASCII, fit Telegram's 64-byte callback_data limit, and keep an explicit
row layout (no cumulative adjust) at ANY size."""

from __future__ import annotations

import pytest

from app import keyboards as kb


def _collect_cb(markup) -> list[str]:
    out = []
    for row in markup.inline_keyboard:
        for btn in row:
            if btn.callback_data is not None:
                out.append(btn.callback_data)
    return out


def test_product_detail_payloads_encode_weight_selection():
    mark = kb.product_detail(pid=42, weights=["250", "500", "1000"], weight="500", qty=3)
    payloads = _collect_cb(mark)
    # selection buttons encode pid:weight:qty
    assert "pd:42:500:3" in payloads
    assert "pd:42:250:3" in payloads
    # qty row
    assert "pd:42:500:2" in payloads  # decrement
    assert "pd:42:500:4" in payloads  # increment
    # add-to-cart
    assert "cart:add:42:500:3" in payloads


def test_payloads_ascii_and_under_64_bytes():
    mark = kb.product_detail(
        pid=123456,
        weights=["250", "500", "1000", "2000"],
        weight="2000",
        qty=20,
    )
    for cb in _collect_cb(mark):
        assert cb.isascii(), f"non-ascii callback: {cb!r}"
        assert len(cb.encode("utf-8")) <= 64, f"callback too long: {cb!r}"


# --- D1: explicit-row structure (regression for the cumulative-adjust bug) ---


@pytest.mark.parametrize("n_weights", [1, 2, 3, 4, 5, 6])
def test_product_detail_rows_are_explicit(n_weights):
    weights = [str(w) for w in range(1, n_weights + 1)]
    mark = kb.product_detail(pid=9, weights=weights, weight=weights[-1], qty=1)
    rows = mark.inline_keyboard
    n_weight_rows = (n_weights + 2) // 3

    # weight rows: chunks of at most 3, filled left-to-right
    weight_rows = rows[:n_weight_rows]
    assert all(len(row) <= 3 for row in weight_rows)
    expected = [min(3, n_weights - 3 * i) for i in range(n_weight_rows)]
    assert [len(r) for r in weight_rows] == expected

    # qty row: minus, number, plus — EXACTLY this order (no grind row)
    qty_row = rows[n_weight_rows]
    assert len(qty_row) == 3
    assert qty_row[0].text == "−"
    assert qty_row[1].text == "1"
    assert qty_row[2].text == "+"

    # action row single button; back row single button
    add_row = rows[n_weight_rows + 1]
    assert len(add_row) == 1
    assert add_row[0].text == "🛒 " + kb.texts.ADD_TO_CART
    back_row = rows[n_weight_rows + 2]
    assert len(back_row) == 1
    assert (back_row[0].text, back_row[0].callback_data) == (
        kb.texts.BACK_TO_CATALOG,
        kb.BACK_CATALOG,
    )


def test_product_detail_qty_order_stays_left_to_right():
    """The complaint: «➖ وسط شته» — minus must be leftmost, plus rightmost."""
    mark = kb.product_detail(pid=1, weights=["250"], weight="250", qty=5)
    qty_row = mark.inline_keyboard[1]  # weights row = index 0, qty = index 1
    cb = [btn.callback_data for btn in qty_row]
    assert cb[0].startswith("pd:1:250:4")  # dec
    assert cb[1] == "pd:noop"  # label
    assert cb[2].startswith("pd:1:250:6")  # inc


def test_product_detail_no_grind_skips_grind_row():
    mark = kb.product_detail(pid=1, weights=["250"], weight="250", qty=1)
    rows = mark.inline_keyboard
    # weight row(1) → qty row → add row → back row: no grind row
    assert len(rows) == 4
    assert rows[1][0].text == "−"


# --- D1: other keyboards must stay row-stable under growth -------------------


def test_cart_view_rows_explicit_per_item():
    """Each cart item has a label, quantity row, and independent delete row."""
    items = [
        {"id": 1, "name": "Espresso", "weight": "250", "grind_key": "w", "qty": 2},
        {"id": 2, "name": "Arabica", "weight": "1000", "grind_key": "g", "qty": 1},
    ]
    mark = kb.cart_view(items, total=520_000, empty=False)
    rows = mark.inline_keyboard

    # item 1: label, quantity controls, and independent full-width delete row
    assert len(rows[0]) == 1
    assert rows[0][0].text == "2 × Espresso (250g, دانه کامل)"
    assert [b.text for b in rows[1]] == ["−", "2", "+"]
    assert [b.text for b in rows[2]] == ["🗑 حذف"]
    assert [b.callback_data for b in rows[1]] == ["cart:dec:1", "cart:noop:1", "cart:inc:1"]
    assert rows[2][0].callback_data == "cart:rem:1"

    # item 2
    assert len(rows[3]) == 1
    assert rows[3][0].text == "1 × Arabica (1000g, آسیاب‌شده)"
    assert [b.text for b in rows[4]] == ["−", "1", "+"]
    assert [b.text for b in rows[5]] == ["🗑 حذف"]
    assert [b.callback_data for b in rows[4]] == ["cart:dec:2", "cart:noop:2", "cart:inc:2"]
    assert rows[5][0].callback_data == "cart:rem:2"

    # trailing rows: total, checkout, back
    assert len(rows[6]) == 1
    assert len(rows[7]) == 1
    assert len(rows[8]) == 1

    # Checkout remains a separate action row.
    assert rows[7][0].callback_data == "cart:checkout"


def test_admin_products_keyboard_paginates_over_8():
    """Admin product list must stay within Telegram's 8-row budget: page it."""
    products = [{"id": i, "name": f"Bean {i}", "active": True} for i in range(20)]
    mark = kb.admin_products_keyboard(products, page=1, total_pages=2)
    rows = mark.inline_keyboard
    # 8 product rows + nav + add + back = 11 rows on page 1 of a 20-product list
    assert len(rows[0]) == 1
    assert len(rows[7]) == 1
    # nav controls (prev/next) are own rows; add & back never merge onto a product
    assert any(b.callback_data == "admin:plist:page:2" for row in rows for b in row)
    assert any(b.callback_data == "admin:add_product" for row in rows for b in row)


def test_admin_products_keyboard_single_page_has_no_nav():
    products = [{"id": 1, "name": "Bean", "active": True}]
    mark = kb.admin_products_keyboard(products, page=1, total_pages=1)
    payloads = _collect_cb(mark)
    assert not any(cb for cb in payloads if cb.startswith("admin:plist"))


def test_cart_view_rows_and_checkout_button():
    items = [
        {"id": 1, "name": "Espresso", "weight": "250", "grind_key": "w", "qty": 2},
        {"id": 2, "name": "Arabica", "weight": "1000", "grind_key": "g", "qty": 1},
    ]
    mark = kb.cart_view(items, total=520_000, empty=False)
    payloads = _collect_cb(mark)
    assert "cart:checkout" in payloads
    assert "cart:inc:1" in payloads
    assert "cart:dec:2" in payloads
    assert "cart:rem:1" in payloads
    assert "cart:item:1" in payloads


def test_cart_empty_state():
    mark = kb.cart_view([], 0, empty=True)
    payloads = _collect_cb(mark)
    assert payloads == ["menu:catalog"]  # just one way back, no fake totals


def test_pagination_payloads():
    mark = kb.catalog_page([{"id": 1, "name": "x", "active": True}] * 5, page=2, total_pages=3)
    payloads = _collect_cb(mark)
    assert "catalog:page:1" in payloads
    assert "catalog:page:3" in payloads
    assert "catalog:noop" in payloads


def test_admin_confirm_keyboard_encodes_decision():
    mark = kb.admin_confirm_keyboard("rej", 77)
    payloads = _collect_cb(mark)
    assert "admin:pay:final:rej:77" in payloads
    assert "admin:pay:cancel:77" in payloads


def test_payment_prompt_keyboard_has_copy_card_button():
    mark = kb.payment_prompt_keyboard(card="6104-3378-1234-5678")
    rows = mark.inline_keyboard
    assert any(
        btn.copy_text is not None and btn.copy_text.text == "6104-3378-1234-5678"
        for row in rows
        for btn in row
    )


# --- back / cancel navigation (F2) -------------------------------------------


def _buttons(markup) -> list[tuple[str, str]]:
    """Return (text, callback_data) for every non-copy-text button."""
    return [
        (btn.text, btn.callback_data)
        for row in markup.inline_keyboard
        for btn in row
        if btn.callback_data is not None
    ]


def test_catalog_page_has_back_to_menu():
    mark = kb.catalog_page([], 1, 1)
    assert (kb.texts.BACK_TO_MENU, kb.BACK_HOME) in _buttons(mark)


def test_product_detail_has_back_to_catalog():
    mark = kb.product_detail(pid=1, weights=["250"], weight="250", qty=1)
    assert (kb.texts.BACK_TO_CATALOG, kb.BACK_CATALOG) in _buttons(mark)


def test_cart_view_has_back_to_catalog():
    items = [{"id": 1, "name": "Espresso", "weight": "250", "grind_key": "w", "qty": 1}]
    mark = kb.cart_view(items, total=100_000, empty=False)
    assert (kb.texts.BACK_TO_CATALOG, kb.BACK_CATALOG) in _buttons(mark)


def test_checkout_summary_has_back_to_cart():
    mark = kb.checkout_summary_keyboard()
    assert (kb.texts.BACK_TO_CART, kb.BACK_CART) in _buttons(mark)


def test_checkout_step_keyboard_has_back_to_cart():
    mark = kb.checkout_step_keyboard()
    assert _buttons(mark) == [(kb.texts.BACK_TO_CART, kb.BACK_CART)]


def test_edit_field_picker_has_back_to_cart():
    mark = kb.edit_field_picker_keyboard()
    assert (kb.texts.BACK_TO_CART, kb.BACK_CART) in _buttons(mark)


def test_payment_prompt_has_cancel_order():
    mark = kb.payment_prompt_keyboard(card=None)
    assert (kb.texts.CANCEL_ACTION, kb.PAYMENT_CANCEL) in _buttons(mark)


def test_admin_sub_screens_have_back_to_admin_menu():
    for mark in (
        kb.admin_products_keyboard([]),
        kb.admin_product_detail_keyboard(1, active=True),
        kb.admin_product_confirm_delete_keyboard(1),
        kb.admin_customers_keyboard([]),
        kb.admin_customer_detail_keyboard(1),
        kb.admin_customer_orders_keyboard(1, []),
        kb.admin_orders_keyboard([]),
        kb.admin_order_detail_keyboard(1),
        kb.admin_confirm_keyboard("app", 1),
    ):
        assert (kb.texts.BACK_ADMIN, kb.ADMIN_BACK_MENU) in _buttons(mark) or (
            "‹ بازگشت به لیست محصولات",
            kb.ADMIN_PRODUCTS,
        ) in _buttons(mark), mark


def test_admin_status_keyboard_has_cancel_back():
    mark = kb.admin_status_keyboard()
    assert (kb.texts.ADMIN_CANCEL, "admin:order:back") in _buttons(mark)


def test_admin_status_keyboard_persian_labels():
    mark = kb.admin_status_keyboard()
    btns = _buttons(mark)
    labels = [text for text, _ in btns]
    for key, expected_label in kb.texts.STATUS_LABELS.items():
        if key in ("new", "confirmed", "shipped", "done", "cancelled"):
            assert expected_label in labels
    # ensure no raw ascii keys remain as button texts
    assert "new" not in labels
    assert "confirmed" not in labels
    assert "shipped" not in labels
    assert "done" not in labels
    assert "cancelled" not in labels


def test_help_keyboard_navigation():
    mark = kb.help_keyboard()
    btns = _buttons(mark)
    assert ("☕ مشاهده محصولات", kb.MENU_CATALOG) in btns
    assert (kb.texts.CUSTOMER_MENU, kb.BACK_HOME) in btns


def test_order_detail_keyboard_has_back_to_orders_and_home():
    mark = kb.order_detail_keyboard(123)
    btns = _buttons(mark)
    assert (kb.texts.BACK_TO_MY_ORDERS, kb.MENU_ORDERS) in btns
    assert (kb.texts.BACK_TO_MENU, kb.BACK_HOME) in btns


def test_admin_order_detail_keyboard_has_back_to_orders_and_menu():
    mark = kb.admin_order_detail_keyboard(123)
    btns = _buttons(mark)
    assert (kb.texts.BACK_TO_ADMIN_ORDERS, kb.ADMIN_ORDERS) in btns
    assert (kb.texts.BACK_ADMIN, kb.ADMIN_BACK_MENU) in btns
