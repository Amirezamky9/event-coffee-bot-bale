"""Dispatcher replay for the Increment 4A card-to-card receipt flow."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.methods import (
    AnswerCallbackQuery,
    DeleteMessage,
    EditMessageCaption,
    EditMessageText,
    SendMessage,
    SendPhoto,
)
from aiogram.types import Update
from sqlalchemy import select

from app import texts
from app.bot import build_dispatcher
from app.db.models import Order, OrderEvent
from app.services import accounts, cart, catalog, checkout, purchase
from app.states import Payment

ADMIN_ID = 66881162
CUSTOMER_ID = 99887766
OTHER_CUSTOMER_ID = 77889900
BOT_ID = 1275588422


class _ReplaySession(BaseSession):
    """Offline Bale adapter that models media-message edit semantics."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._message_id = 100
        self.photo_message_ids: set[int] = set()

    async def make_request(
        self, bot: Bot, method: Any, timeout: int | None = None  # noqa: ASYNC109
    ) -> Any:
        call = method.model_dump(exclude_none=True)
        self.calls.append((method.__api_method__, call))
        if isinstance(method, (AnswerCallbackQuery, DeleteMessage)):
            return True
        if isinstance(method, EditMessageText) and method.message_id in self.photo_message_ids:
            raise TelegramBadRequest(method=method, message="message cannot be edited")
        if isinstance(method, (SendMessage, EditMessageText, EditMessageCaption, SendPhoto)):
            self._message_id += 1
            message = {
                "message_id": self._message_id,
                "date": 1_700_000_001,
                "chat": {"id": method.chat_id, "type": "private"},
                "from": {"id": BOT_ID, "is_bot": True, "first_name": "Replay Bot"},
            }
            if isinstance(method, SendPhoto):
                self.photo_message_ids.add(self._message_id)
                message.update(
                    {
                        "photo": [
                            {
                                "file_id": method.photo.file_id
                                if hasattr(method.photo, "file_id")
                                else str(method.photo),
                                "file_unique_id": "receipt-unique",
                                "width": 100,
                                "height": 100,
                            }
                        ],
                        "caption": method.caption,
                        "reply_markup": (
                            method.reply_markup.model_dump() if method.reply_markup else None
                        ),
                    }
                )
            elif isinstance(method, EditMessageCaption):
                message.update({"caption": method.caption, "reply_markup": None})
            else:
                message.update(
                    {
                        "text": method.text,
                        "reply_markup": (
                            method.reply_markup.model_dump() if method.reply_markup else None
                        ),
                    }
                )
            return message
        raise AssertionError(f"unexpected Bale method: {method.__api_method__}")

    async def stream_content(
        self,
        url: str,
        headers: dict[str, Any] | None = None,
        request_timeout: int = 30,
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ) -> Any:
        raise AssertionError("replay must not download content")
        yield b""

    async def close(self) -> None:
        return None


def _bot(session: _ReplaySession) -> Bot:
    return Bot("1275588422:AA_replay_token", session=session)


def _message(user_id: int, *, photo: bool = False, text: str | None = None) -> Update:
    payload: dict[str, Any] = {
        "update_id": 100 + user_id,
        "message": {
            "message_id": 10,
            "date": 1_700_000_000,
            "chat": {"id": user_id, "type": "private"},
            "from": {"id": user_id, "is_bot": False, "first_name": "Replay User"},
        },
    }
    if text is not None:
        payload["message"]["text"] = text
    if photo:
        payload["message"].update(
            {
                "photo": [
                    {
                        "file_id": "receipt-in",
                        "file_unique_id": "receipt-in-unique",
                        "width": 100,
                        "height": 100,
                    }
                ]
            }
        )
    return Update.model_validate(payload)


def _callback(user_id: int, data: str, *, photo: bool = False) -> Update:
    message: dict[str, Any] = {
        "message_id": 10,
        "date": 1_700_000_000,
        "chat": {"id": ADMIN_ID if photo else user_id, "type": "private"},
        "from": {"id": BOT_ID, "is_bot": True, "first_name": "Replay Bot"},
    }
    if photo:
        message["photo"] = [
            {
                "file_id": "receipt-admin",
                "file_unique_id": "receipt-admin-unique",
                "width": 100,
                "height": 100,
            }
        ]
        message["caption"] = "receipt"
    else:
        message["text"] = "admin"
    return Update.model_validate(
        {
            "update_id": 200 + user_id,
            "callback_query": {
                "id": f"callback-{user_id}-{data}",
                "from": {"id": user_id, "is_bot": False, "first_name": "Replay User"},
                "chat_instance": "replay",
                "data": data,
                "message": message,
            },
        }
    )


async def _new_order(db: Any, user_id: int) -> Order:
    async with db.session() as session:
        product = (await catalog.public_page(session, 1))[0][0]
        await accounts.upsert_user(
            session, tg_id=user_id, username=f"u{user_id}", display_name=f"User {user_id}"
        )
        await cart.add_or_bump(
            session, user_id=user_id, product_id=product.id, weight="250", qty=1
        )
        return await checkout.commit_order(
            session,
            user_id=user_id,
            first_name="علی",
            last_name="محمدی",
            phone="09123456789",
            postal_code="1234567890",
            address="آدرس تستی کامل",
        )


@pytest.mark.asyncio
async def test_increment4a_replays_c2c_receipt_and_admin_decisions(seeded, monkeypatch) -> None:
    settings = SimpleNamespace(
        admin_ids={ADMIN_ID},
        card_number="6037991812345678",
        card_holder="EVENT Coffee Store",
        admin_contact_label="support_bale_coffee",
        is_admin=lambda user_id: user_id == ADMIN_ID,
    )
    monkeypatch.setattr("app.handlers.customer.get_settings", lambda: settings)
    monkeypatch.setattr("app.handlers.manager.get_settings", lambda: settings)

    api = _ReplaySession()
    bot = _bot(api)
    dp = build_dispatcher(seeded)
    order = await _new_order(seeded, CUSTOMER_ID)
    ctx = FSMContext(
        storage=dp.storage,
        key=StorageKey(bot_id=bot.id, chat_id=CUSTOMER_ID, user_id=CUSTOMER_ID),
    )
    await dp.feed_update(bot, _callback(CUSTOMER_ID, f"payment:c2c:{order.id}"))
    payment_screen = next(
        call
        for name, call in reversed(api.calls)
        if name == "editMessageText" and call.get("chat_id") == CUSTOMER_ID
    )
    payment_markup = payment_screen["reply_markup"]
    copy_buttons = [
        button
        for row in payment_markup["inline_keyboard"]
        for button in row
        if button.get("copy_text")
    ]
    assert len(copy_buttons) == 1
    assert copy_buttons[0]["copy_text"]["text"] == settings.card_number
    assert settings.card_number in payment_screen["text"]
    assert settings.card_holder in payment_screen["text"]

    await dp.feed_update(bot, _message(CUSTOMER_ID, photo=True))
    ctx = FSMContext(
        storage=dp.storage,
        key=StorageKey(bot_id=bot.id, chat_id=CUSTOMER_ID, user_id=CUSTOMER_ID),
    )
    assert await ctx.get_state() == Payment.awaiting_receipt.state
    assert (await ctx.get_data())["order_id"] == order.id

    receipt_call = next(call for name, call in api.calls if name == "sendPhoto")
    markup = receipt_call["reply_markup"]
    callbacks = {
        button["callback_data"]
        for row in markup["inline_keyboard"]
        for button in row
        if button.get("callback_data")
    }
    assert callbacks == {
        f"admin:pay:app:{order.id}",
        f"admin:pay:rej:{order.id}",
    }
    assert str(order.total) in receipt_call["caption"]
    assert str(order.id) in receipt_call["caption"]

    before = len(api.calls)
    await dp.feed_update(bot, _callback(CUSTOMER_ID, f"admin:pay:app:{order.id}", photo=True))
    assert any(
        name == "answerCallbackQuery"
        and call.get("show_alert") is True
        and texts.ERROR_NOT_ADMIN in call.get("text", "")
        for name, call in api.calls[before:]
    )

    await dp.feed_update(bot, _callback(ADMIN_ID, f"admin:pay:app:{order.id}", photo=True))
    assert any(
        name == "editMessageCaption" and texts.ADMIN_CONFIRM_APPROVE in call.get("caption", "")
        for name, call in api.calls
    )
    await dp.feed_update(bot, _callback(ADMIN_ID, f"admin:pay:final:app:{order.id}", photo=True))
    await dp.feed_update(bot, _callback(ADMIN_ID, f"admin:pay:final:app:{order.id}", photo=True))

    async with seeded.session() as session:
        paid = await session.get(Order, order.id)
        events = (
            await session.scalars(select(OrderEvent).where(OrderEvent.order_id == order.id))
        ).all()
    assert paid is not None and paid.status == purchase.STATUS_PAID
    assert [event.event for event in events].count("paid") == 1
    approved = [
        call
        for name, call in api.calls
        if name == "sendMessage" and call.get("chat_id") == CUSTOMER_ID
        and texts.PAYMENT_APPROVED in call.get("text", "")
    ]
    assert len(approved) == 1

    rejected_order = await _new_order(seeded, OTHER_CUSTOMER_ID)
    rejected_ctx = FSMContext(
        storage=dp.storage,
        key=StorageKey(bot_id=bot.id, chat_id=OTHER_CUSTOMER_ID, user_id=OTHER_CUSTOMER_ID),
    )
    await rejected_ctx.set_state(Payment.awaiting_receipt)
    await rejected_ctx.update_data(order_id=rejected_order.id, payment_method="c2c")
    await dp.feed_update(bot, _message(OTHER_CUSTOMER_ID, photo=True))
    await dp.feed_update(
        bot, _callback(ADMIN_ID, f"admin:pay:rej:{rejected_order.id}", photo=True)
    )
    await dp.feed_update(
        bot, _callback(ADMIN_ID, f"admin:pay:final:rej:{rejected_order.id}", photo=True)
    )
    await dp.feed_update(bot, _message(ADMIN_ID, text="فیش خوانا نیست"))

    async with seeded.session() as session:
        rejected = await session.get(Order, rejected_order.id)
        events = (
            await session.scalars(
                select(OrderEvent).where(OrderEvent.order_id == rejected_order.id)
            )
        ).all()
    assert rejected is not None and rejected.status == purchase.STATUS_REJECTED
    assert [event.event for event in events].count("payment_rejected") == 1
    assert any(
        name == "sendMessage"
        and call.get("chat_id") == OTHER_CUSTOMER_ID
        and "پرداخت شما رد شد" in call.get("text", "")
        for name, call in api.calls
    )
    assert not any(
        name == "sendMessage"
        and call.get("chat_id") == CUSTOMER_ID
        and "پرداخت شما رد شد" in call.get("text", "")
        for name, call in api.calls
    )
    await bot.session.close()
