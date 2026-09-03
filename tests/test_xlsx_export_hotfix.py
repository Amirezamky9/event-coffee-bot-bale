"""Hotfix 2: Excel export — focused tests for export function and handler logging."""

from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import openpyxl
import pytest

from app.db.models import Order, User
from app.handlers import manager as manager_mod
from app.services import accounts

# -- helpers --


class _Call:
    def __init__(self, data: str, user_id: int = 111, bot: object = None) -> None:
        self.data = data
        self.user_id = user_id
        self.bot = bot or SimpleNamespace(send_document=AsyncMock())
        self.message = SimpleNamespace(
            chat=SimpleNamespace(id=user_id, type="private"),
            answer=AsyncMock(),
        )
        self.from_user = SimpleNamespace(id=self.user_id, full_name="Admin", username="admin")
        self.alerts: list[tuple] = []
        self.edited: list[tuple] = []
        self.id = "query_hotfix"
        self.chat_instance = "chat_instance_1"

    async def answer(self, *args, **kwargs):
        self.alerts.append((args, kwargs))


class _FakeSettings:
    admin_ids = {111}

    def is_admin(self, tg_id: int) -> bool:
        return tg_id in self.admin_ids


@pytest.fixture(autouse=True)
def _patch_settings(monkeypatch):
    fake = _FakeSettings()
    monkeypatch.setattr("app.handlers.manager.get_settings", lambda: fake)
    monkeypatch.setattr("app.config.get_settings", lambda: fake)

    async def _fake_edit_text(call, text, kb=None, **kw):
        call.edited.append((text, {"reply_markup": kb, **kw}))

    monkeypatch.setattr("app.handlers.manager.edit_text", _fake_edit_text)


# -- export_customers_xlsx unit tests --


@pytest.mark.asyncio
async def test_user_with_orders_correct_aggregation(db):
    """User with 2 orders: order_count and total_spent are correct."""
    async with db.session() as s:
        u = User(platform_user_id=100, display_name="Has Orders", username="has_orders")
        s.add(u)
        await s.flush()
        s.add_all(
            [
                Order(id=1, user_id=100, status="confirmed", total=150_000),
                Order(id=2, user_id=100, status="shipped", total=250_000),
            ]
        )
        await s.commit()

    async with db.session() as s:
        xlsx = await accounts.export_customers_xlsx(s, admin_tg_id=111)

    ws = openpyxl.load_workbook(io.BytesIO(xlsx)).active
    row = [cell.value for cell in ws[2]]
    assert 100 in row
    assert 2 in row  # order_count
    assert 400_000 in row  # total_spent = 150k + 250k


@pytest.mark.asyncio
async def test_user_with_no_orders(db):
    """User with zero orders: order_count=0, total_spent=0, no last-order fields."""
    async with db.session() as s:
        s.add(User(platform_user_id=200, display_name="No Orders"))
        await s.commit()

    async with db.session() as s:
        xlsx = await accounts.export_customers_xlsx(s, admin_tg_id=111)

    ws = openpyxl.load_workbook(io.BytesIO(xlsx)).active
    row = [cell.value for cell in ws[2]]
    assert 200 in row
    assert 0 in row  # order_count
    # total_spent should be 0 (coalesce), last order date/status should be empty
    # Column indices: 10=order_count, 11=total_spent, 12=last_order_date, 13=last_order_status
    # Columns: 10=order_count, 11=total_spent, 12=last_order_date, 13=last_order_status
    assert len(row) >= 12, f"Expected ≥12 columns, got {len(row)}: {row}"
    assert row[9] == 0, f"order_count should be 0 for zero-order user, got {row[9]}"
    assert row[10] == 0, f"total_spent should be 0 for zero-order user, got {row[10]}"
    # last_order columns are empty; openpyxl omits trailing Nones so length may be < 14
    if len(row) >= 13:
        assert row[12] in ("", None)  # last_order_date
    if len(row) >= 14:
        assert row[13] in ("", None)  # last_order_status


@pytest.mark.asyncio
async def test_mixed_order_states_ordering_and_aggregation(db):
    """Multiple users: ordering is tg_id DESC, aggregations per user correct."""
    async with db.session() as s:
        s.add_all(
            [
                User(platform_user_id=50, display_name="Low ID"),
                User(platform_user_id=150, display_name="High ID"),
            ]
        )
        await s.flush()
        s.add_all(
            [
                Order(id=10, user_id=50, status="confirmed", total=100_000),
                Order(id=11, user_id=50, status="cancelled", total=50_000),
                Order(id=12, user_id=150, status="shipped", total=300_000),
            ]
        )
        await s.commit()

    async with db.session() as s:
        xlsx = await accounts.export_customers_xlsx(s, admin_tg_id=111)

    ws = openpyxl.load_workbook(io.BytesIO(xlsx)).active
    # Row 2 = highest tg_id (150), Row 3 = lowest (50)
    row_high = [cell.value for cell in ws[2]]
    row_low = [cell.value for cell in ws[3]]

    assert 150 in row_high
    assert 1 in row_high and 300_000 in row_high  # 1 order, 300k

    assert 50 in row_low
    assert 2 in row_low and 150_000 in row_low  # 2 orders, 150k


@pytest.mark.asyncio
async def test_null_optional_fields_no_crash(db):
    """User with all optional fields NULL: export produces valid xlsx without errors."""
    async with db.session() as s:
        s.add(
            User(
                platform_user_id=300,
                username=None,
                display_name=None,
                first_name=None,
                last_name=None,
                phone=None,
                postal_code=None,
                address=None,
            )
        )
        await s.commit()

    async with db.session() as s:
        xlsx = await accounts.export_customers_xlsx(s, admin_tg_id=111)

    ws = openpyxl.load_workbook(io.BytesIO(xlsx)).active
    assert ws.max_row == 2  # header + 1 data row
    row = [cell.value for cell in ws[2]]
    assert 300 in row


# -- handler tests --


@pytest.mark.asyncio
async def test_handler_sends_document_on_success(db, monkeypatch):
    """Admin export handler sends document via bale_client on success."""
    mock_client = MagicMock()
    mock_client.send_document = AsyncMock(return_value={"message_id": 1})
    monkeypatch.setattr(manager_mod.bale_client, "get_client", lambda: mock_client)

    async with db.session() as s:
        s.add(User(platform_user_id=400, display_name="Export Me"))
        await s.commit()

    call = _Call(data="admin:customers:export", user_id=111)
    await manager_mod.admin_customers_export(call, db)

    mock_client.send_document.assert_called_once()
    _, kwargs = mock_client.send_document.call_args
    assert kwargs["filename"].endswith(".xlsx")


@pytest.mark.asyncio
async def test_handler_logs_exception_on_failure(db, caplog):
    """Handler logs the actual exception (via logger.exception), not just generic text."""
    real_error = "Simulated DB connection pool exhausted"
    export_fn = AsyncMock(side_effect=RuntimeError(real_error))

    import app.handlers.manager as mgr

    old = mgr.accounts.export_customers_xlsx
    mgr.accounts.export_customers_xlsx = export_fn
    try:
        call = _Call(data="admin:customers:export", user_id=111)
        with caplog.at_level("ERROR"):
            await manager_mod.admin_customers_export(call, db)
    finally:
        mgr.accounts.export_customers_xlsx = old

    # logger.exception() includes the traceback, which contains the exception message
    assert real_error in caplog.text
    assert "Admin customer export failed" in caplog.text
    # But the user must NOT see the internal error
    sent = call.message.answer.call_args.args[0]
    assert real_error not in sent


@pytest.mark.asyncio
async def test_user_with_no_orders_total_spent_is_zero(db):
    """User with zero orders: total_spent must be exactly 0, not None."""
    async with db.session() as s:
        s.add(User(platform_user_id=201, display_name="Zero Orders"))
        await s.commit()

    async with db.session() as s:
        xlsx = await accounts.export_customers_xlsx(s, admin_tg_id=111)

    ws = openpyxl.load_workbook(io.BytesIO(xlsx)).active
    row = [cell.value for cell in ws[2]]
    # Column 9=order_count, 10=total_spent
    assert row[9] == 0, f"order_count should be 0, got {row[9]}"
    assert row[10] == 0, f"total_spent should be 0, got {row[10]}"
