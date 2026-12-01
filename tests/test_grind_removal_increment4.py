"""Focused tests for Increment 4: Complete Grind Option Elimination & Admin Cancel Routing."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from app import keyboards as kb
from app import texts
from app.db.models import Order, OrderItem, User
from app.handlers import customer as customer_mod
from app.handlers import manager as manager_mod
from app.services import accounts, cart, catalog, checkout, purchase
from app.states import Checkout, Payment, ProductAdd, ProductEdit, RejectReason, TrackingNote


class _MessageStub:
    def __init__(self, text: str, user_id: int = 99, is_admin: bool = True) -> None:
        self.text = text
        self.from_user = SimpleNamespace(id=user_id, username="admin_user", full_name="Admin")
        self.bot = None
        self.chat = SimpleNamespace(id=user_id, type="private")
        self.sent: dict[str, Any] = {}

    async def answer(self, text: str, **kwargs: Any) -> None:
        self.sent = {"text": text, **kwargs}


class _CallStub:
    def __init__(self, data: str, user_id: int = 42) -> None:
        self.data = data
        self.from_user = SimpleNamespace(id=user_id, username="test_user", full_name="Customer")
        self.bot = None
        self.message = SimpleNamespace(chat=SimpleNamespace(id=user_id, type="private"))
        self.alerts: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    async def answer(self, *args: Any, **kwargs: Any) -> None:
        self.alerts.append((args, kwargs))


def _fsm_ctx(user_id: int = 42) -> FSMContext:
    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    return FSMContext(storage=storage, key=key)


def _collect_callbacks(markup: Any) -> list[str]:
    out: list[str] = []
    if markup is None:
        return out
    for row in markup.inline_keyboard:
        for btn in row:
            if btn.callback_data is not None:
                out.append(btn.callback_data)
    return out


# ==============================================================================
# 1. Product Detail Keyboard & Callbacks (No Grind in New UX)
# ==============================================================================


def test_product_detail_has_no_grind_row_and_payload_is_4_parts():
    mark = kb.product_detail(pid=10, weights=[250, 500, 1000], weight="250", qty=2)
    payloads = _collect_callbacks(mark)

    # All buttons must have new 4-part structure pd:<pid>:<weight>:<qty>
    assert "pd:10:250:2" in payloads
    assert "pd:10:500:2" in payloads
    assert "pd:10:1000:2" in payloads
    assert "pd:10:250:1" in payloads  # decrement
    assert "pd:10:250:3" in payloads  # increment
    assert "cart:add:10:250:2" in payloads  # add to cart

    # No grind callback keys or buttons
    assert not any(":w:" in cb or ":g:" in cb for cb in payloads)
    for row in mark.inline_keyboard:
        for btn in row:
            assert "دانه کامل" not in btn.text
            assert "آسیاب" not in btn.text


def test_product_detail_payloads_ascii_under_64_bytes():
    mark = kb.product_detail(pid=999, weights=[250, 500, 1000], weight="500", qty=5)
    for cb in _collect_callbacks(mark):
        assert cb.isascii()
        assert len(cb.encode("utf-8")) <= 64


# ==============================================================================
# 2. Texts & Welcome Copy (No Grind mentions)
# ==============================================================================


def test_welcome_and_help_texts_have_no_grind():
    assert "نوع آسیاب" not in texts.WELCOME
    assert "آسیاب" not in texts.WELCOME
    assert "نوع آسیاب" not in texts.HELP_TEXT


# ==============================================================================
# 3. Customer Product Selection & Backward-Compatible Callback Handling
# ==============================================================================


async def test_product_view_and_select_renders_without_grind(seeded, monkeypatch):
    rendered: list[tuple[str, Any]] = []

    async def _capture(call, text, kb=None, **kwargs):  # noqa: ARG001
        rendered.append((text, kb))

    monkeypatch.setattr(customer_mod, "edit_text", _capture)

    call = _CallStub("product:view:1")
    await customer_mod.product_view(call, seeded, _fsm_ctx())
    assert rendered
    text, markup = rendered[-1]
    assert "آسیاب" not in text
    payloads = _collect_callbacks(markup)
    assert "pd:1:250:1" in payloads
    assert not any(":w:" in cb or ":g:" in cb for cb in payloads)


async def test_legacy_5_part_pd_callback_handled_safely(seeded, monkeypatch):
    rendered: list[tuple[str, Any]] = []

    async def _capture(call, text, kb=None, **kwargs):  # noqa: ARG001
        rendered.append((text, kb))

    monkeypatch.setattr(customer_mod, "edit_text", _capture)

    # Legacy callback: pd:1:250:w:2
    call = _CallStub("pd:1:250:w:2")
    await customer_mod.product_select(call, seeded)
    assert rendered
    text, markup = rendered[-1]
    assert "آسیاب" not in text
    payloads = _collect_callbacks(markup)
    # Re-renders with new 4-part callbacks
    assert "pd:1:250:2" in payloads


async def test_legacy_5_part_cart_add_callback_handled_safely(seeded, monkeypatch):
    rendered: list[tuple[str, Any]] = []

    async def _capture(call, text, kb=None, **kwargs):  # noqa: ARG001
        rendered.append((text, kb))

    monkeypatch.setattr(customer_mod, "edit_text", _capture)

    state = _fsm_ctx(user_id=77)
    # Legacy callback: cart:add:1:250:w:1
    call = _CallStub("cart:add:1:250:w:1", user_id=77)
    await customer_mod.cart_add(call, seeded, state)

    async with seeded.session() as session:
        items, _ = await cart.list_items(session, user_id=77)
        assert len(items) == 1
        assert items[0]["weight"] == "250"
        assert items[0]["grind"] is None


# ==============================================================================
# 4. Cart Rendering: New Items (No Grind) vs Legacy Items (Human-Readable Read-Only)
# ==============================================================================


def test_cart_line_renders_clean_without_grind_for_new_items():
    new_item = {
        "id": 1,
        "name": "Ethiopia Yirgacheffe",
        "price": 450_000,
        "weight": "250",
        "grind": None,
        "grind_key": None,
        "qty": 2,
        "line_total": 900_000,
    }
    line = customer_mod._cart_line(new_item)
    assert "Ethiopia Yirgacheffe — 250g" in line
    assert "آسیاب" not in line
    assert "دانه کامل" not in line


def test_cart_line_renders_legacy_grind_read_only():
    legacy_item = {
        "id": 2,
        "name": "Colombia Supremo",
        "price": 300_000,
        "weight": "500",
        "grind": "ground",
        "grind_key": "g",
        "qty": 1,
        "line_total": 300_000,
    }
    line = customer_mod._cart_line(legacy_item)
    assert "Colombia Supremo — 500g — آسیاب‌شده" in line


def test_cart_view_keyboard_labels_new_vs_legacy_items():
    items = [
        {"id": 1, "name": "New Item", "weight": "250", "grind_key": None, "grind": None, "qty": 1},
        {
            "id": 2,
            "name": "Old Item",
            "weight": "500",
            "grind_key": "w",
            "grind": "whole",
            "qty": 2,
        },
    ]
    mark = kb.cart_view(items, total=500_000, empty=False)
    rows = mark.inline_keyboard
    # Item 1 label row
    assert rows[0][0].text == "1 × New Item (250g)"
    # Item 2 label row follows item 1's three rows
    assert rows[3][0].text == "2 × Old Item (500g, دانه کامل)"


# ==============================================================================
# 5. Order Checkout and Legacy Order Display
# ==============================================================================


async def test_checkout_creates_order_without_grind_and_displays_clean(seeded, monkeypatch):
    async with seeded.session() as session:
        prods, _, _ = await catalog.public_page(session, 1)
        pid = prods[0].id
        await accounts.upsert_user(session, tg_id=55, username="u55", display_name="User 55")
        await cart.add_or_bump(session, user_id=55, product_id=pid, weight="250", qty=2)
        order = await checkout.commit_order(
            session,
            user_id=55,
            first_name="رضا",
            last_name="احمدی",
            phone="09121112233",
            postal_code="1122334455",
            address="تهران خیابان ونک پلاک ۱۰",
        )
        items = await purchase.get_order_items(session, order.id)
        assert len(items) == 1
        assert items[0].grind is None

    # Test customer order detail rendering
    rendered: list[tuple[str, Any]] = []

    async def _capture(call, text, kb=None, **kwargs):  # noqa: ARG001
        rendered.append((text, kb))

    monkeypatch.setattr(customer_mod, "edit_text", _capture)
    call = _CallStub(f"my:detail:{order.id}", user_id=55)
    await customer_mod.my_order_detail(call, seeded)
    assert rendered
    text, _ = rendered[-1]
    assert "•" in text
    assert "250g" in text
    assert "آسیاب" not in text
    assert "دانه کامل" not in text


async def test_legacy_order_with_grind_displays_human_readable(seeded, monkeypatch):
    async with seeded.session() as session:
        user = User(tg_id=66, username="u66", display_name="User 66")
        session.add(user)
        order = Order(
            user_id=66,
            status="confirmed",
            total=400_000,
            allocated_grams=500,
            shipping={
                "first_name": "علی",
                "last_name": "تست",
                "phone": "0912",
                "postal_code": "1",
                "address": "a",
            },
        )
        session.add(order)
        await session.flush()
        item = OrderItem(
            order_id=order.id,
            product_id=1,
            name="Legacy Roast",
            price=400_000,
            unit_price=400_000,
            weight="500",
            weight_grams=500,
            allocated_grams=500,
            grind="ground",
            qty=1,
        )
        session.add(item)
        await session.commit()
        oid = order.id

    rendered: list[tuple[str, Any]] = []

    async def _capture(call, text, kb=None, **kwargs):  # noqa: ARG001
        rendered.append((text, kb))

    monkeypatch.setattr(customer_mod, "edit_text", _capture)
    call = _CallStub(f"my:detail:{oid}", user_id=66)
    await customer_mod.my_order_detail(call, seeded)
    assert rendered
    text, _ = rendered[-1]
    assert "Legacy Roast ×1 (500g, آسیاب‌شده)" in text


# ==============================================================================
# 6. Admin Cancel Context Routing (Goal A)
# ==============================================================================


async def test_admin_cancel_in_product_edit_returns_to_product_detail(seeded, monkeypatch):
    monkeypatch.setattr("app.config.Settings.is_admin", lambda self, uid: uid == 99)

    ctx = _fsm_ctx(user_id=99)
    await ctx.set_state(ProductEdit.value)
    await ctx.update_data(edit_product_id=1, edit_field="price")

    msg = _MessageStub(text="/cancel", user_id=99, is_admin=True)
    await manager_mod.admin_cancel_by_text(msg, ctx, seeded)

    assert await ctx.get_state() is None
    assert "لغو" in msg.sent["text"]
    assert "قیمت پایه هر کیلوگرم" in msg.sent["text"]
    assert msg.sent["reply_markup"] is not None
    callbacks = _collect_callbacks(msg.sent["reply_markup"])
    assert "admin:edit:1:price" in callbacks


async def test_admin_cancel_in_reject_reason_returns_to_order_detail(seeded, monkeypatch):
    monkeypatch.setattr("app.config.Settings.is_admin", lambda self, uid: uid == 99)

    async with seeded.session() as session:
        order = Order(
            user_id=42,
            status="new",
            total=250_000,
            allocated_grams=250,
            shipping={},
        )
        session.add(order)
        await session.commit()
        oid = order.id

    ctx = _fsm_ctx(user_id=99)
    await ctx.set_state(RejectReason.awaiting_reason)
    await ctx.update_data(pending_reject_order_id=oid)

    msg = _MessageStub(text="انصراف", user_id=99, is_admin=True)
    await manager_mod.admin_cancel_by_text(msg, ctx, seeded)

    assert await ctx.get_state() is None
    assert "لغو" in msg.sent["text"]
    assert f"سفارش #{oid}" in msg.sent["text"]
    callbacks = _collect_callbacks(msg.sent["reply_markup"])
    assert f"admin:pay:app:{oid}" in callbacks


async def test_admin_cancel_in_tracking_note_returns_to_order_detail(seeded, monkeypatch):
    monkeypatch.setattr("app.config.Settings.is_admin", lambda self, uid: uid == 99)

    async with seeded.session() as session:
        order = Order(
            user_id=42,
            status="confirmed",
            total=250_000,
            allocated_grams=250,
            shipping={},
        )
        session.add(order)
        await session.commit()
        oid = order.id

    ctx = _fsm_ctx(user_id=99)
    await ctx.set_state(TrackingNote.awaiting_note)
    await ctx.update_data(status_order_id=oid)

    msg = _MessageStub(text="بازگشت", user_id=99, is_admin=True)
    await manager_mod.admin_cancel_by_text(msg, ctx, seeded)

    assert await ctx.get_state() is None
    assert "لغو" in msg.sent["text"]
    assert f"سفارش #{oid}" in msg.sent["text"]
    callbacks = _collect_callbacks(msg.sent["reply_markup"])
    assert f"admin:pay:app:{oid}" in callbacks


async def test_admin_cancel_in_product_add_all_states_returns_to_admin_menu(seeded, monkeypatch):
    monkeypatch.setattr("app.config.Settings.is_admin", lambda self, uid: uid == 99)

    for state in (
        ProductAdd.name,
        ProductAdd.stock,
        ProductAdd.price,
        ProductAdd.weights,
        ProductAdd.admin_held,
        ProductAdd.image,
    ):
        ctx = _fsm_ctx(user_id=99)
        await ctx.set_state(state)
        msg = _MessageStub(text="/cancel", user_id=99, is_admin=True)
        await manager_mod.admin_cancel_by_text(msg, ctx, seeded)
        assert await ctx.get_state() is None
        assert "لغو" in msg.sent["text"]
        callbacks = _collect_callbacks(msg.sent["reply_markup"])
        assert "admin:products" in callbacks
        assert "admin:orders" in callbacks


async def test_non_admin_cancel_in_admin_state_fails_closed(seeded, monkeypatch):
    monkeypatch.setattr("app.config.Settings.is_admin", lambda self, uid: False)

    ctx = _fsm_ctx(user_id=123)
    await ctx.set_state(ProductEdit.value)
    await ctx.update_data(edit_product_id=1)

    msg = _MessageStub(text="/cancel", user_id=123, is_admin=False)
    await manager_mod.admin_cancel_by_text(msg, ctx, seeded)

    assert await ctx.get_state() is None
    assert texts.ERROR_NOT_ADMIN in msg.sent.get("text", "")


async def test_customer_cancel_in_checkout_and_payment_states_returns_customer_menu():
    for state in (
        Checkout.first_name,
        Checkout.last_name,
        Checkout.phone,
        Checkout.postal_code,
        Checkout.address,
        Checkout.review,
        Checkout.editing,
        Payment.awaiting_receipt,
    ):
        ctx = _fsm_ctx(user_id=42)
        await ctx.set_state(state)
        msg = _MessageStub(text="انصراف", user_id=42, is_admin=False)
        await customer_mod.cancel_by_text(msg, ctx)
        assert await ctx.get_state() is None
        assert "لغو" in msg.sent["text"]
        callbacks = _collect_callbacks(msg.sent["reply_markup"])
        assert kb.MENU_CATALOG in callbacks
        assert kb.MENU_CART in callbacks
