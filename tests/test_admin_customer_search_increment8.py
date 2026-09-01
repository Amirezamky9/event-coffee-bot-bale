"""Increment 8: admin customer search wizard behavior."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy import event

from app import keyboards as kb
from app import texts
from app.db.models import User
from app.handlers import manager as manager_mod
from app.services import accounts
from app.states import CustomerSearch


class _Call:
    def __init__(self, data: str, user_id: int = 111) -> None:
        self.data = data
        self.from_user = SimpleNamespace(id=user_id, full_name="Admin", username="admin")
        self.alerts: list[tuple[tuple, dict]] = []
        self.edited: list[tuple[str, dict]] = []

    async def answer(self, *args: object, **kwargs: object) -> None:
        self.alerts.append((args, kwargs))


class _Message:
    def __init__(self, text: str, user_id: int = 111) -> None:
        self.text = text
        self.from_user = SimpleNamespace(id=user_id)
        self.sent: list[tuple[str, dict]] = []

    async def answer(self, text: str, **kwargs: object) -> None:
        self.sent.append((text, kwargs))


class _FakeSettings:
    admin_ids = {111}

    def is_admin(self, user_id: int) -> bool:
        return user_id in self.admin_ids


def _ctx(user_id: int = 111) -> FSMContext:
    return FSMContext(
        storage=MemoryStorage(),
        key=StorageKey(bot_id=1, chat_id=user_id, user_id=user_id),
    )


def _buttons(markup) -> list[tuple[str, str]]:
    return [
        (b.text, b.callback_data)
        for row in markup.inline_keyboard
        for b in row
        if b.callback_data is not None
    ]


@pytest.fixture(autouse=True)
def _patch_admin(monkeypatch):
    fake = _FakeSettings()
    monkeypatch.setattr(manager_mod, "get_settings", lambda: fake)
    async def fake_edit(call, text, markup=None, **kwargs):
        call.edited.append((text, {"reply_markup": markup, **kwargs}))
    monkeypatch.setattr(manager_mod, "edit_text", fake_edit)


async def _users(db):
    async with db.session() as session:
        session.add_all(
            [
                User(
                    platform_user_id=123456,
                    username="ali_coffee",
                    display_name="علی رضایی",
                    first_name="علی",
                    last_name="رضایی",
                    phone="09123456789",
                ),
                User(
                    platform_user_id=987654,
                    username="maryam",
                    display_name="مریم احمدی",
                    first_name="مریم",
                    last_name="احمدی",
                    phone="09125551234",
                ),
                User(
                    platform_user_id=321,
                    username="other",
                    display_name="Other",
                    first_name="Other",
                    last_name="User",
                    phone="09121111111",
                ),
            ]
        )
        await session.commit()


def test_customer_list_has_real_search_callback():
    markup = kb.admin_customers_keyboard([], 1, 1)
    assert ("🔎 جست‌وجوی مشتری", "admin:customer_search") in _buttons(markup)


def test_search_keyboard_keeps_query_context_and_back():
    markup = kb.admin_customer_search_keyboard(
        [{"platform_user_id": 123456, "display_name": "علی رضایی", "phone": "09123456789"}],
        query="علی", page=1, total_pages=2,
    )
    callbacks = [cb for _, cb in _buttons(markup)]
    assert "admin:user:123456" in callbacks
    assert "admin:csearch:page:2" in callbacks
    assert "admin:csearch:noop" in callbacks
    assert kb.ADMIN_CUSTOMERS in callbacks


async def test_search_service_matches_partial_fields_and_normalized_digits(db):
    await _users(db)
    async with db.session() as session:
        rows, page, total = await accounts.search_customers_paged(session, "۱۲۳۴۵", 1)
        assert [row["platform_user_id"] for row in rows] == [123456]
        assert (page, total) == (1, 1)
        rows, _, _ = await accounts.search_customers_paged(session, "رضایی", 1)
        assert [row["platform_user_id"] for row in rows] == [123456]
        rows, _, _ = await accounts.search_customers_paged(session, "+98 912 345 6789", 1)
        assert [row["platform_user_id"] for row in rows] == [123456]
        rows, _, _ = await accounts.search_customers_paged(session, "coffee", 1)
        assert [row["platform_user_id"] for row in rows] == [123456]


async def test_search_service_paginates_and_clamps(db):
    await _users(db)
    async with db.session() as session:
        rows, page, total = await accounts.search_customers_paged(session, "", 99, page_size=2)
        assert len(rows) == 1
        assert page == 2
        assert total == 2


async def test_search_service_is_parameterized_and_paged(db):
    await _users(db)
    queries: list[str] = []
    def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)
    event.listen(db.engine.sync_engine, "before_cursor_execute", before_cursor_execute)
    try:
        async with db.session() as session:
            await accounts.search_customers_paged(session, "' OR 1=1 --", 1, page_size=1)
    finally:
        event.remove(db.engine.sync_engine, "before_cursor_execute", before_cursor_execute)
    assert any("count" in query.lower() for query in queries)
    assert any("limit" in query.lower() and "offset" in query.lower() for query in queries)


async def test_search_start_prompt_and_cancel_return_to_customer_context(db):
    call = _Call("admin:customer_search")
    ctx = _ctx()
    await manager_mod.admin_customer_search_start(call, ctx)
    assert await ctx.get_state() == CustomerSearch.awaiting_query.state
    assert call.edited[0][0] == texts.ADMIN_CUSTOMER_SEARCH_PROMPT
    msg = _Message("انصراف")
    await manager_mod.admin_customer_search_cancel(msg, ctx, db)
    assert await ctx.get_state() is None
    assert msg.sent[-1][1]["reply_markup"] is not None
    cbs = [
        b.callback_data
        for row in msg.sent[-1][1]["reply_markup"].inline_keyboard
        for b in row
    ]
    assert "admin:customer_search" in cbs
    assert kb.ADMIN_BACK_MENU in cbs


async def test_search_query_results_no_result_and_pagination_context(db):
    await _users(db)
    ctx = _ctx()
    await ctx.set_state(CustomerSearch.awaiting_query)
    msg = _Message("علی")
    await manager_mod.admin_customer_search_query(msg, ctx, db)
    assert await ctx.get_state() == CustomerSearch.awaiting_query.state
    assert "علی رضایی" in msg.sent[-1][0]
    msg = _Message("does-not-exist")
    await manager_mod.admin_customer_search_query(msg, ctx, db)
    assert texts.ADMIN_CUSTOMER_SEARCH_NO_RESULTS in msg.sent[-1][0]


async def test_search_authorization_and_malformed_callbacks_fail_closed(db):
    bad = _Call("admin:customer_search", user_id=999)
    ctx = _ctx(999)
    await manager_mod.admin_customer_search_start(bad, ctx)
    assert await ctx.get_state() is None
    assert bad.edited == []
    assert bad.alerts
    malformed = _Call("admin:csearch:page:not-a-number")
    await manager_mod.admin_customer_search_page(malformed, db, _ctx())
    assert malformed.edited == []
    assert malformed.alerts


async def test_search_cancel_restores_real_paginated_customer_list(db):
    await _users(db)
    async with db.session() as session:
        session.add_all(
            [
                User(
                    platform_user_id=10_000 + i,
                    username=f"customer{i}",
                    display_name=f"Customer {i}",
                    first_name=f"Customer{i}",
                    last_name="Test",
                    phone=f"0912000{i:04d}",
                )
                for i in range(18)
            ]
        )
        await session.commit()

    ctx = _ctx()
    await ctx.set_state(CustomerSearch.awaiting_query)
    msg = _Message("انصراف")
    await manager_mod.admin_customer_search_cancel(msg, ctx, db)

    assert await ctx.get_state() is None
    body, kwargs = msg.sent[-1]
    assert body.startswith(texts.FLOW_CANCELLED)
    assert "علی رضایی" in body
    callbacks = [
        b.callback_data
        for row in kwargs["reply_markup"].inline_keyboard
        for b in row
        if b.callback_data is not None
    ]
    assert "admin:clist:page:2" in callbacks
    assert ("🔎 جست‌وجوی مشتری", "admin:customer_search") in _buttons(
        kwargs["reply_markup"]
    )
    assert kb.ADMIN_BACK_MENU in callbacks
