"""Tests for Increment 11: Order tracking updates, timeline/status communication,
admin order detail enhancements, and non-destructive customer notifications.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from app.db.models import Order
from app.handlers import customer as customer_mod
from app.handlers import manager as manager_mod
from app.services import accounts, cart, catalog, checkout, purchase


class _RecordingBot:
    def __init__(self) -> None:
        self.sent_messages: list[dict[str, object]] = []

    async def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: object = None,
        **kwargs: object,
    ) -> SimpleNamespace:
        self.sent_messages.append(
            {"chat_id": chat_id, "text": text, "reply_markup": reply_markup}
        )
        return SimpleNamespace(message_id=999)


class _FailingBot:
    async def send_message(self, *args: object, **kwargs: object) -> None:
        raise RuntimeError("Telegram API Error: Bot was blocked by the user")


def _fake_admin_call(data: str, user_id: int = 111, bot: object = None) -> MagicMock:
    call = MagicMock()
    call.data = data
    call.from_user = MagicMock()
    call.from_user.id = user_id
    call.from_user.username = f"admin_{user_id}"
    call.from_user.full_name = f"Admin {user_id}"
    call.from_user.display_name = f"Admin {user_id}"
    call.message = MagicMock()
    call.message.message_id = 500
    call.message.chat = MagicMock()
    call.message.chat.id = user_id
    call.bot = bot or _RecordingBot()
    call.answer = AsyncMock()
    return call


def _fake_admin_message(text: str, user_id: int = 111, bot: object = None) -> MagicMock:
    msg = MagicMock()
    msg.text = text
    msg.from_user = MagicMock()
    msg.from_user.id = user_id
    msg.from_user.username = f"admin_{user_id}"
    msg.from_user.full_name = f"Admin {user_id}"
    msg.from_user.display_name = f"Admin {user_id}"
    msg.message_id = 600
    msg.chat = MagicMock()
    msg.chat.id = user_id
    msg.bot = bot or _RecordingBot()
    msg.answer = AsyncMock()
    return msg


async def _seed_user_and_order(seeded, user_id: int = 100) -> int:
    async with seeded.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        product = products[0]
        await accounts.upsert_user(
            session, tg_id=user_id, username="customer", display_name="تست مشتری"
        )
        await cart.add_or_bump(
            session, user_id=user_id, product_id=product.id, weight="250", grind_key="w", qty=1
        )
        order = await checkout.commit_order(
            session,
            user_id=user_id,
            first_name="علی",
            last_name="محمدی",
            phone="09123456789",
            postal_code="1234567890",
            address="خیابان آزادی",
        )
        return order.id


async def _fsm(user_id: int = 111, data: dict[str, object] | None = None):
    from aiogram.fsm.context import FSMContext
    from aiogram.fsm.storage.base import StorageKey
    from aiogram.fsm.storage.memory import MemoryStorage

    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    ctx = FSMContext(storage=storage, key=key)
    if data:
        await ctx.update_data(**data)
    return ctx


async def test_admin_set_status_notifies_customer_with_actionable_persian_message(
    seeded, monkeypatch
):
    """When admin changes status to 'shipped', order.user_id gets a Persian notification."""
    bot = _RecordingBot()
    order_id = await _seed_user_and_order(seeded, user_id=201)
    call = _fake_admin_call("admin:setstatus:shipped", user_id=111, bot=bot)
    ctx = await _fsm(user_id=111, data={"status_order_id": order_id})

    monkeypatch.setattr(manager_mod, "_is_admin", lambda uid: True)
    monkeypatch.setattr(manager_mod, "edit_text", AsyncMock())

    await manager_mod.admin_set_status(call, ctx, seeded)

    # Customer 201 must receive exactly one notification about order status
    assert len(bot.sent_messages) == 1
    sent = bot.sent_messages[0]
    assert sent["chat_id"] == 201
    assert str(order_id) in str(sent["text"])
    assert "ارسال شد" in str(sent["text"])
    # Must never expose raw internal status key
    assert "shipped" not in str(sent["text"])


async def test_admin_set_tracking_note_notifies_customer(seeded, monkeypatch):
    """When admin sets a tracking note, order.user_id receives a scoped notification."""
    bot = _RecordingBot()
    order_id = await _seed_user_and_order(seeded, user_id=202)
    msg = _fake_admin_message("کد رهگیری پست: 987654321", user_id=111, bot=bot)
    ctx = await _fsm(user_id=111, data={"status_order_id": order_id})

    monkeypatch.setattr(manager_mod, "_is_admin", lambda uid: True)
    monkeypatch.setattr(manager_mod, "cleanup_prompt", AsyncMock())

    await manager_mod.admin_tracking_note_text(msg, ctx, seeded)

    assert len(bot.sent_messages) == 1
    sent = bot.sent_messages[0]
    assert sent["chat_id"] == 202
    assert "987654321" in str(sent["text"])
    assert str(order_id) in str(sent["text"])


async def test_admin_notification_failure_is_non_destructive(seeded, monkeypatch):
    """If the customer blocked the bot, status update and DB audit events still commit cleanly."""
    failing_bot = _FailingBot()
    order_id = await _seed_user_and_order(seeded, user_id=203)
    call = _fake_admin_call("admin:setstatus:confirmed", user_id=111, bot=failing_bot)
    ctx = await _fsm(user_id=111, data={"status_order_id": order_id})

    monkeypatch.setattr(manager_mod, "_is_admin", lambda uid: True)
    monkeypatch.setattr(manager_mod, "edit_text", AsyncMock())

    # Handler must not raise exception
    await manager_mod.admin_set_status(call, ctx, seeded)

    async with seeded.session() as session:
        order = await session.get(Order, order_id)
        assert order is not None
        assert order.status == "confirmed"
        events = await purchase.get_order_events(session, order_id)
        assert any(e.event == "status:confirmed" for e in events)


async def test_admin_order_detail_shows_contact_receipt_and_payment_state(seeded, monkeypatch):
    """Admin order detail shows user contact info, payment state, receipt indicator and events."""
    order_id = await _seed_user_and_order(seeded, user_id=204)
    async with seeded.session() as session:
        await purchase.save_receipt(
            session, order_id=order_id, file_id="receipt_file_123", unique_id="u123"
        )

    call = _fake_admin_call(f"admin:order:{order_id}", user_id=111)
    ctx = await _fsm(user_id=111)

    captured: list[str] = []

    async def _capture_edit(call, text, kb=None):
        captured.append(text)

    monkeypatch.setattr(manager_mod, "_is_admin", lambda uid: True)
    monkeypatch.setattr(manager_mod, "edit_text", _capture_edit)

    await manager_mod.admin_order_detail(call, ctx, seeded)

    assert len(captured) == 1
    body = captured[0]
    assert "سفارش #" + str(order_id) in body
    assert "علی محمدی" in body
    assert "09123456789" in body
    assert "در انتظار پرداخت" in body
    assert "فیش پرداخت" in body or "ثبت سفارش" in body
    # Payment receipt indicator/count
    assert "فیش" in body


async def test_customer_order_timeline_and_next_action_clarity(seeded, monkeypatch):
    """Customer order tracking shows clear status, timeline and next action."""
    order_id = await _seed_user_and_order(seeded, user_id=205)

    call = MagicMock()
    call.data = f"my:detail:{order_id}"
    call.from_user = SimpleNamespace(id=205)

    captured: list[str] = []

    async def _capture_edit(c, text, kb=None):
        captured.append(text)

    monkeypatch.setattr(customer_mod, "edit_text", _capture_edit)

    await customer_mod.my_order_detail(call, seeded)

    assert len(captured) == 1
    body = captured[0]
    assert "در انتظار پرداخت" in body
    assert "روند سفارش" in body
    # Must not contain internal keys
    assert "payment_rejected" not in body
    assert "status:" not in body
