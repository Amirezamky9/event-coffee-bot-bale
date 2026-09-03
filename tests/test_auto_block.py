"""Tests for auto-block after 3 rejections (Feature 4)."""

from __future__ import annotations

from app.db.models import User
from app.services.accounts import (
    get_user,
    increment_rejection,
    reset_rejection,
    set_blocked,
)


async def _create_user(session, tg_id: int = 100) -> User:
    user = User(tg_id=tg_id, username=f"user{tg_id}", display_name=f"User {tg_id}")
    session.add(user)
    await session.commit()
    return user


async def test_increment_rejection_counts(db):
    async with db.session() as session:
        await _create_user(session, 101)
        count = await increment_rejection(session, 101)
        assert count == 1
        count = await increment_rejection(session, 101)
        assert count == 2
        count = await increment_rejection(session, 101)
        assert count == 3


async def test_blocks_at_three_rejections(db):
    async with db.session() as session:
        await _create_user(session, 102)
        await increment_rejection(session, 102)
        await increment_rejection(session, 102)
        await increment_rejection(session, 102)
        user = await get_user(session, 102)
        assert user is not None
        assert user.is_blocked is True
        assert user.rejection_count == 3


async def test_does_not_block_below_three(db):
    async with db.session() as session:
        await _create_user(session, 103)
        await increment_rejection(session, 103)
        await increment_rejection(session, 103)
        user = await get_user(session, 103)
        assert user is not None
        assert user.is_blocked is False
        assert user.rejection_count == 2


async def test_reset_rejection_clears_count_and_unblocks(db):
    async with db.session() as session:
        await _create_user(session, 104)
        await increment_rejection(session, 104)
        await increment_rejection(session, 104)
        await increment_rejection(session, 104)
        user = await get_user(session, 104)
        assert user.is_blocked is True

        await reset_rejection(session, 104)
        user = await get_user(session, 104)
        assert user.rejection_count == 0
        assert user.is_blocked is False


async def test_set_blocked_works(db):
    async with db.session() as session:
        await _create_user(session, 105)
        await set_blocked(session, 105, True)
        user = await get_user(session, 105)
        assert user.is_blocked is True

        await set_blocked(session, 105, False)
        user = await get_user(session, 105)
        assert user.is_blocked is False
