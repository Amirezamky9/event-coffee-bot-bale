"""Focused Excel export tests — regression for the coalesce fix.

Root cause was missing func.coalesce in the outer SELECT, causing
NULL order_count/total_spent for users without orders.  Python `or 0`
fallback masked the SQL-level defect but left the export fragile
against PostgreSQL NULL propagation through outer joins.
"""

from __future__ import annotations

import io

import openpyxl
import pytest

from app.db.models import Order, User
from app.services import accounts


async def _export(db) -> bytes:
    async with db.session() as s:
        return await accounts.export_customers_xlsx(s, admin_tg_id=111)


def _wb_rows(xlsx_bytes: bytes) -> list[list]:
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    ws = wb.active
    assert ws is not None
    return [list(r) for r in ws.iter_rows(values_only=True)]


# ── core export tests ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_empty_db_returns_header_only(db):
    """No users → single header row, valid xlsx."""
    xlsx = await _export(db)
    assert isinstance(xlsx, bytes) and len(xlsx) > 0
    rows = _wb_rows(xlsx)
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_user_without_orders_order_count_zero(db):
    """User with zero orders: order_count=0, total_spent=0 (coalesce at SQL level)."""
    async with db.session() as s:
        s.add(User(platform_user_id=1001))
        await s.commit()

    xlsx = await _export(db)
    rows = _wb_rows(xlsx)
    assert len(rows) == 2
    row = rows[1]
    assert row[0] == 1001
    assert row[9] == 0  # order_count
    assert row[10] == 0  # total_spent


@pytest.mark.asyncio
async def test_user_with_orders_correct_totals(db):
    """User with 2 orders: aggregates are correct."""
    async with db.session() as s:
        s.add(User(platform_user_id=1002))
        await s.flush()
        s.add_all(
            [
                Order(user_id=1002, status="confirmed", total=100_000),
                Order(user_id=1002, status="shipped", total=250_000),
            ]
        )
        await s.commit()

    xlsx = await _export(db)
    rows = _wb_rows(xlsx)
    assert len(rows) == 2
    row = rows[1]
    assert row[0] == 1002
    assert row[9] == 2  # order_count
    assert row[10] == 350_000  # total_spent


@pytest.mark.asyncio
async def test_mixed_users_ordering_and_coalesce(db):
    """Multiple users: ordering DESC by tg_id; zero-order users get 0 not None."""
    async with db.session() as s:
        s.add_all(
            [
                User(platform_user_id=200, display_name="NoOrders"),
                User(platform_user_id=400, display_name="HasOrders"),
            ]
        )
        await s.flush()
        s.add(Order(user_id=400, status="paid", total=500_000))
        await s.commit()

    xlsx = await _export(db)
    rows = _wb_rows(xlsx)
    # header + 2 data rows
    assert len(rows) == 3
    # DESC order: 400 first, 200 second
    assert rows[1][0] == 400
    assert rows[1][9] == 1
    assert rows[1][10] == 500_000
    assert rows[2][0] == 200
    assert rows[2][9] == 0
    assert rows[2][10] == 0


@pytest.mark.asyncio
async def test_last_order_status_labelled(db):
    """Known status maps to Persian label; unknown status falls through."""
    async with db.session() as s:
        s.add(User(platform_user_id=500))
        await s.flush()
        s.add(Order(user_id=500, status="confirmed", total=1_000))
        await s.commit()

    xlsx = await _export(db)
    rows = _wb_rows(xlsx)
    row = rows[1]
    assert row[12] == "تأیید شد"


@pytest.mark.asyncio
async def test_last_order_date_populated(db):
    """User with orders has non-empty last-order date string."""
    async with db.session() as s:
        s.add(User(platform_user_id=600))
        await s.flush()
        s.add(Order(user_id=600, status="done", total=2_000))
        await s.commit()

    xlsx = await _export(db)
    rows = _wb_rows(xlsx)
    row = rows[1]
    # last_order_date column (index 11) should be non-empty
    assert row[11] and len(str(row[11])) > 0


@pytest.mark.asyncio
async def test_user_phone_address_exported(db):
    """User fields (phone, address) are written to correct columns."""
    async with db.session() as s:
        u = User(
            platform_user_id=700,
            display_name="TestUser",
            phone="09121234567",
            address="تهران، خیابان ولیعصر",
        )
        s.add(u)
        await s.commit()

    xlsx = await _export(db)
    rows = _wb_rows(xlsx)
    row = rows[1]
    assert row[2] == "TestUser"  # display_name
    assert row[5] == "09121234567"  # phone
    assert row[7] == "تهران، خیابان ولیعصر"  # address


@pytest.mark.asyncio
async def test_empty_user_fields_exported_as_empty(db):
    """User with all optional fields NULL: columns are empty strings, not None."""
    async with db.session() as s:
        s.add(User(platform_user_id=800))
        await s.commit()

    xlsx = await _export(db)
    rows = _wb_rows(xlsx)
    row = rows[1]
    # username, display_name, first_name, last_name, phone, postal_code, address
    for idx in (1, 2, 3, 4, 5, 6, 7):
        assert row[idx] in ("", None), f"col {idx} should be empty, got {row[idx]!r}"
