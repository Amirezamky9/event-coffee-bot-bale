"""Deterministic adapter-level replay for the Increment 2 owner flows."""

from __future__ import annotations

from typing import Any

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.methods import AnswerCallbackQuery, DeleteMessage, EditMessageText, SendMessage
from aiogram.types import Update
from sqlalchemy import select

from app import keyboards as kb
from app import texts
from app.bot import build_dispatcher
from app.db.models import CartItem
from app.handlers import customer, errors, manager
from app.services import accounts, cart, catalog
from app.states import Checkout

USER_ID = 66881162
OTHER_USER_ID = 99887766


class _ReplaySession(BaseSession):
    """In-memory Bale API adapter: record calls, never use the network."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._message_id = 100

    async def make_request(
        self, bot: Bot, method: Any, timeout: int | None = None  # noqa: ASYNC109
    ) -> Any:
        self.calls.append((method.__api_method__, method.model_dump(exclude_none=True)))
        if isinstance(method, (AnswerCallbackQuery, DeleteMessage)):
            return True
        if isinstance(method, (SendMessage, EditMessageText)):
            self._message_id += 1
            return {
                "message_id": self._message_id,
                "date": 1_700_000_001,
                "chat": {"id": method.chat_id, "type": "private"},
                "from": {"id": bot.id, "is_bot": True, "first_name": "Replay Bot"},
                "text": method.text,
                "reply_markup": (
                    method.reply_markup.model_dump() if method.reply_markup else None
                ),
            }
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


def _detach_routers() -> None:
    """Keep module-global routers reusable across dispatcher unit tests."""
    for router in (customer.router, manager.router, errors.router):
        parent = router.parent_router
        if parent is not None:
            parent.sub_routers.remove(router)
            router._parent_router = None


@pytest.fixture(autouse=True)
def _reusable_module_routers():
    _detach_routers()
    yield
    _detach_routers()


def _update_message(user_id: int, text: str) -> Update:
    return Update.model_validate(
        {
            "update_id": 1,
            "message": {
                "message_id": 10,
                "date": 1_700_000_000,
                "chat": {"id": user_id, "type": "private"},
                "from": {"id": user_id, "is_bot": False, "first_name": "Bale User"},
                "text": text,
            },
        }
    )


def _update_callback(user_id: int, data: str, message_id: int = 10) -> Update:
    return Update.model_validate(
        {
            "update_id": 2,
            "callback_query": {
                "id": f"callback-{user_id}-{data}",
                "from": {"id": user_id, "is_bot": False, "first_name": "Bale User"},
                "chat_instance": "replay",
                "data": data,
                "message": {
                    "message_id": message_id,
                    "date": 1_700_000_000,
                    "chat": {"id": user_id, "type": "private"},
                    "from": {
                        "id": 1275588422,
                        "is_bot": True,
                        "first_name": "Replay Bot",
                    },
                    "text": "cart",
                },
            },
        }
    )


async def _cart_item_id(db: Any, user_id: int) -> int:
    async with db.session() as session:
        item = await session.scalar(select(CartItem).where(CartItem.user_id == user_id))
        assert item is not None
        return item.id


def test_increment2_cart_callback_rows_preserve_namespace_and_order() -> None:
    mark = kb.cart_view(
        [{"id": 41, "name": "Espresso", "weight": "250", "grind_key": "w", "qty": 2}],
        total=100,
        empty=False,
    )
    rows = mark.inline_keyboard
    assert [button.text for button in rows[0]] == ["2 × Espresso (250g, دانه کامل)"]
    assert [button.text for button in rows[1]] == ["−", "2", "+"]
    assert [button.callback_data for button in rows[1]] == [
        "cart:dec:41",
        "cart:noop:41",
        "cart:inc:41",
    ]
    assert [button.text for button in rows[2]] == ["🗑 حذف"]
    assert [button.callback_data for button in rows[2]] == ["cart:rem:41"]
    assert rows[-2][0].callback_data == "cart:checkout"


async def test_increment2_replays_bale_owner_flows_through_dispatcher(seeded):
    """Replay /start, +/-/delete, stale ownership, and checkout via feed_update."""
    api = _ReplaySession()
    bot = _bot(api)
    dp = build_dispatcher(seeded)

    await dp.feed_update(bot, _update_message(USER_ID, "/start"))
    assert any(
        name == "sendMessage" and call["chat_id"] == USER_ID
        for name, call in api.calls
    )
    assert any(texts.WELCOME in str(call.get("text")) for _, call in api.calls)
    start_mark = next(
        call["reply_markup"]
        for name, call in api.calls
        if name == "sendMessage" and call["chat_id"] == USER_ID
    )
    assert {
        button["callback_data"]
        for row in start_mark["inline_keyboard"]
        for button in row
    } >= {"menu:catalog", "menu:cart", "menu:help", "menu:orders"}

    async with seeded.session() as session:
        product = (await catalog.public_page(session, 1))[0][0]
        await accounts.upsert_user(
            session, tg_id=USER_ID, username="bale", display_name="Bale User"
        )
        item = await cart.add_or_bump(
            session, user_id=USER_ID, product_id=product.id, weight="250", qty=2
        )
        item_id = item.id

    await dp.feed_update(bot, _update_callback(USER_ID, f"cart:dec:{item_id}"))
    async with seeded.session() as session:
        row = await session.get(CartItem, item_id)
        assert row is not None and row.qty == 1

    await dp.feed_update(bot, _update_callback(USER_ID, f"cart:inc:{item_id}"))
    noop_before = len(api.calls)
    await dp.feed_update(bot, _update_callback(USER_ID, f"cart:noop:{item_id}"))
    assert any(name == "answerCallbackQuery" for name, _ in api.calls[noop_before:])
    async with seeded.session() as session:
        row = await session.get(CartItem, item_id)
        assert row is not None and row.qty == 2

    await dp.feed_update(bot, _update_callback(USER_ID, f"cart:rem:{item_id}"))
    async with seeded.session() as session:
        assert await session.get(CartItem, item_id) is None

    # A callback from another user and a stale ID cannot mutate this cart.
    async with seeded.session() as session:
        await cart.add_or_bump(
            session, user_id=USER_ID, product_id=product.id, weight="250", qty=1
        )
        owned_id = await _cart_item_id(seeded, USER_ID)
    await dp.feed_update(bot, _update_callback(OTHER_USER_ID, f"cart:inc:{owned_id}"))
    await dp.feed_update(bot, _update_callback(USER_ID, "cart:dec:999999"))
    async with seeded.session() as session:
        row = await session.get(CartItem, owned_id)
        assert row is not None and row.qty == 1

    # Empty checkout alerts without changing the other user's FSM state.
    empty_state = dp.storage
    empty_before = len(api.calls)
    await dp.feed_update(bot, _update_callback(OTHER_USER_ID, "cart:checkout"))
    assert any(
        name == "answerCallbackQuery"
        and call.get("show_alert") is True
        and texts.EMPTY_CART in call.get("text", "")
        for name, call in api.calls[empty_before:]
    )
    other_ctx = FSMContext(
        storage=empty_state,
        key=StorageKey(bot_id=bot.id, chat_id=OTHER_USER_ID, user_id=OTHER_USER_ID),
    )
    assert await other_ctx.get_state() is None

    async with seeded.session() as session:
        await cart.add_or_bump(
            session, user_id=USER_ID, product_id=product.id, weight="250", qty=1
        )
    await dp.feed_update(bot, _update_callback(USER_ID, "cart:checkout"))
    ctx = FSMContext(
        storage=empty_state,
        key=StorageKey(bot_id=bot.id, chat_id=USER_ID, user_id=USER_ID),
    )
    assert await ctx.get_state() == Checkout.first_name.state
    assert any(
        name == "editMessageText" and texts.CHECKOUT_START in call["text"]
        for name, call in api.calls
    )
    await bot.session.close()
