"""Focused tests for Excel export: direct function call, handler boundary, edge cases.

Recovery hotfix 2: verify export_customers_xlsx works with representative
data patterns including NULL fields, unknown statuses, and empty DB.
Also validates the handler correctly surfaces (not swallows) generation errors.
"""

from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import openpyxl
import pytest
from sqlalchemy import select

from app.db.models import AdminAuditEvent, Order, User
from app.handlers import manager as manager_mod
from app.services import accounts


class _FakeSettings:
    admin_ids = {111}

    def is_admin(self, tg_id: int) -> bool:
        return tg_id in self.admin_ids


@pytest.fixture(autouse=True)
def _patch_settings(monkeypatch):
    fake = _FakeSettings()
    monkeypatch.setattr("app.handlers.manager.get_settings", lambda: fake)
    monkeypatch.setattr("app.config.get_settings", lambda: fake)


class _Call:
    def __init__(self, data: str, user_id: int = 111, bot: object = None):
        self.data = data
        self.user_id = user_id
        self.bot = bot or SimpleNamespace(send_document=AsyncMock())
        self.message = SimpleNamespace(
            chat=SimpleNamespace(id=user_id, type="private"),
            answer=AsyncMock(),
        )
        self.from_user = SimpleNamespace(
            id=self.user_id, full_name="Admin", username="admin"
        )
        self.alerts: list = []
        self.edited: list = []
        self.id = "query_test"
        self.chat_instance = "ci"

    async def answer(self, *args, **kwargs):
        self.alerts.append((args, kwargs))


# --- Direct function tests ---


@pytest.mark.asyncio
async def test_export_empty_database(db):
    """Export with no users returns valid xlsx with only header row."""
    async with db.session() as session:
        xlsx = await accounts.export_customers_xlsx(session, admin_tg_id=111)

    assert isinstance(xlsx, bytes)
    assert len(xlsx) > 0
    wb = openpyxl.load_workbook(io.BytesIO(xlsx))
    ws = wb.active
    assert ws is not None
    assert ws.max_row == 1  # header only


@pytest.mark.asyncio
async def test_export_users_with_null_optional_fields(db):
    """Users with all optional fields NULL export without crash."""
    async with db.session() as session:
        # User with no optional fields set
        u = User(platform_user_id=5001)
        session.add(u)
        await session.commit()

    async with db.session() as session:
        xlsx = await accounts.export_customers_xlsx(session, admin_tg_id=111)

    wb = openpyxl.load_workbook(io.BytesIO(xlsx))
    ws = wb.active
    assert ws is not None
    assert ws.max_row == 2  # header + 1 user
    row = [c.value for c in ws[2]]
    assert row[0] == 5001  # tg_id
    assert row[9] == 0  # order_count
    assert row[10] == 0  # total_spent


@pytest.mark.asyncio
async def test_export_users_with_orders(db):
    """Users with orders: order_count and total_spent aggregate correctly."""
    async with db.session() as session:
        u1 = User(platform_user_id=6001, display_name="Customer A", phone="09121111111")
        u2 = User(platform_user_id=6002, display_name="Customer B", phone="09122222222")
        session.add_all([u1, u2])
        await session.flush()

        session.add_all([
            Order(user_id=6001, status="confirmed", total=150_000),
            Order(user_id=6001, status="shipped", total=200_000),
            Order(user_id=6002, status="done", total=300_000),
        ])
        await session.commit()

    async with db.session() as session:
        xlsx = await accounts.export_customers_xlsx(session, admin_tg_id=111)

    wb = openpyxl.load_workbook(io.BytesIO(xlsx))
    ws = wb.active
    assert ws is not None

    # Map tg_id -> row values
    rows = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        rows[row[0]] = list(row)

    # u1: 2 orders, 350000 total
    assert rows[6001][9] == 2  # order_count
    assert rows[6001][10] == 350_000  # total_spent
    # u2: 1 order, 300000 total
    assert rows[6002][9] == 1
    assert rows[6002][10] == 300_000


@pytest.mark.asyncio
async def test_export_unknown_status_survives(db):
    """Order with status not in STATUS_LABELS doesn't crash export."""
    async with db.session() as session:
        u = User(platform_user_id=7001, display_name="Future User")
        session.add(u)
        await session.flush()
        o = Order(user_id=7001, status="future_unknown_status", total=99999)
        session.add(o)
        await session.commit()

    async with db.session() as session:
        xlsx = await accounts.export_customers_xlsx(session, admin_tg_id=111)

    assert len(xlsx) > 0
    wb = openpyxl.load_workbook(io.BytesIO(xlsx))
    ws = wb.active
    row = [c.value for c in ws[2]]
    assert row[12] == "future_unknown_status"  # raw status used as fallback


@pytest.mark.asyncio
async def test_export_ordering_is_tg_id_desc(db):
    """Export is ordered by tg_id descending (newest first)."""
    async with db.session() as session:
        session.add_all([
            User(platform_user_id=100, display_name="Low ID"),
            User(platform_user_id=900, display_name="High ID"),
            User(platform_user_id=500, display_name="Mid ID"),
        ])
        await session.commit()

    async with db.session() as session:
        xlsx = await accounts.export_customers_xlsx(session, admin_tg_id=111)

    wb = openpyxl.load_workbook(io.BytesIO(xlsx))
    ws = wb.active
    ids = [ws.cell(row=r, column=1).value for r in range(2, ws.max_row + 1)]
    assert ids == [900, 500, 100]


# --- Handler boundary tests ---


@pytest.mark.asyncio
async def test_handler_sends_document_on_success(db, monkeypatch):
    """Handler sends document via bale_client.send_document on successful export."""
    mock_client = MagicMock()
    mock_client.send_document = AsyncMock(return_value={"message_id": 1})
    monkeypatch.setattr(
        manager_mod.bale_client, "get_client", lambda: mock_client
    )

    async with db.session() as session:
        session.add(User(platform_user_id=8001, display_name="Test"))
        await session.commit()

    call = _Call(data="admin:customers:export")
    await manager_mod.admin_customers_export(call, db)

    mock_client.send_document.assert_called_once()
    _, kwargs = mock_client.send_document.call_args
    assert kwargs["chat_id"] == 111
    assert kwargs["filename"].endswith(".xlsx")


@pytest.mark.asyncio
async def test_handler_cleans_up_temp_file(db, monkeypatch):
    """Temp xlsx file is removed after send (no disk leak)."""
    from pathlib import Path as _Path
    created_paths: list[_Path] = []

    async def _capture_send(chat_id, document, filename, caption=""):
        """Capture the Path before send so we can verify cleanup."""
        created_paths.append(document)
        return {"message_id": 1}

    mock_client = MagicMock()
    mock_client.send_document = AsyncMock(side_effect=_capture_send)
    monkeypatch.setattr(
        manager_mod.bale_client, "get_client", lambda: mock_client
    )

    async with db.session() as session:
        session.add(User(platform_user_id=8003, display_name="TempTest"))
        await session.commit()

    call = _Call(data="admin:customers:export")
    await manager_mod.admin_customers_export(call, db)

    assert len(created_paths) == 1
    doc_path = created_paths[0]
    assert not doc_path.exists(), f"Temp file {doc_path} was not cleaned up"


@pytest.mark.asyncio
async def test_handler_rejects_non_admin(db):
    """Non-admin callback is denied without calling export."""
    call = _Call(data="admin:customers:export", user_id=999)
    await manager_mod.admin_customers_export(call, db)

    assert len(call.alerts) > 0 or len(call.edited) > 0


@pytest.mark.asyncio
async def test_handler_send_failure_does_not_leak_secret(db, monkeypatch):
    """Send failure: admin gets generic error, secret not in response."""
    mock_client = MagicMock()
    mock_client.send_document = AsyncMock(side_effect=RuntimeError("net fail"))
    monkeypatch.setattr(
        manager_mod.bale_client, "get_client", lambda: mock_client
    )

    async with db.session() as session:
        session.add(User(platform_user_id=8002, display_name="Test"))
        await session.commit()

    call = _Call(data="admin:customers:export")
    await manager_mod.admin_customers_export(call, db)

    # Audit still recorded
    async with db.session() as session:
        evs = (await session.execute(select(AdminAuditEvent))).scalars().all()
        assert len(evs) == 1

    # Generic error sent, no secret leakage
    call.message.answer.assert_called_once()
    assert "net fail" not in str(call.message.answer.call_args)


@pytest.mark.asyncio
async def test_handler_generation_error_surfaced_not_swallowed(monkeypatch, db, caplog):
    """Generation failure: the handler logs the exception and sends generic error.

    Key recovery hotfix: the handler MUST log the actual exception via
    logger.exception (not just a generic message) so the root cause is visible
    in container logs. The existing handler already does this correctly.
    """
    real_error = RuntimeError("simulated DB connection lost")
    monkeypatch.setattr(
        manager_mod.accounts,
        "export_customers_xlsx",
        AsyncMock(side_effect=real_error),
    )
    call = _Call(data="admin:customers:export")

    await manager_mod.admin_customers_export(call, db)

    # Exception is logged with full traceback
    assert "Admin customer export failed" in caplog.text
    assert "simulated DB connection lost" in caplog.text

    # User gets generic error, not the internal exception
    call.message.answer.assert_called_once()
    assert "simulated DB connection lost" not in str(
        call.message.answer.call_args
    )
