"""F2 regression: /cancel (and typed «انصراف») clears the FSM mid-flow.

Handlers are called directly with a plain Message stub. No Telegram mock is
needed because on_cancel / cancel_by_text only touch FSMContext + message.answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from app.handlers.customer import cancel_by_text, on_cancel
from app.handlers.manager import admin_cancel_by_text
from app.states import Checkout, Payment, ProductAdd, ProductEdit, RejectReason, TrackingNote


@dataclass
class _Message:
    from_user: object
    text: str
    bot: object = None
    chat: object = None

    async def answer(self, text: str, **kwargs: object) -> None:
        self.sent = {"text": text, **kwargs}


def _ctx(user_id: int = 42) -> FSMContext:
    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    return FSMContext(storage=storage, key=key)


async def test_cancel_command_clears_checkout_state():
    ctx = _ctx()
    await ctx.set_state(Checkout.phone)
    await ctx.update_data(first_name="علی")
    msg = _Message(from_user=SimpleNamespace(id=42), text="/cancel")
    await on_cancel(msg, ctx)
    assert await ctx.get_state() is None


async def test_cancel_command_clears_payment_state():
    ctx = _ctx()
    await ctx.set_state(Payment.awaiting_receipt)
    msg = _Message(from_user=SimpleNamespace(id=42), text="/cancel")
    await on_cancel(msg, ctx)
    assert await ctx.get_state() is None


async def test_cancel_command_clears_admin_reject_reason_state():
    ctx = _ctx()
    await ctx.set_state(RejectReason.awaiting_reason)
    msg = _Message(from_user=SimpleNamespace(id=42), text="/cancel")
    await on_cancel(msg, ctx)
    assert await ctx.get_state() is None


async def test_typed_back_clears_checkout_state():
    ctx = _ctx()
    await ctx.set_state(Checkout.address)
    msg = _Message(from_user=SimpleNamespace(id=42), text="بازگشت")
    await cancel_by_text(msg, ctx)
    assert await ctx.get_state() is None


async def test_typed_cancel_word_clears_checkout_state():
    ctx = _ctx()
    await ctx.set_state(Checkout.postal_code)
    msg = _Message(from_user=SimpleNamespace(id=42), text="انصراف")
    await cancel_by_text(msg, ctx)
    assert await ctx.get_state() is None


async def test_cancel_sends_confirmation_with_home_menu():
    ctx = _ctx()
    await ctx.set_state(Checkout.first_name)
    msg = _Message(from_user=SimpleNamespace(id=42), text="/cancel")
    await on_cancel(msg, ctx)
    assert "لغو" in msg.sent["text"]
    assert msg.sent["reply_markup"] is not None


async def test_admin_cancel_by_text_in_all_admin_states(monkeypatch):
    from app.config import get_settings

    # Ensure user 99 is admin
    settings = get_settings()
    monkeypatch.setattr(settings, "bale_admin_ids", "99")

    for state in (
        ProductAdd.name,
        ProductAdd.stock,
        ProductAdd.price,
        ProductAdd.weights,
        ProductAdd.admin_held,
        ProductAdd.image,
        ProductEdit.value,
        RejectReason.awaiting_reason,
        TrackingNote.awaiting_note,
    ):
        ctx = _ctx(user_id=99)
        await ctx.set_state(state)
        msg = _Message(from_user=SimpleNamespace(id=99), text="انصراف")
        await admin_cancel_by_text(msg, ctx)
        assert await ctx.get_state() is None
        assert "لغو" in msg.sent["text"]
        assert msg.sent["reply_markup"] is not None
