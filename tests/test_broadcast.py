"""Tests for the admin broadcast service."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.exceptions import TelegramAPIError

from app.db.models import User
from app.services.broadcast import BroadcastResult, broadcast_text


# ── helpers ─────────────────────────────────────────────────────────────────


async def _seed_users(session, count: int = 5) -> list[int]:
    ids = []
    for i in range(count):
        uid = 100000 + i
        session.add(User(tg_id=uid, username=f"user{i}"))
        ids.append(uid)
    await session.commit()
    return ids


def _make_bot(side_effect=None):
    bot = AsyncMock()
    if side_effect is not None:
        bot.send_message.side_effect = side_effect
    return bot


class FakeTelegramAPIError(TelegramAPIError):
    """TelegramAPIError bypassing __init__ (which requires a method arg)."""

    @classmethod
    def create(cls, code: int, message: str = "bad"):
        err = TelegramAPIError.__new__(cls)
        err.error_code = code
        err.message = message
        return err


def _tg_error(code: int, message: str = "bad") -> TelegramAPIError:
    return FakeTelegramAPIError.create(code, message)


# ── tests ───────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_broadcast_sends_to_all_users(db):
    """broadcast_text sends to every distinct user in the DB."""
    async with db.session() as session:
        ids = await _seed_users(session, 3)
        bot = _make_bot()
        result = await broadcast_text(session, bot, "hello", admin_id=1)

    assert result.total == 3
    assert result.sent == 3
    assert result.failed == 0
    assert result.blocked == 0
    assert bot.send_message.call_count == 3
    called_ids = sorted(c.kwargs["chat_id"] for c in bot.send_message.call_args_list)
    assert called_ids == sorted(ids)


@pytest.mark.asyncio
async def test_broadcast_handles_blocked_user(db):
    """broadcast_text counts 403 errors as blocked, not failed."""
    call_count = 0

    async def _side_effect(**kwargs):
        nonlocal call_count
        call_count += 1
        if kwargs["chat_id"] == 100001:
            raise _tg_error(403, "Forbidden: bot was blocked")

    async with db.session() as session:
        await _seed_users(session, 3)
        bot = _make_bot(side_effect=_side_effect)
        result = await broadcast_text(session, bot, "hi", admin_id=1)

    assert result.total == 3
    assert result.blocked == 1
    assert result.sent == 2


@pytest.mark.asyncio
async def test_broadcast_returns_correct_counts(db):
    """BroadcastResult tallies sent, failed, blocked independently."""
    async def _side_effect(**kwargs):
        if kwargs["chat_id"] == 100000:
            raise _tg_error(403, "blocked")
        if kwargs["chat_id"] == 100001:
            raise _tg_error(400, "bad request")
        # 100002 → success (default mock return)

    async with db.session() as session:
        await _seed_users(session, 3)
        bot = _make_bot(side_effect=_side_effect)
        result = await broadcast_text(session, bot, "test", admin_id=1)

    assert result.total == 3
    assert result.sent == 1
    assert result.blocked == 1
    assert result.failed == 1
    assert len(result.errors) == 1  # blocked (403) not in errors, only 400 is


@pytest.mark.asyncio
async def test_broadcast_empty_db(db):
    """broadcast_text returns zero counts when no users exist."""
    async with db.session() as session:
        bot = _make_bot()
        result = await broadcast_text(session, bot, "test", admin_id=1)

    assert result.total == 0
    assert result.sent == 0
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_broadcast_cancel_event(db):
    """Setting cancel_event stops broadcast before all sends."""
    cancel_after = asyncio.Event()

    async def _side_effect(**kwargs):
        cancel_after.set()

    async with db.session() as session:
        await _seed_users(session, 5)
        bot = _make_bot(side_effect=_side_effect)
        cancel_event = asyncio.Event()
        # schedule cancel after first send
        original_send = bot.send_message

        async def _wrapped(**kwargs):
            await original_send(**kwargs)
            cancel_event.set()

        bot.send_message = _wrapped
        result = await broadcast_text(
            session, bot, "hi", admin_id=1, cancel_event=cancel_event
        )

    assert result.sent >= 1
    assert result.total == 5
    # broadcast stopped early — not all 5 were sent
    assert result.sent + result.failed < 5


@pytest.mark.asyncio
async def test_broadcast_progress_callback(db):
    """progress_callback fires every 50 users."""
    progress_calls: list[tuple[int, int]] = []

    async def _progress(idx: int, total: int):
        progress_calls.append((idx, total))

    async with db.session() as session:
        await _seed_users(session, 55)
        bot = _make_bot()
        result = await broadcast_text(
            session, bot, "bulk", admin_id=1, progress_callback=_progress
        )

    assert result.sent == 55
    # progress fires at idx=50
    assert (50, 55) in progress_calls
