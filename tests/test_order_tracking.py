"""O1 customer order tracking + C2 payment-limit handler guard.

Handlers route through ``edit_text`` imported into customer's module
namespace, so tests patch ``customer_mod.edit_text`` with a recorder to
capture the rendered body. Payments arrive as photo messages, so the FSM
picture is exercised with a real MemoryStorage context.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.db.models import Order
from app.handlers import customer as customer_mod
from app.services import accounts, cart, catalog, checkout
from app.services import purchase as purchase_svc
from app.states import Payment


class _QuietCall:
    """Minimal CallbackQuery stand-in: from_user + answer + bot."""

    def __init__(self, data: str, user_id: int = 42) -> None:
        self.data = data
        self.from_user = SimpleNamespace(id=user_id)
        self.bot = None
        self.alerts: list[tuple[tuple, dict]] = []

    async def answer(self, *args: object, **kwargs: object) -> None:
        self.alerts.append((args, kwargs))


def _make_call(data: str, user_id: int = 42) -> _QuietCall:
    return _QuietCall(data, user_id=user_id)


async def _make_order(seeded, user_id: int = 42) -> int:
    async with seeded.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        await accounts.upsert_user(session, tg_id=user_id, username="t", display_name="Test")
        await cart.add_or_bump(
            session,
            user_id=user_id,
            product_id=products[0].id,
            weight="250",
            grind_key="w",
            qty=1,
        )
        order = await checkout.commit_order(
            session,
            user_id=user_id,
            first_name="علی",
            last_name="محمدی",
            phone="09123456789",
            postal_code="1234567890",
            address="خیابان آزادی، پلاک ۵",
        )
        return order.id


def _capture_edit_text(monkeypatch, bodies: list[str]):
    async def _capture(call, text, kb=None, **kwargs):  # noqa: ARG001
        bodies.append(text)

    monkeypatch.setattr(customer_mod, "edit_text", _capture)


# --- O1: customer order list + detail -----------------------------------------

async def test_my_orders_lists_only_own_with_status_label(seeded, monkeypatch):
    await _make_order(seeded, user_id=1)
    await _make_order(seeded, user_id=1)
    await _make_order(seeded, user_id=2)  # another customer — must not appear

    bodies: list[str] = []
    _capture_edit_text(monkeypatch, bodies)
    await customer_mod.my_orders(_make_call("menu:orders", user_id=1), seeded)

    assert bodies, "edit_text never called"
    body = bodies[0]
    assert "سفارش‌های من" in body
    # 'new' must be shown with its Persian label
    assert "در انتظار پرداخت" in body
    # the other user's order must not be listed
    assert "#3" not in body


async def test_my_orders_empty_state(seeded, monkeypatch):
    bodies: list[str] = []
    _capture_edit_text(monkeypatch, bodies)
    await customer_mod.my_orders(_make_call("menu:orders", user_id=1), seeded)
    assert bodies and "سفارش" in bodies[0]


async def test_order_detail_timeline_contains_status_note(seeded, monkeypatch):
    order_id = await _make_order(seeded)
    async with seeded.session() as session:
        await purchase_svc.change_status(
            session,
            order_id,
            "shipped",
            tracking_note="تحویل اداره پست شد، کد رهگیری: 123456",
        )

    bodies: list[str] = []
    _capture_edit_text(monkeypatch, bodies)
    await customer_mod.my_order_detail(_make_call(f"my:detail:{order_id}"), seeded)

    assert bodies, "edit_text never called"
    body = bodies[0]
    assert "جزئیات سفارش" in body
    # the tracking note shows prominently
    assert "تحویل اداره پست شد، کد رهگیری: 123456" in body
    assert "ارسال شد" in body  # Persian label for 'shipped'
    assert "روند سفارش" in body  # timeline section


async def test_order_detail_refuses_other_users_order(seeded):
    order_id = await _make_order(seeded, user_id=1)
    call = _make_call(f"my:detail:{order_id}", user_id=99)  # different customer
    await customer_mod.my_order_detail(call, seeded)
    assert call.alerts  # answered with an alert, not rendered


# --- C2: payment-limit handler guards -----------------------------------------

def _fsm(user_id: int = 42):
    from aiogram.fsm.context import FSMContext
    from aiogram.fsm.storage.base import StorageKey
    from aiogram.fsm.storage.memory import MemoryStorage

    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    ctx = FSMContext(storage=storage, key=key)
    return ctx


async def test_payment_photo_third_receipt_refused(seeded, monkeypatch):
    order_id = await _make_order(seeded, user_id=42)
    async with seeded.session() as session:
        await purchase_svc.save_receipt(session, order_id=order_id, file_id="f1", unique_id=None)
        await purchase_svc.save_receipt(session, order_id=order_id, file_id="f2", unique_id=None)

    ctx = _fsm(user_id=42)
    await ctx.set_state(Payment.awaiting_receipt)
    await ctx.update_data(order_id=order_id)

    sent: list[str] = []

    async def _answer(text: str, **kwargs: object) -> None:
        sent.append(text)

    msg = SimpleNamespace(
        text="",
        from_user=SimpleNamespace(id=42),
        photo=[SimpleNamespace(file_id="file3", file_unique_id="u3")],
        bot=None,  # notify admins short-circuits
        answer=_answer,
    )
    monkeypatch.setattr(
        customer_mod,
        "get_settings",
        lambda: SimpleNamespace(admin_contact_label="@admin", card_number="", card_holder=""),
    )
    await customer_mod.payment_photo(msg, ctx, seeded)

    assert sent, "limit message not sent"
    assert "حداکثر ۲ بار ارسال فیش" in sent[0]
    # state cleared, no further photo accepted
    assert await ctx.get_state() is None


async def test_payment_photo_second_receipt_saves_and_hints(seeded, monkeypatch):
    order_id = await _make_order(seeded, user_id=42)
    ctx = _fsm(user_id=42)
    await ctx.set_state(Payment.awaiting_receipt)
    await ctx.update_data(order_id=order_id)

    sent: list[str] = []

    async def _answer(text: str, **kwargs: object) -> None:
        sent.append(text)

    msg = SimpleNamespace(
        text="",
        from_user=SimpleNamespace(id=42),
        photo=[SimpleNamespace(file_id="f1", file_unique_id="u1")],
        bot=None,
        answer=_answer,
    )
    monkeypatch.setattr(
        customer_mod,
        "get_settings",
        lambda: SimpleNamespace(admin_contact_label="@admin", card_number="", card_holder=""),
    )
    await customer_mod.payment_photo(msg, ctx, seeded)

    assert sent, "no reply message"
    # first upload: 2 attempts total, 1 used → hint shows 1 left
    assert "شانس ارسال باقی‌مانده: 1" in sent[-1]
    async with seeded.session() as session:
        assert await purchase_svc.receipt_count(session, order_id) == 1


async def test_payment_resubmit_refused_at_limit(seeded):
    order_id = await _make_order(seeded, user_id=42)
    async with seeded.session() as session:
        # Move order to rejected first
        await purchase_svc.reject_payment(session, order_id, "reject 1")
        await purchase_svc.save_receipt(session, order_id=order_id, file_id="f1", unique_id=None)
        await purchase_svc.save_receipt(session, order_id=order_id, file_id="f2", unique_id=None)

    ctx = _fsm(user_id=42)
    await ctx.set_state(Payment.awaiting_receipt)

    call = _make_call(f"payment:resubmit:{order_id}", user_id=42)
    call.bot = None  # _notify_admins_resubmit short-circuits
    await customer_mod.payment_resubmit(call, ctx, seeded)

    # refused: FSM unchanged, order stays rejected, alert sent
    assert await ctx.get_state() == Payment.awaiting_receipt
    async with seeded.session() as session:
        assert (await session.get(Order, order_id)).status == purchase_svc.STATUS_REJECTED
    assert any(customer_mod.texts.RESUBMIT_UNAVAILABLE in str(a) for a in call.alerts)


async def test_payment_resubmit_ownership_guard(seeded, monkeypatch):
    # order belongs to user 42
    order_id = await _make_order(seeded, user_id=42)
    async with seeded.session() as session:
        await purchase_svc.reject_payment(session, order_id, "blurry photo")

    notified: list[int] = []

    async def _fake_notify(call, db, oid):  # noqa: ARG001
        notified.append(oid)

    monkeypatch.setattr(customer_mod, "_notify_admins_resubmit", _fake_notify)

    # user 99 tries to trigger resubmit for user 42's order
    call_bad_user = _make_call(f"payment:resubmit:{order_id}", user_id=99)
    ctx_bad = _fsm(user_id=99)
    await customer_mod.payment_resubmit(call_bad_user, ctx_bad, seeded)

    assert not notified, "admin must not be notified on unauthorized resubmit"
    assert await ctx_bad.get_state() is None
    assert any(customer_mod.texts.RESUBMIT_UNAVAILABLE in str(a) for a in call_bad_user.alerts)
    async with seeded.session() as session:
        order = await session.get(Order, order_id)
        assert order is not None
        assert order.status == purchase_svc.STATUS_REJECTED


async def test_payment_resubmit_status_guard_non_rejected(seeded, monkeypatch):
    order_id = await _make_order(seeded, user_id=42)
    # Order is in 'new' (not payment_rejected)

    notified: list[int] = []

    async def _fake_notify(call, db, oid):  # noqa: ARG001
        notified.append(oid)

    monkeypatch.setattr(customer_mod, "_notify_admins_resubmit", _fake_notify)

    call = _make_call(f"payment:resubmit:{order_id}", user_id=42)
    ctx = _fsm(user_id=42)
    await customer_mod.payment_resubmit(call, ctx, seeded)

    assert not notified, "admin must not be notified when order is not rejected"
    assert await ctx.get_state() is None
    assert any(customer_mod.texts.RESUBMIT_UNAVAILABLE in str(a) for a in call.alerts)
    async with seeded.session() as session:
        order = await session.get(Order, order_id)
        assert order is not None
        assert order.status == "new"


async def test_payment_resubmit_success_notifies_once_and_mutates(seeded, monkeypatch):
    order_id = await _make_order(seeded, user_id=42)
    async with seeded.session() as session:
        await purchase_svc.reject_payment(session, order_id, "blurry photo")

    notified: list[int] = []

    async def _fake_notify(call, db, oid):  # noqa: ARG001
        notified.append(oid)

    monkeypatch.setattr(customer_mod, "_notify_admins_resubmit", _fake_notify)

    bodies: list[str] = []
    _capture_edit_text(monkeypatch, bodies)

    call = _make_call(f"payment:resubmit:{order_id}", user_id=42)
    ctx = _fsm(user_id=42)
    await customer_mod.payment_resubmit(call, ctx, seeded)

    assert len(notified) == 1
    assert notified[0] == order_id
    assert await ctx.get_state() == Payment.awaiting_receipt
    assert (await ctx.get_data())["order_id"] == order_id
    assert bodies
    async with seeded.session() as session:
        order = await session.get(Order, order_id)
        assert order is not None
        assert order.status == "new"



async def test_show_help_callback_edits_to_full_help(monkeypatch):
    bodies: list[str] = []
    keyboards_used = []

    async def _capture(call, text, kb=None, **kwargs):  # noqa: ARG001
        bodies.append(text)
        keyboards_used.append(kb)

    monkeypatch.setattr(customer_mod, "edit_text", _capture)
    call = _make_call("menu:help", user_id=42)
    await customer_mod.show_help(call)

    assert bodies, "edit_text was not called"
    assert "راهنمای فروشگاه قهوه EVENT" in bodies[0]
    assert "نحوه سفارش" in bodies[0]
    assert keyboards_used[0] is not None
    btns = [
        (btn.text, btn.callback_data)
        for row in keyboards_used[0].inline_keyboard
        for btn in row
    ]
    assert ("☕ مشاهده محصولات", "menu:catalog") in btns
    assert ("🏠 منوی اصلی", "nav:home") in btns
