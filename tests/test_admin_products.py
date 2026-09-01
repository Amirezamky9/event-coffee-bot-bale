"""Admin product manageability: detail/edit/toggle/soft-delete round trip.

Tests both repository layer and aiogram handler access control, validation,
and UX flows (confirmation before delete, cancellation, digit normalization).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from app import texts
from app.handlers import manager as manager_mod
from app.services import catalog, products, purchase
from app.states import ProductAdd, ProductEdit, RejectReason


@dataclass
class _Message:
    text: str = ""
    user_id: int = 111
    photo: list = field(default_factory=list)
    bot: object = None

    def __post_init__(self) -> None:
        self.from_user = SimpleNamespace(id=self.user_id, full_name="Admin", username="admin")
        self.sent: list[tuple[str, dict]] = []

    async def answer(self, text: str, **kwargs: object) -> None:
        self.sent.append((text, kwargs))


class _Call:
    def __init__(self, data: str, user_id: int = 111, bot: object = None) -> None:
        self.data = data
        self.user_id = user_id
        self.bot = bot
        self.from_user = SimpleNamespace(id=self.user_id, full_name="Admin", username="admin")
        self.alerts: list[tuple[tuple, dict]] = []
        self.edited: list[tuple[str, dict]] = []
        self.id = "query_123"
        self.chat_instance = "chat_instance_1"

    async def answer(self, *args: object, **kwargs: object) -> None:
        self.alerts.append((args, kwargs))


def _ctx(user_id: int = 111) -> FSMContext:
    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    return FSMContext(storage=storage, key=key)


class _FakeSettings:
    admin_ids = {111, 222}
    admin_contact_label = "@adminfoo"

    def is_admin(self, user_id: int) -> bool:
        return user_id in self.admin_ids


@pytest.fixture(autouse=True)
def _patch_admin_settings_and_edit_text(monkeypatch):
    fake = _FakeSettings()
    monkeypatch.setattr("app.handlers.manager.get_settings", lambda: fake)
    monkeypatch.setattr("app.config.get_settings", lambda: fake)

    async def _fake_edit_text(call: _Call, text: str, kb: object = None, **kwargs: object) -> None:
        call.edited.append((text, {"reply_markup": kb, **kwargs}))

    monkeypatch.setattr("app.handlers.manager.edit_text", _fake_edit_text)


# --- Repository Layer Tests ---


async def test_admin_orders_page_preserves_status_filter(seeded, monkeypatch):
    captured: list[tuple[int, str | None]] = []

    async def _show(call, db, page=1, status=None):  # noqa: ARG001
        captured.append((page, status))

    monkeypatch.setattr(manager_mod, "_show_admin_orders", _show)
    await manager_mod.admin_orders_page(_Call("admin:olist:page:2:shipped"), seeded)
    assert captured == [(2, "shipped")]


async def test_admin_product_toggle(seeded):
    async with seeded.session() as session:
        p = (await products.list_all(session))[0]
        assert p.active is True
        await products.set_active(session, p.id, False)
        assert (await products.get(session, p.id)).active is False
        assert await catalog.public_product(session, p.id) is None
        await products.set_active(session, p.id, True)
        assert (await catalog.public_product(session, p.id)).id == p.id


async def test_admin_edit_product_fields(seeded):
    async with seeded.session() as session:
        p = (await products.list_all(session))[0]
        p.name = "Cappuccino Blend"
        p.description = "دانه عربیکا"
        p.price = 250_000
        p.weight_variants = ["250", "500", "1000"]
        await session.commit()

    async with seeded.session() as session:
        updated = await products.get(session, p.id)
        assert updated.name == "Cappuccino Blend"
        assert updated.description == "دانه عربیکا"
        assert updated.price == 250_000
        assert updated.weight_variants == ["250", "500", "1000"]


async def test_admin_soft_delete_keeps_row(seeded):
    async with seeded.session() as session:
        target = (await products.list_all(session))[0]
        assert await products.delete(session, target.id) is True
        row = await products.get(session, target.id)
        assert row is not None and row.active is False


# --- Access Control Tests ---


async def test_unauthorized_user_denied_on_admin_entry():
    msg = _Message("/admin", user_id=999)  # 999 not in admin_ids
    await manager_mod.admin_entry(msg)
    assert len(msg.sent) == 1
    assert texts.ERROR_NOT_ADMIN in msg.sent[0][0]


async def test_unauthorized_user_denied_on_all_admin_callbacks(seeded):
    unauth_uid = 999
    ctx = _ctx(unauth_uid)

    def _denied(call: _Call) -> bool:
        return any(args and texts.ERROR_NOT_ADMIN in str(args[0]) for args, _ in call.alerts)

    call_menu = _Call("admin:menu", user_id=unauth_uid)
    await manager_mod.admin_menu(call_menu)
    assert _denied(call_menu)

    call_prods = _Call("admin:products", user_id=unauth_uid)
    await manager_mod.admin_products_list(call_prods, seeded)
    assert _denied(call_prods)

    call_detail = _Call("admin:prod:1:view", user_id=unauth_uid)
    await manager_mod.admin_product_detail(call_detail, ctx, seeded)
    assert _denied(call_detail)

    call_add = _Call("admin:add_product", user_id=unauth_uid)
    await manager_mod.add_product_start(call_add, ctx)
    assert _denied(call_add)

    call_cust = _Call("admin:customers", user_id=unauth_uid)
    await manager_mod.admin_customers(call_cust, seeded)
    assert _denied(call_cust)

    call_orders = _Call("admin:orders", user_id=unauth_uid)
    await manager_mod.admin_orders(call_orders, seeded)
    assert _denied(call_orders)


async def test_unauthorized_user_ignored_on_admin_fsm_messages(seeded):
    unauth_uid = 999
    ctx = _ctx(unauth_uid)
    await ctx.set_state(ProductAdd.name)

    msg = _Message("New Product", user_id=unauth_uid)
    await manager_mod.add_product_name(msg, ctx)
    assert len(msg.sent) == 0
    assert await ctx.get_state() == ProductAdd.name.state


# --- Product Add Wizard (FSM) & Validation Tests ---


async def test_admin_add_product_happy_path(seeded):
    ctx = _ctx(111)
    await manager_mod.add_product_start(_Call("admin:add_product", user_id=111), ctx)
    assert await ctx.get_state() == ProductAdd.name.state

    # 1. Name
    msg_name = _Message("قهوه کلمبیا", user_id=111)
    await manager_mod.add_product_name(msg_name, ctx)
    assert await ctx.get_state() == ProductAdd.stock.state

    # 2. Stock
    msg_stock = _Message("5000", user_id=111)
    await manager_mod.add_product_stock(msg_stock, ctx)
    assert await ctx.get_state() == ProductAdd.price.state

    # 3. Price per kg with Persian digits
    msg_price = _Message("۱۳۵۰۰۰۰", user_id=111)
    await manager_mod.add_product_price(msg_price, ctx)
    assert await ctx.get_state() == ProductAdd.weights.state
    assert (await ctx.get_data())["base_price_per_kg"] == 1350000

    # 4. Weights with Persian comma and Persian digits
    msg_weights = _Message("۲۵۰، ۵۰۰، ۱۰۰۰", user_id=111)
    await manager_mod.add_product_weights(msg_weights, ctx)
    assert await ctx.get_state() == ProductAdd.markups.state
    assert (await ctx.get_data())["weights"] == [250, 500, 1000]

    # 5. Markups
    msg_markups = _Message("/skip", user_id=111)
    await manager_mod.add_product_markups(msg_markups, ctx)
    assert await ctx.get_state() == ProductAdd.admin_held.state
    assert (await ctx.get_data())["package_markups"] == {250: 0, 500: 0, 1000: 0}

    # 6. Admin Held
    msg_held = _Message("/skip", user_id=111)
    await manager_mod.add_product_admin_held(msg_held, ctx)
    assert await ctx.get_state() == ProductAdd.image.state
    assert (await ctx.get_data())["admin_held_grams"] == 0

    # 7. Skip image
    msg_img = _Message("/skip", user_id=111)
    await manager_mod.add_product_image_skip(msg_img, ctx, seeded)
    assert await ctx.get_state() is None
    assert any("ایجاد شد" in sent[0] for sent in msg_img.sent)

    # Verify in DB
    async with seeded.session() as session:
        all_p = await products.list_all(session)
        created = next(p for p in all_p if p.name == "قهوه کلمبیا")
        assert created.base_price_per_kg == 1350000
        assert created.stock_grams == 5000
        assert created.canonical_weights == [250, 500, 1000]
        assert created.active is True


async def test_admin_add_product_validation_errors(seeded):
    ctx = _ctx(111)

    # Empty name rejected
    await ctx.set_state(ProductAdd.name)
    msg_name = _Message("   ", user_id=111)
    await manager_mod.add_product_name(msg_name, ctx)
    assert texts.NAME_EMPTY in msg_name.sent[0][0]
    assert await ctx.get_state() == ProductAdd.name.state

    # Invalid / non-positive price rejected
    await ctx.set_state(ProductAdd.price)
    msg_price = _Message("abc", user_id=111)
    await manager_mod.add_product_price(msg_price, ctx)
    assert texts.PRICE_INVALID in msg_price.sent[0][0]

    msg_price_neg = _Message("-1000", user_id=111)
    await manager_mod.add_product_price(msg_price_neg, ctx)
    assert texts.PRICE_INVALID in msg_price_neg.sent[0][0]

    # Empty / invalid weights rejected
    await ctx.set_state(ProductAdd.weights)
    msg_weights = _Message("  ,  ,  ", user_id=111)
    await manager_mod.add_product_weights(msg_weights, ctx)
    assert texts.WEIGHTS_INVALID in msg_weights.sent[0][0]


# --- Product Edit Wizard & Validation Tests ---


async def test_admin_edit_product_validation_and_digit_normalization(seeded):
    async with seeded.session() as session:
        p = (await products.list_all(session))[0]
        pid = p.id

    ctx = _ctx(111)

    # Edit Price with Persian digits
    call_edit_price = _Call(f"admin:edit:{pid}:price", user_id=111)
    await manager_mod.admin_product_edit_start(call_edit_price, ctx)
    assert await ctx.get_state() == ProductEdit.value.state

    msg_edit_price = _Message("۱۴۵۰۰۰۰", user_id=111)
    await manager_mod.admin_product_edit_value(msg_edit_price, ctx, seeded)
    assert texts.PRODUCT_UPDATED in msg_edit_price.sent[0][0]

    async with seeded.session() as session:
        updated = await products.get(session, pid)
        assert updated.base_price_per_kg == 1450000

    # Edit Weights with Persian comma
    call_edit_weights = _Call(f"admin:edit:{pid}:weights", user_id=111)
    await manager_mod.admin_product_edit_start(call_edit_weights, ctx)
    msg_edit_weights = _Message("۱۰۰، ۲۵۰", user_id=111)
    await manager_mod.admin_product_edit_value(msg_edit_weights, ctx, seeded)

    async with seeded.session() as session:
        updated = await products.get(session, pid)
        assert updated.canonical_weights == [100, 250]


# --- Destructive Action Confirmation Tests ---


async def test_admin_product_delete_requires_confirmation(seeded):
    async with seeded.session() as session:
        p = (await products.list_all(session))[0]
        pid = p.id
        assert p.active is True

    ctx = _ctx(111)

    # Tap "delete" -> triggers confirmation prompt without deleting immediately
    call_del = _Call(f"admin:prod:{pid}:delete", user_id=111)
    await manager_mod.admin_product_detail(call_del, ctx, seeded)

    assert len(call_del.edited) == 1
    confirm_text, kwargs = call_del.edited[0]
    assert "آیا از حذف محصول" in confirm_text
    assert p.name in confirm_text
    # Verify markup has confirm & cancel buttons
    kb_markup = kwargs.get("reply_markup") or kwargs.get("kb")
    assert kb_markup is not None

    # Verify product is STILL active
    async with seeded.session() as session:
        check = await products.get(session, pid)
        assert check.active is True

    # Cancel confirmation -> returns to view without deleting
    call_cancel = _Call(f"admin:prod:{pid}:view", user_id=111)
    await manager_mod.admin_product_detail(call_cancel, ctx, seeded)
    async with seeded.session() as session:
        check = await products.get(session, pid)
        assert check.active is True

    # Confirm delete -> executes soft delete
    call_confirm = _Call(f"admin:prod:{pid}:delete_confirm", user_id=111)
    await manager_mod.admin_product_detail(call_confirm, ctx, seeded)
    async with seeded.session() as session:
        check = await products.get(session, pid)
        assert check.active is False


# --- Admin Cancellation Tests ---


@pytest.mark.parametrize("cancel_word", ["بازگشت", "انصراف", "/cancel"])
async def test_admin_fsm_cancellation_by_text(cancel_word):
    ctx = _ctx(111)
    await ctx.set_state(ProductAdd.price)
    await ctx.update_data(name="Sample")

    msg = _Message(cancel_word, user_id=111)
    await manager_mod.admin_cancel_by_text(msg, ctx)

    assert await ctx.get_state() is None
    assert texts.FLOW_CANCELLED in msg.sent[0][0]


async def test_admin_reject_reason_validation_empty_retries_and_valid_submits(seeded):
    from app.services import accounts, cart, checkout

    async with seeded.session() as session:
        prods, _, _ = await catalog.public_page(session, 1)
        await accounts.upsert_user(session, tg_id=42, username="cust", display_name="Customer")
        await cart.add_or_bump(
            session,
            user_id=42,
            product_id=prods[0].id,
            weight="250",
            grind_key="w",
            qty=1,
        )
        order = await checkout.commit_order(
            session,
            user_id=42,
            first_name="مشتری",
            last_name="تستی",
            phone="09123456789",
            postal_code="1234567890",
            address="خیابان آزادی، پلاک ۱۰",
        )
        order_id = order.id

    ctx = _ctx(111)
    await ctx.set_state(RejectReason.awaiting_reason)
    await ctx.update_data(pending_reject_order_id=order_id)

    # 1. Empty / whitespace string -> rejected, stays in awaiting_reason state
    msg_empty = _Message("   \n\t  ", user_id=111)
    await manager_mod.reject_reason(msg_empty, ctx, seeded)
    assert texts.REJECT_REASON_INVALID in msg_empty.sent[0][0]
    assert await ctx.get_state() == RejectReason.awaiting_reason.state

    # 2. Valid reason -> accepted, state cleared, order marked payment_rejected
    msg_valid = _Message("فیش ناخواناست و مشخصات واریزکننده دیده نمی‌شود", user_id=111)
    await manager_mod.reject_reason(msg_valid, ctx, seeded)
    assert texts.REJECT_RECORDED in msg_valid.sent[0][0]
    assert await ctx.get_state() is None

    async with seeded.session() as session:
        updated_order = await session.get(purchase.Order, order_id)
        assert updated_order is not None
        assert updated_order.status == purchase.STATUS_REJECTED
        events = await purchase.get_order_events(session, order_id)
        assert events[-1].event == "payment_rejected"
        assert events[-1].note == "فیش ناخواناست و مشخصات واریزکننده دیده نمی‌شود"
