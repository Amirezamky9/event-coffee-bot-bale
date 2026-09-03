"""User (customer) repository."""

from __future__ import annotations

import io
import math
from typing import Any

import openpyxl
from sqlalchemy import String, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import texts
from app.db.models import AdminAuditEvent, Order, User
from app.validation import normalize_digits

MAX_CUSTOMERS_PAGE_SIZE = 20
CUSTOMERS_PAGE_SIZE = 20


def _phone_search_terms(value: str) -> set[str]:
    """Return phone variants; stored phones use validate_phone's 09... form."""
    compact = "".join(ch for ch in normalize_digits(value) if ch.isdigit())
    if not compact:
        return set()
    terms = {compact}
    if compact.startswith("98") and len(compact) >= 10:
        terms.add("0" + compact[2:])
    elif compact.startswith("9"):
        terms.add("0" + compact)
    return terms


def _like(column: Any, value: str) -> Any:
    """Contains match with LIKE wildcards escaped as literals."""
    return column.contains(value, autoescape=True)


async def upsert_user(
    session: AsyncSession,
    *,
    tg_id: int,
    username: str | None,
    display_name: str | None,
) -> User:
    """Insert the user on first contact, else refresh display fields."""
    user = await session.get(User, tg_id)
    if user is None:
        user = User(tg_id=tg_id, username=username, display_name=display_name)
        session.add(user)
    else:
        if username is not None:
            user.username = username
        if display_name is not None:
            user.display_name = display_name
    await session.commit()
    return user


async def get_user(session: AsyncSession, tg_id: int) -> User | None:
    return await session.get(User, tg_id)


async def increment_rejection(session: AsyncSession, user_id: int) -> int:
    """Increment rejection_count and block if >= 3. Returns new count."""
    user = await session.get(User, user_id)
    if user is None:
        return 0
    user.rejection_count = (user.rejection_count or 0) + 1
    if user.rejection_count >= 3:
        user.is_blocked = True
    await session.commit()
    return user.rejection_count


async def reset_rejection(session: AsyncSession, user_id: int) -> None:
    """Clear rejection_count and is_blocked."""
    user = await session.get(User, user_id)
    if user is None:
        return
    user.rejection_count = 0
    user.is_blocked = False
    await session.commit()


async def set_blocked(session: AsyncSession, user_id: int, blocked: bool) -> None:
    """Set is_blocked directly."""
    user = await session.get(User, user_id)
    if user is None:
        return
    user.is_blocked = blocked
    await session.commit()


async def update_contact(
    session: AsyncSession,
    tg_id: int,
    *,
    first_name: str | None = None,
    last_name: str | None = None,
    phone: str,
    postal_code: str,
    address: str,
) -> None:
    """Persist the customer's shipping/contact details (after checkout confirm)."""
    user = await session.get(User, tg_id)
    if user is None:
        return
    if first_name is not None:
        user.first_name = first_name
    if last_name is not None:
        user.last_name = last_name
    user.phone = phone
    user.postal_code = postal_code
    user.address = address
    await session.commit()


async def search_customers_paged(
    session: AsyncSession,
    query: str,
    page: int,
    page_size: int = MAX_CUSTOMERS_PAGE_SIZE,
) -> tuple[list[dict[str, Any]], int, int]:
    """Search by ID, names, username, or phone, with deterministic pagination."""
    page_size = max(1, min(page_size, MAX_CUSTOMERS_PAGE_SIZE))
    term = normalize_digits(query.strip())
    filters = []
    if term:
        criteria = [
            _like(User.display_name, term),
            _like(User.first_name, term),
            _like(User.last_name, term),
            _like(User.username, term.lstrip("@")),
        ]
        criteria.extend(_like(User.phone, p) for p in _phone_search_terms(term))
        if term.isdigit():
            criteria.append(_like(func.cast(User.tg_id, String), term))
        filters.append(or_(*criteria))

    count_total = await session.scalar(select(func.count(User.tg_id)).where(*filters))
    total = int(count_total or 0)
    total_pages = max(1, math.ceil(total / page_size)) if total else 1
    page = max(1, min(page, total_pages))
    rows = await session.execute(
        select(
            User.tg_id,
            User.username,
            User.display_name,
            User.first_name,
            User.last_name,
            User.phone,
            func.count(Order.id),
        )
        .outerjoin(Order, Order.user_id == User.tg_id)
        .where(*filters)
        .group_by(User.tg_id)
        .order_by(User.tg_id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return (
        [
            {
                "tg_id": tg_id,
                "username": username,
                "display_name": display_name,
                "first_name": first_name,
                "last_name": last_name,
                "phone": phone,
                "order_count": order_count,
            }
            for tg_id, username, display_name, first_name, last_name, phone, order_count in rows
        ],
        page,
        total_pages,
    )


async def list_customers_paged(
    session: AsyncSession, page: int, page_size: int = CUSTOMERS_PAGE_SIZE
) -> tuple[list[dict[str, Any]], int, int]:
    """All users with their order counts, newest-first, one page at a time."""
    count_total = await session.scalar(select(func.count(User.tg_id)))
    total = int(count_total or 0)
    total_pages = max(1, math.ceil(total / page_size)) if total else 1
    page = max(1, min(page, total_pages))
    rows = await session.execute(
        select(
            User.tg_id,
            User.username,
            User.display_name,
            User.phone,
            func.count(Order.id),
        )
        .outerjoin(Order, Order.user_id == User.tg_id)
        .group_by(User.tg_id)
        .order_by(User.tg_id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return (
        [
            {
                "tg_id": tg_id,
                "username": username,
                "display_name": display_name,
                "phone": phone,
                "order_count": order_count,
            }
            for tg_id, username, display_name, phone, order_count in rows
        ],
        page,
        total_pages,
    )


async def list_customers(session: AsyncSession) -> list[dict[str, Any]]:
    """All users, retained for tests / small admin views."""
    first, _, _ = await list_customers_paged(session, page=1, page_size=10_000)
    return first


def _sanitize_cell_text(value: str | None) -> str:
    """Sanitize strings against spreadsheet formula injection (CSV/XLSX injection).

    Prepends a single quote if the string begins with =, +, -, @, \\t, or \\r.
    """
    if not value:
        return ""
    if value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def _normalize_phone_for_export(value: str | None) -> str:
    """Normalize customer phone to canonical 09xxxxxxxxx while preserving formula safety."""
    if not value:
        return ""
    v = value.strip()
    formula_char = v[0] if v and v[0] in ("=", "@") else ""
    compact = "".join(ch for ch in normalize_digits(v) if ch.isdigit())
    if compact:
        if compact.startswith("0098") and len(compact) >= 12:
            compact = "0" + compact[4:]
        elif compact.startswith("98") and len(compact) >= 10:
            compact = "0" + compact[2:]
        elif compact.startswith("9") and len(compact) == 10:
            compact = "0" + compact
        if len(compact) == 11 and compact.startswith("09"):
            if formula_char:
                return f"'{formula_char}{compact}"
            return compact
    return _sanitize_cell_text(v)


async def export_customers_xlsx(session: AsyncSession, *, admin_tg_id: int) -> bytes:
    """Generate an Excel (.xlsx) workbook containing all customers and log audit event.

    Includes user ID, names, username, phone, postal code, address, created timestamp,
    order count, last order timestamp, last order status, and total spent.

    Ordered deterministically by User.tg_id DESC.
    """
    # 1. Audit event logging
    audit = AdminAuditEvent(
        admin_id=admin_tg_id,
        action="export_customers_xlsx",
        details={},
    )
    session.add(audit)
    await session.commit()

    # 2. Query aggregate customer data and last order info
    last_orders = (
        select(
            Order.user_id,
            Order.status,
            Order.created_at,
            func.row_number()
            .over(partition_by=Order.user_id, order_by=Order.id.desc())
            .label("rn"),
        )
    ).subquery()

    order_totals = (
        select(
            Order.user_id,
            func.count(Order.id).label("order_count"),
            func.coalesce(func.sum(Order.total), 0).label("total_spent"),
        )
        .group_by(Order.user_id)
        .subquery()
    )

    stmt = (
        select(
            User,
            func.coalesce(order_totals.c.order_count, 0),
            func.coalesce(order_totals.c.total_spent, 0),
            last_orders.c.created_at,
            last_orders.c.status,
        )
        .outerjoin(order_totals, User.tg_id == order_totals.c.user_id)
        .outerjoin(
            last_orders,
            (User.tg_id == last_orders.c.user_id) & (last_orders.c.rn == 1),
        )
        .order_by(User.tg_id.desc())
    )

    results = (await session.execute(stmt)).all()

    # 3. Build xlsx workbook in memory
    wb = openpyxl.Workbook()
    ws = wb.active
    if ws is None:
        ws = wb.create_sheet(title="مشتریان")
    else:
        ws.title = "مشتریان"

    headers = [
        "شناسه کاربری",
        "نام کاربری",
        "نام نمایشی",
        "نام",
        "نام خانوادگی",
        "شماره تماس",
        "کد پستی",
        "آدرس",
        "تاریخ عضویت",
        "تعداد سفارش‌ها",
        "مجموع خرید (ریال)",
        "تاریخ آخرین سفارش",
        "وضعیت آخرین سفارش",
    ]
    ws.append(headers)

    for user, order_count, total_spent, last_order_date, last_order_status in results:
        created_str = user.created_at.strftime("%Y-%m-%d %H:%M") if user.created_at else ""
        last_order_str = last_order_date.strftime("%Y-%m-%d %H:%M") if last_order_date else ""
        status_label = (
            texts.STATUS_LABELS.get(last_order_status, last_order_status)
            if last_order_status
            else ""
        )

        row = [
            user.tg_id,
            _sanitize_cell_text(f"@{user.username}" if user.username else ""),
            _sanitize_cell_text(user.display_name),
            _sanitize_cell_text(user.first_name),
            _sanitize_cell_text(user.last_name),
            _normalize_phone_for_export(user.phone),
            _sanitize_cell_text(user.postal_code),
            _sanitize_cell_text(user.address),
            created_str,
            order_count,
            total_spent,
            last_order_str,
            status_label,
        ]
        ws.append(row)

    output = io.BytesIO()
    try:
        wb.save(output)
        return output.getvalue()
    finally:
        output.close()
