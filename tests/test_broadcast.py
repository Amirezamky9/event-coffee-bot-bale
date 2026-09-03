"""Tests for the admin broadcast service."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.db.models import User
from app.services.bale_client import BaleAPIError
from app.services.broadcast import broadcast_text

# ── helpers ─────────────────────────────────────────────────────────────────


async def _seed_users(session, count: int = 5) -> list[int]:
    ids = []
    for i in range(count):
        uid = 100000 + i
        session.add(User(tg_id=uid, username=f"user{i}"))
        ids.append(uid)
    await session.commit()
    return ids


def _mock_client(side_effect=None):
    client = MagicMock()
    client.send_message = AsyncMock(return_value={})
    if side_effect is not None:
        client.send_message.side_effect = side_effect
    return client


def _patch_client(monkeypatch, client):
    monkeypatch.setattr("app.services.broadcast.get_bale_client", lambda: client)


# ── tests ───────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_broadcast_sends_to_all_users(db, monkeypatch):
    """broadcast_text sends to every distinct user in the DB."""
    async with db.session() as session:
        ids = await _seed_users(session, 3)
        client = _mock_client()
        _patch_client(monkeypatch, client)
        result = await broadcast_text(session, None, "hello", admin_id=1)

    assert result.total == 3
    assert result.sent == 3
    assert result.failed == 0
    assert result.blocked == 0
    assert client.send_message.call_count == 3
    called_ids = sorted(c.kwargs["chat_id"] for c in client.send_message.call_args_list)
    assert called_ids == sorted(ids)


@pytest.mark.asyncio
async def test_broadcast_handles_blocked_user(db, monkeypatch):
    """broadcast_text counts 403 errors as blocked, not failed."""

    async def _side_effect(**kwargs):
        if kwargs["chat_id"] == 100001:
            raise BaleAPIError(403, "Forbidden: bot was blocked")

    async with db.session() as session:
        await _seed_users(session, 3)
        client = _mock_client(side_effect=_side_effect)
        _patch_client(monkeypatch, client)
        result = await broadcast_text(session, None, "hi", admin_id=1)

    assert result.total == 3
    assert result.blocked == 1
    assert result.sent == 2


@pytest.mark.asyncio
async def test_broadcast_returns_correct_counts(db, monkeypatch):
    """BroadcastResult tallies sent, failed, blocked independently."""

    async def _side_effect(**kwargs):
        if kwargs["chat_id"] == 100000:
            raise BaleAPIError(403, "blocked")
        if kwargs["chat_id"] == 100001:
            raise BaleAPIError(400, "bad request")
        # 100002 → success (default mock return)

    async with db.session() as session:
        await _seed_users(session, 3)
        client = _mock_client(side_effect=_side_effect)
        _patch_client(monkeypatch, client)
        result = await broadcast_text(session, None, "test", admin_id=1)

    assert result.total == 3
    assert result.sent == 1
    assert result.blocked == 1
    assert result.failed == 1
    assert len(result.errors) == 1  # blocked (403) not in errors, only 400 is


@pytest.mark.asyncio
async def test_broadcast_empty_db(db, monkeypatch):
    """broadcast_text returns zero counts when no users exist."""
    async with db.session() as session:
        client = _mock_client()
        _patch_client(monkeypatch, client)
        result = await broadcast_text(session, None, "test", admin_id=1)

    assert result.total == 0
    assert result.sent == 0
    client.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_broadcast_cancel_event(db, monkeypatch):
    """Setting cancel_event stops broadcast before all sends."""

    async def _side_effect(**kwargs):
        cancel_event.set()

    async with db.session() as session:
        await _seed_users(session, 5)
        cancel_event = asyncio.Event()
        original = AsyncMock(return_value={})

        async def _wrapped(**kwargs):
            await original(**kwargs)
            cancel_event.set()

        client = MagicMock()
        client.send_message = _wrapped
        _patch_client(monkeypatch, client)
        result = await broadcast_text(
            session, None, "hi", admin_id=1, cancel_event=cancel_event
        )

    assert result.sent >= 1
    assert result.total == 5
    # broadcast stopped early — not all 5 were sent
    assert result.sent + result.failed < 5


@pytest.mark.asyncio
async def test_broadcast_progress_callback(db, monkeypatch):
    """progress_callback fires every 50 users."""
    progress_calls: list[tuple[int, int]] = []

    async def _progress(idx: int, total: int):
        progress_calls.append((idx, total))

    async with db.session() as session:
        await _seed_users(session, 55)
        client = _mock_client()
        _patch_client(monkeypatch, client)
        result = await broadcast_text(
            session, None, "bulk", admin_id=1, progress_callback=_progress
        )

    assert result.sent == 55
    # progress fires at idx=50
    assert (50, 55) in progress_calls
