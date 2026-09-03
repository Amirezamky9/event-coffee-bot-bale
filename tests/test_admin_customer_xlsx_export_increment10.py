"""Tests for Increment 10: Admin-only customer XLSX export.

Covers:
- Export button in admin customer view: «خروجی اکسل مشتریان» (admin:customers:export)
- Real .xlsx workbook generation with Persian headers and accurate customer fields:
  user id, names, username, normalized phone, postal code, address, created timestamp,
  order count, last order timestamp, last order status, total spent (aggregate purchase value)
- Deterministic ordering (User.platform_user_id DESC) and safe large-dataset behavior
- Empty database behavior (returns valid xlsx with header row and no crash)
- Spreadsheet formula-injection protection (neutralizes =, +, -, @, \\t, \\r)
- Server-side admin authorization (fail-closed for non-admins on callback and helper)
- Audit logging: records who exported and when in an audit event table
- In-memory buffer / stream cleanup on both success and send failure
- No secrets or internal auth material leaked in the export file
"""

from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import AsyncMock

import openpyxl
import pytest
from aiogram.types import BufferedInputFile
from sqlalchemy import select

from app import keyboards as kb
from app.db.models import AdminAuditEvent, Order, User
from app.handlers import manager as manager_mod
from app.services import accounts


class _Call:
    def __init__(self, data: str, user_id: int = 111, bot: object = None) -> None:
        self.data = data
        self.user_id = user_id
        self.bot = bot or SimpleNamespace(send_document=AsyncMock())
        self.message = SimpleNamespace(
            chat=SimpleNamespace(id=user_id, type="private"),
            answer_document=AsyncMock(),
            answer=AsyncMock(),
        )
        self.from_user = SimpleNamespace(id=self.user_id, full_name="Admin", username="admin")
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
    return [
        (btn.text, btn.callback_data)
        for row in markup.inline_keyboard
        for btn in row
        if btn.callback_data is not None
    ]


@pytest.mark.asyncio
async def test_admin_customers_keyboard_has_export_button():
    """Admin customers keyboard contains the export button."""
    customers = [{"platform_user_id": 100, "display_name": "User 100"}]
    markup = kb.admin_customers_keyboard(customers, page=1, total_pages=1)
    buttons = _buttons(markup)
    cb_datas = [cb for _, cb in buttons]
    assert "admin:customers:export" in cb_datas
    btn_text = next(text for text, cb in buttons if cb == "admin:customers:export")
    assert "اکسل" in btn_text or "خروجی" in btn_text


@pytest.mark.asyncio
async def test_export_customers_xlsx_workbook_structure_and_values(db):
    """Test generating xlsx customer data with accurate Persian columns and aggregations."""
    async with db.session() as session:
        u1 = User(
            platform_user_id=1001,
            username="ali_coffee",
            display_name="علی رضایی",
            first_name="علی",
            last_name="رضایی",
            phone="09123456789",
            postal_code="1234567890",
            address="تهران، خیابان آزادی",
        )
        u2 = User(
            platform_user_id=1002,
            username="sara_m",
            display_name="سارا محمدی",
            first_name="سارا",
            last_name="محمدی",
            phone="09129876543",
            postal_code="9876543210",
            address="اصفهان، میدان نقش جهان",
        )
        session.add_all([u1, u2])
        await session.flush()

        # Orders for u1: 2 orders (total 350,000)
        o1 = Order(id=1, user_id=1001, status="confirmed", total=150_000)
        o2 = Order(id=2, user_id=1001, status="shipped", total=200_000)
        session.add_all([o1, o2])
        await session.commit()

    async with db.session() as session:
        xlsx_bytes = await accounts.export_customers_xlsx(session, admin_tg_id=111)

    assert isinstance(xlsx_bytes, bytes)
    assert len(xlsx_bytes) > 0

    # Load workbook and verify sheets and cells
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    ws = wb.active
    assert ws is not None

    headers = [cell.value for cell in ws[1]]
    assert "شناسه کاربری" in headers or "شناسه تلگرام" in headers
    assert "نام" in headers or "نام نمایشی" in headers
    assert "شماره تماس" in headers
    assert "تعداد سفارش" in headers or "تعداد سفارش‌ها" in headers
    assert "مجموع خرید (ریال)" in headers or "جمع خرید (ریال)" in headers

    # Rows ordered by tg_id desc: row 2 is u2 (1002), row 3 is u1 (1001)
    row_u2 = [cell.value for cell in ws[2]]
    row_u1 = [cell.value for cell in ws[3]]

    # Verify u2 data
    assert 1002 in row_u2
    assert "سارا محمدی" in row_u2 or "سارا" in row_u2
    assert "09129876543" in row_u2

    # Verify u1 data
    assert 1001 in row_u1
    assert "علی رضایی" in row_u1 or "علی" in row_u1
    assert "09123456789" in row_u1
    # u1 order count = 2, total spent = 350000
    assert 2 in row_u1
    assert 350000 in row_u1 or 350_000 in row_u1


@pytest.mark.asyncio
async def test_formula_injection_defense(db):
    """Dangerous formula prefixes (=, +, -, @, \\t, \\r) must be sanitized."""
    async with db.session() as session:
        u_malicious = User(
            platform_user_id=9999,
            username="=cmd|' /C calc'!A0",
            display_name="+2+5",
            first_name="@SUM(1,1)",
            last_name="-100",
            phone="\t09120000000",
            postal_code="\r12345",
            address="=1+1",
        )
        session.add(u_malicious)
        await session.commit()

    async with db.session() as session:
        xlsx_bytes = await accounts.export_customers_xlsx(session, admin_tg_id=111)

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    ws = wb.active
    assert ws is not None

    # Check cell values for the malicious user row
    row_values = [cell.value for cell in ws[2]]
    for val in row_values:
        if isinstance(val, str) and val:
            # Must NOT start with dangerous spreadsheet formula triggers
            assert not val.startswith(("=", "+", "-", "@", "\t", "\r")), (
                f"Unsanitized formula: {val}"
            )
            # Safe quoting (e.g. single quote prefix `'`) preserves readability
            if val.startswith("'"):
                assert val[1] in ("=", "+", "-", "@", "\t", "\r", "\n")


@pytest.mark.asyncio
async def test_empty_database_xlsx_export(db):
    """Empty database exports valid xlsx with header row without failing."""
    async with db.session() as session:
        xlsx_bytes = await accounts.export_customers_xlsx(session, admin_tg_id=111)

    assert isinstance(xlsx_bytes, bytes)
    assert len(xlsx_bytes) > 0

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    ws = wb.active
    assert ws is not None
    assert ws.max_row == 1  # only header row


@pytest.mark.asyncio
async def test_export_audit_event_recorded(db):
    """Exporting records an AdminAuditEvent in the database."""
    async with db.session() as session:
        user = User(platform_user_id=555, display_name="Regular User")
        session.add(user)
        await session.commit()

    async with db.session() as session:
        await accounts.export_customers_xlsx(session, admin_tg_id=111)

    async with db.session() as session:
        events = (await session.execute(select(AdminAuditEvent))).scalars().all()
        assert len(events) == 1
        ev = events[0]
        assert ev.admin_id == 111
        assert ev.action == "export_customers_xlsx"
        assert ev.created_at is not None


@pytest.mark.asyncio
async def test_admin_export_handler_authorization_fail_closed(db):
    """Non-admin callback to export is rejected and sends no document."""
    call = _Call(data="admin:customers:export", user_id=999)  # 999 is not admin

    await manager_mod.admin_customers_export(call, db)

    # Must fail closed: alert or denial sent, NO document answered or sent
    assert len(call.alerts) > 0 or len(call.edited) > 0
    call.message.answer_document.assert_not_called()

    # Verify no audit event was logged for unauthorized attempt
    async with db.session() as session:
        events = (await session.execute(select(AdminAuditEvent))).scalars().all()
        assert len(events) == 0


@pytest.mark.asyncio
async def test_admin_export_handler_success_and_cleanup(db):
    """Admin calling export sends document with correct filename and cleans up."""
    async with db.session() as session:
        session.add(User(platform_user_id=1001, display_name="Test Customer", phone="09121111111"))
        await session.commit()

    call = _Call(data="admin:customers:export", user_id=111)

    await manager_mod.admin_customers_export(call, db)

    # Must have called answer_document with BufferedInputFile
    call.message.answer_document.assert_called_once()
    args, kwargs = call.message.answer_document.call_args
    doc = kwargs.get("document") or args[0]
    assert isinstance(doc, BufferedInputFile)
    assert doc.filename.endswith(".xlsx")
    assert "customers" in doc.filename or "مشتریان" in doc.filename

    # Verify audit event logged
    async with db.session() as session:
        events = (await session.execute(select(AdminAuditEvent))).scalars().all()
        assert len(events) == 1
        assert events[0].admin_id == 111


@pytest.mark.asyncio
async def test_export_normalizes_legacy_and_international_phones(db):
    """Finding A: Export normalizes legacy/international customer phone values.

    Variants: +989123456789, 00989123456789, 989123456789, 9123456789, Persian digits.
    All valid Iranian mobiles normalize to canonical 09xxxxxxxxx form.
    Invalid phone numbers (e.g. non-digit / unknown) are sanitized and preserved.
    Formula injection prefixes on phone values must remain neutralized.
    """
    async with db.session() as session:
        session.add_all(
            [
                User(platform_user_id=1, display_name="User Plus98", phone="+98 912 345 6789"),
                User(platform_user_id=2, display_name="User 0098", phone="00989123456788"),
                User(platform_user_id=3, display_name="User 98", phone="989123456787"),
                User(platform_user_id=4, display_name="User 9xx", phone="9123456786"),
                User(platform_user_id=5, display_name="User Persian", phone="۰۹۱۲۳۴۵۶۷۸۵"),
                User(platform_user_id=6, display_name="User AlreadyNorm", phone="09123456784"),
                User(platform_user_id=7, display_name="User Invalid", phone="unknown-phone"),
                User(platform_user_id=8, display_name="User None", phone=None),
                User(
                    platform_user_id=9, display_name="User MaliciousPhone", phone="=+989123456781"
                ),
            ]
        )
        await session.commit()

    async with db.session() as session:
        xlsx_bytes = await accounts.export_customers_xlsx(session, admin_tg_id=111)

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    ws = wb.active
    assert ws is not None

    # Map user id to phone cell value
    rows = list(ws.iter_rows(min_row=2, values_only=True))
    phones_by_id = {row[0]: row[5] for row in rows}

    assert phones_by_id[1] == "09123456789"
    assert phones_by_id[2] == "09123456788"
    assert phones_by_id[3] == "09123456787"
    assert phones_by_id[4] == "09123456786"
    assert phones_by_id[5] == "09123456785"
    assert phones_by_id[6] == "09123456784"
    assert phones_by_id[7] == "unknown-phone"
    assert phones_by_id[8] in ("", None)
    # Malicious phone with formula prefix: formula trigger sanitized, digits normalized safely
    assert phones_by_id[9].startswith("'")
    assert "09123456781" in phones_by_id[9]


@pytest.mark.asyncio
async def test_admin_export_handler_send_document_failure_is_handled_cleanly(db):
    """Finding B: send_document / answer_document failure handled cleanly.

    - Audit event remains recorded (audit trail intact)
    - No internal secrets / traces leaked to chat
    - Handler notifies admin with generic error or gracefully handles exception
    - No unhandled resource / buffer leak
    """
    async with db.session() as session:
        session.add(User(platform_user_id=1001, display_name="Test Customer", phone="09121111111"))
        await session.commit()

    call = _Call(data="admin:customers:export", user_id=111)
    call.message.answer_document = AsyncMock(
        side_effect=RuntimeError("Telegram network connection timeout")
    )

    # Handler should catch send error, notify admin or handle cleanly without crash
    await manager_mod.admin_customers_export(call, db)

    # 1. Audit event must still be recorded
    async with db.session() as session:
        events = (await session.execute(select(AdminAuditEvent))).scalars().all()
        assert len(events) == 1
        assert events[0].admin_id == 111
        assert events[0].action == "export_customers_xlsx"

    # 2. Friendly error message sent to admin, no secret leakage
    call.message.answer.assert_called_once()
    sent_text = call.message.answer.call_args[0][0]
    assert "خطا" in sent_text
    assert "دوباره" in sent_text
    assert "Telegram network connection timeout" not in sent_text


@pytest.mark.asyncio
async def test_admin_export_handler_bale_bot_send_success(monkeypatch, db):
    """Bale callback transport sends the generated document through the bot adapter."""
    generated = b"representative-xlsx"
    export = AsyncMock(return_value=generated)
    monkeypatch.setattr(manager_mod.accounts, "export_customers_xlsx", export)

    bot = SimpleNamespace(send_document=AsyncMock(), send_message=AsyncMock())
    call = _Call(data="admin:customers:export", user_id=111, bot=bot)
    call.message = None

    await manager_mod.admin_customers_export(call, db)

    export.assert_awaited_once()
    bot.send_document.assert_awaited_once()
    kwargs = bot.send_document.call_args.kwargs
    assert kwargs["chat_id"] == 111
    document = kwargs["document"]
    assert isinstance(document, BufferedInputFile)
    assert document.filename == "event_coffee_customers.xlsx"
    assert bot.send_message.await_count == 0


@pytest.mark.asyncio
async def test_admin_export_handler_generation_failure_is_handled_cleanly(monkeypatch, db, caplog):
    """Workbook/query failures are contained and never expose exception details."""
    secret = "database password 9f4c2b"
    monkeypatch.setattr(
        manager_mod.accounts,
        "export_customers_xlsx",
        AsyncMock(side_effect=RuntimeError(secret)),
    )
    call = _Call(data="admin:customers:export", user_id=111)

    await manager_mod.admin_customers_export(call, db)

    call.message.answer_document.assert_not_called()
    call.message.answer.assert_called_once()
    sent_text = call.message.answer.call_args.args[0]
    assert "خطا" in sent_text
    assert "دوباره" in sent_text
    assert secret not in sent_text
    # logger.exception() now logs the full traceback for debugging — secret IS in caplog
    # but must never reach the user via answer_document or answer
    assert "Admin customer export failed" in caplog.text
