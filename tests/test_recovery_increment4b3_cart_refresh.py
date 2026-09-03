"""Dispatcher replay for Increment 4B-3 cart delete refreshes."""

from __future__ import annotations

from typing import Any

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, EditMessageText
from aiogram.types import Update
from sqlalchemy import select

from app import texts
from app.bot import build_dispatcher
from app.db.models import CartItem
from app.handlers import customer, errors, manager
from app.services import cart, catalog

USER_ID = 66881162
CART_MESSAGE_ID = 77


def _detach_module_routers() -> None:
    for router in (customer.router, manager.router, errors.router):
        parent = router.parent_router
        if parent is not None:
            parent.sub_routers.remove(router)
            router._parent_router = None


@pytest.fixture(autouse=True)
def _reusable_module_routers():
    _detach_module_routers()
    yield
    _detach_module_routers()


class _ReplaySession(BaseSession):
    """Offline Bale adapter recording callback answers and message edits."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def make_request(
        self, bot: Bot, method: Any, timeout: int | None = None  # noqa: ASYNC109
    ) -> Any:
        call = method.model_dump(exclude_none=True)
        self.calls.append((method.__api_method__, call))
        if isinstance(method, AnswerCallbackQuery):
            return True
        if isinstance(method, EditMessageText):
            return {
                "message_id": method.message_id,
                "date": 1_700_000_000,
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


def _callback(data: str, update_id: int) -> Update:
    return Update.model_validate(
        {
            "update_id": update_id,
            "callback_query": {
                "id": f"callback-{update_id}",
                "from": {"id": USER_ID, "is_bot": False, "first_name": "Bale User"},
                "chat_instance": "replay",
                "data": data,
                "message": {
                    "message_id": CART_MESSAGE_ID,
                    "date": 1_700_000_000,
                    "chat": {"id": USER_ID, "type": "private"},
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


def _calls_since(api: _ReplaySession, before: int, name: str) -> list[dict[str, Any]]:
    return [call for method, call in api.calls[before:] if method == name]


def _callbacks(markup: dict[str, Any] | None) -> set[str]:
    assert markup is not None
    return {
        button["callback_data"]
        for row in markup["inline_keyboard"]
        for button in row
        if button.get("callback_data")
    }


@pytest.mark.asyncio
async def test_cart_remove_replay_edits_same_bale_message_through_empty_state(seeded) -> None:
    api = _ReplaySession()
    bot = _bot(api)
    dp = build_dispatcher(seeded)

    async with seeded.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        first = await cart.add_or_bump(
            session, user_id=USER_ID, product_id=products[0].id, weight="250", qty=2
        )
        second = await cart.add_or_bump(
            session, user_id=USER_ID, product_id=products[1].id, weight="1000", qty=1
        )
        initial_items, initial_total = await cart.list_items(session, USER_ID)
        total_after_first_delete = initial_total - next(
            item["line_total"] for item in initial_items if item["id"] == first.id
        )
        first_id, second_id = first.id, second.id

    before = len(api.calls)
    await dp.feed_update(bot, _callback(f"cart:rem:{first_id}", 1))
    answers = _calls_since(api, before, "answerCallbackQuery")
    edits = _calls_since(api, before, "editMessageText")
    assert len(answers) == 1
    assert answers[0]["text"] == texts.TOAST_REMOVED
    assert len(edits) == 1
    assert edits[0]["message_id"] == CART_MESSAGE_ID
    assert edits[0]["chat_id"] == USER_ID
    assert products[0].name not in edits[0]["text"]
    assert products[1].name in edits[0]["text"]
    assert texts.CART_TOTAL.format(total=f"{total_after_first_delete:,}") in edits[0]["text"]
    assert "1 ×" in edits[0]["text"]
    assert _callbacks(edits[0]["reply_markup"]) >= {
        f"cart:dec:{second_id}",
        f"cart:noop:{second_id}",
        f"cart:inc:{second_id}",
        f"cart:rem:{second_id}",
    }

    before = len(api.calls)
    await dp.feed_update(bot, _callback(f"cart:rem:{second_id}", 2))
    answers = _calls_since(api, before, "answerCallbackQuery")
    edits = _calls_since(api, before, "editMessageText")
    assert len(answers) == 1
    assert answers[0]["text"] == texts.TOAST_REMOVED
    assert len(edits) == 1
    assert edits[0]["message_id"] == CART_MESSAGE_ID
    assert edits[0]["text"] == texts.EMPTY_CART
    assert _callbacks(edits[0]["reply_markup"]) == {"menu:catalog"}

    before = len(api.calls)
    await dp.feed_update(bot, _callback(f"cart:rem:{second_id}", 3))
    answers = _calls_since(api, before, "answerCallbackQuery")
    assert len(answers) == 1
    assert answers[0].get("text") != texts.TOAST_REMOVED
    assert len(_calls_since(api, before, "editMessageText")) == 1
    async with seeded.session() as session:
        remaining = await session.scalars(select(CartItem).where(CartItem.user_id == USER_ID))
        assert remaining.all() == []
    await bot.session.close()
