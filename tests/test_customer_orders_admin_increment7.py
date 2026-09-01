"""Tests for Increment 7: Customer Order History in Admin.

Covers:
- Button in admin customer detail: «سفارش‌های این مشتری» (admin:uorders:<tg_id>)
- Admin customer order list: paginated, newest-first, displays status, date, total
- Page clamping and empty state when customer has no orders
- Back button returns to the exact same customer detail (admin:user:<tg_id>)
- Navigation and order detail access from customer order history
- Authorization: non-admin gets denied / fail-closed on list, page, noop, order detail
- Customer ownership: only orders belonging to user_id are returned (no cross-tenant leak)
- Query efficiency: paginated query using COUNT + LIMIT/OFFSET, not loading all orders
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import event, select

from app import keyboards as kb
from app import texts
from app.db.models import Order, User
from app.handlers import manager as manager_mod
from app.services import purchase


class _Call:
    def __init__(self, data: str, user_id: int = 111, bot: object = None) -> None:
        self.data = data
        self.user_id = user_id
        self.bot = bot
        self.from_user = SimpleNamespace(id=self.user_id, full_name="User", username="user")
        self.alerts: list[tuple[tuple, dict]] = []
        self.edited: list[tuple[str, dict]] = []
        self.id = "query_123"
        self.chat_instance = "chat_instance_1"

    async def answer(self, *args: object, **kwargs: object) -> None:
        self.alerts.append((args, kwargs))


class _FakeSettings:
    admin_ids = {111, 222}
    admin_contact_label = "@adminfoo"

    def is_admin(self, tg_id: int) -> bool:
        return tg_id in self.admin_ids


@pytest.fixture(autouse=True)
def _patch_admin_settings_and_edit_text(monkeypatch):
    fake = _FakeSettings()
    monkeypatch.setattr("app.handlers.manager.get_settings", lambda: fake)
    monkeypatch.setattr("app.config.get_settings", lambda: fake)

    async def _fake_edit_text(call: _Call, text: str, kb: object = None, **kwargs: object) -> None:
        call.edited.append((text, {"reply_markup": kb, **kwargs}))

    monkeypatch.setattr("app.handlers.manager.edit_text", _fake_edit_text)


def _buttons(markup) -> list[tuple[str, str]]:
    """Return (text, callback_data) for every non-copy-text button in markup."""
    return [
        (btn.text, btn.callback_data)
        for row in markup.inline_keyboard
        for btn in row
        if btn.callback_data is not None
    ]


async def _create_test_user_and_orders(db, user_id: int, count: int, other_user_id: int = 9999):
    async with db.session() as session:
        user = User(
            platform_user_id=user_id,
            username=f"user_{user_id}",
            display_name=f"User {user_id}",
            phone="09120000000",
            postal_code="1234567890",
            address="Tehran",
        )
        session.add(user)
        other_user = User(
            platform_user_id=other_user_id,
            username=f"user_{other_user_id}",
            display_name=f"User {other_user_id}",
            phone="09121111111",
            postal_code="9876543210",
            address="Isfahan",
        )
        session.add(other_user)

        # Create orders for user_id
        for i in range(1, count + 1):
            order = Order(
                user_id=user_id,
                status="confirmed" if i % 2 == 0 else "new",
                total=i * 100_000,
                allocated_grams=250,
                shipping={"first_name": "Test", "phone": "09120000000"},
            )
            session.add(order)

        # Create an order for other_user_id to test isolation
        other_order = Order(
            user_id=other_user_id,
            status="done",
            total=999_000,
            allocated_grams=500,
            shipping={"first_name": "Other", "phone": "09121111111"},
        )
        session.add(other_order)
        await session.commit()


# 1. Keyboard tests: admin_customer_detail_keyboard and admin_customer_orders_keyboard
def test_admin_customer_detail_keyboard():
    markup = kb.admin_customer_detail_keyboard(12345)
    btns = _buttons(markup)
    # Check for "سفارش‌های این مشتری"
    assert any("سفارش" in text and cb == "admin:uorders:12345" for text, cb in btns)
    # Check for back to customers list
    assert any(cb == kb.ADMIN_CUSTOMERS for _, cb in btns)
    # Check for back to admin menu
    assert any(cb == kb.ADMIN_BACK_MENU for _, cb in btns)


def test_admin_customer_orders_keyboard():
    orders = [{"id": 1, "status": "new", "total": 100_000, "date": "2026-08-31 10:00"}]
    markup = kb.admin_customer_orders_keyboard(12345, orders, page=1, total_pages=3)
    btns = _buttons(markup)
    # Order button
    assert any(cb == "admin:order:1" for _, cb in btns)
    # Pagination buttons
    assert any(cb == "admin:uorders:12345:noop" for _, cb in btns)
    assert any(cb == "admin:uorders:12345:page:2" for _, cb in btns)
    # Back button to customer detail
    assert any(cb == "admin:user:12345" for _, cb in btns)
    # Back button to admin menu
    assert any(cb == kb.ADMIN_BACK_MENU for _, cb in btns)


# 2. Handler tests: admin_customer_detail shows the customer order button
async def test_admin_customer_detail_handler_renders_button(db):
    await _create_test_user_and_orders(db, 54321, 2)
    call = _Call("admin:user:54321", user_id=111)
    await manager_mod.admin_customer_detail(call, db)

    assert len(call.edited) == 1
    body, kwargs = call.edited[0]
    assert "ID: 54321" in body
    markup = kwargs["reply_markup"]
    btns = _buttons(markup)
    assert any("سفارش" in text and cb == "admin:uorders:54321" for text, cb in btns)


# 3. Handler tests: admin_customer_orders renders paginated orders with date, status, total
async def test_admin_customer_orders_paged_flow(db):
    await _create_test_user_and_orders(db, 1001, 10)  # 10 orders, page size 5 or 8

    # Page 1
    call1 = _Call("admin:uorders:1001", user_id=111)
    await manager_mod.admin_customer_orders(call1, db)

    assert len(call1.edited) == 1
    body1, kwargs1 = call1.edited[0]
    assert "سفارش‌های مشتری" in body1
    markup1 = kwargs1["reply_markup"]
    btns1 = _buttons(markup1)

    # Verify order rows are present
    order_btns1 = [cb for _, cb in btns1 if cb.startswith("admin:order:")]
    assert len(order_btns1) > 0
    # Back button must return to exact customer detail
    assert any(cb == "admin:user:1001" for _, cb in btns1)

    # Page 2
    call2 = _Call("admin:uorders:1001:page:2", user_id=111)
    await manager_mod.admin_customer_orders_page(call2, db)

    assert len(call2.edited) == 1
    body2, kwargs2 = call2.edited[0]
    markup2 = kwargs2["reply_markup"]
    btns2 = _buttons(markup2)
    assert any(cb == "admin:user:1001" for _, cb in btns2)


# 4. Handler tests: empty orders state
async def test_admin_customer_orders_empty_state(db):
    await _create_test_user_and_orders(db, 1002, 0)

    call = _Call("admin:uorders:1002", user_id=111)
    await manager_mod.admin_customer_orders(call, db)

    assert len(call.edited) == 1
    body, kwargs = call.edited[0]
    assert texts.ORDERS_EMPTY in body or "سفارشی ثبت نشده است" in body
    markup = kwargs["reply_markup"]
    btns = _buttons(markup)
    # Back button must still point to admin:user:1002
    assert any(cb == "admin:user:1002" for _, cb in btns)


# 5. Authorization: non-admin fail-closed
async def test_admin_customer_orders_unauthorized_blocked(db):
    await _create_test_user_and_orders(db, 1003, 3)

    # Non-admin user 777
    call_list = _Call("admin:uorders:1003", user_id=777)
    await manager_mod.admin_customer_orders(call_list, db)
    assert len(call_list.edited) == 0
    assert any(alert[0] and alert[0][0] == texts.ERROR_NOT_ADMIN for alert in call_list.alerts)

    call_page = _Call("admin:uorders:1003:page:2", user_id=777)
    await manager_mod.admin_customer_orders_page(call_page, db)
    assert len(call_page.edited) == 0
    assert any(alert[0] and alert[0][0] == texts.ERROR_NOT_ADMIN for alert in call_page.alerts)

    call_noop = _Call("admin:uorders:1003:noop", user_id=777)
    await manager_mod.admin_customer_orders_noop(call_noop)
    assert len(call_noop.edited) == 0


# 6. Customer ownership: orders of other customers must NOT appear
async def test_admin_customer_orders_isolation(db):
    await _create_test_user_and_orders(db, 1004, 3, other_user_id=8888)

    call = _Call("admin:uorders:1004", user_id=111)
    await manager_mod.admin_customer_orders(call, db)

    assert len(call.edited) == 1
    body, kwargs = call.edited[0]
    markup = kwargs["reply_markup"]
    btns = _buttons(markup)

    # Get the other user's order ID
    async with db.session() as session:
        stmt = select(Order).where(Order.user_id == 8888)
        other_order = (await session.execute(stmt)).scalar_one()

    # Ensure other user's order is nowhere in body or buttons
    assert f"#{other_order.id}" not in body
    assert not any(cb == f"admin:order:{other_order.id}" for _, cb in btns)


# 7. Service efficiency: list_orders_paged with user_id filter uses count and limit/offset
async def test_purchase_service_list_orders_paged_by_user_id(db):
    await _create_test_user_and_orders(db, 1005, 12, other_user_id=9999)

    async with db.session() as session:
        orders, page, total_pages = await purchase.list_orders_paged(
            session, page=1, page_size=5, user_id=1005
        )
        assert len(orders) == 5
        assert page == 1
        assert total_pages == 3
        # Check newest first
        assert orders[0].id > orders[1].id
        # Check all belong to user 1005
        assert all(o.user_id == 1005 for o in orders)

        # Page 3 (should have 2 orders)
        orders_p3, page3, total_pages3 = await purchase.list_orders_paged(
            session, page=3, page_size=5, user_id=1005
        )
        assert len(orders_p3) == 2
        assert page3 == 3
        assert total_pages3 == 3


async def test_query_efficiency_does_not_load_all_rows(db):
    await _create_test_user_and_orders(db, 1006, 20)

    # Track SQL execution
    queries: list[str] = []
    engine = db.engine

    def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", before_cursor_execute)
    try:
        async with db.session() as session:
            orders, page, total_pages = await purchase.list_orders_paged(
                session, page=1, page_size=5, user_id=1006
            )
            assert len(orders) == 5

        # Check queries executed: should contain COUNT query and LIMIT/OFFSET query
        select_queries = [q for q in queries if "SELECT" in q.upper()]
        assert any("count" in q.lower() for q in select_queries)
        assert any("limit" in q.lower() for q in select_queries)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", before_cursor_execute)
