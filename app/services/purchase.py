"""Payment-receipt submission, admin two-stage approval, and order status.

Everything irreversible state change appends a row to ``order_events`` (audit).
The admin "confirm before decide" step lives in the handler layer; this module
only mutates after the final confirmation.
"""

from __future__ import annotations

import asyncio
import math
from collections import defaultdict
from contextlib import AsyncExitStack
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    AdminReceiptDelivery,
    BalePaymentTransaction,
    Order,
    OrderEvent,
    OrderItem,
    PaymentReceipt,
    Product,
)
from app.services.checkout import (
    InsufficientStockError,
    _get_product_lock,
)

_ORDER_LOCKS: dict[tuple[asyncio.AbstractEventLoop, int], asyncio.Lock] = {}


def _get_order_lock(order_id: int) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    key = (loop, order_id)
    if key not in _ORDER_LOCKS:
        _ORDER_LOCKS[key] = asyncio.Lock()
    return _ORDER_LOCKS[key]


def _utcnow() -> datetime:
    return datetime.now(UTC)


ORDER_STATUSES = ("new", "confirmed", "shipped", "done", "cancelled")

STATUS_PAID = "paid"
STATUS_REJECTED = "payment_rejected"

# A customer may submit a receipt photo at most twice per order. The count is
# the number of rows in payment_receipts for that order (multi-row since C2).
MAX_RECEIPTS_PER_ORDER = 2


class BadTransition(Exception):
    """Raised for an order/status transition that isn't allowed here."""


class ReceiptLimitError(Exception):
    """Raised when a customer is past their allowed receipt attempts."""


def _item_grams(item: OrderItem) -> int:
    if item.allocated_grams > 0:
        return item.allocated_grams
    w = item.weight_grams or 250
    return item.qty * w


async def save_receipt(
    session: AsyncSession,
    *,
    order_id: int,
    file_id: str,
    unique_id: str | None,
    actor_id: int = 0,
) -> PaymentReceipt:
    """Record the submitted photo and log an audit event (multi-row).

    Callers must check :func:`receipt_count` against
    :data:`MAX_RECEIPTS_PER_ORDER` first — this function deliberately does not
    enforce the limit so the check stays one explicit call in the handler.
    """
    receipt = PaymentReceipt(order_id=order_id, file_id=file_id, unique_id=unique_id)
    session.add(receipt)
    session.add(
        OrderEvent(
            order_id=order_id,
            event="receipt_submitted",
            actor_type="customer",
            actor_id=actor_id,
            delta_grams=0,
            note="customer uploaded a payment photo",
        )
    )
    await session.commit()
    return receipt


async def record_receipt_delivery(
    session: AsyncSession,
    *,
    order_id: int,
    admin_id: int,
    message_id: int,
    receipt_id: int | None = None,
) -> AdminReceiptDelivery:
    """Track a notification message sent to an admin for a receipt/order."""
    delivery = AdminReceiptDelivery(
        receipt_id=receipt_id,
        order_id=order_id,
        admin_id=admin_id,
        message_id=message_id,
    )
    session.add(delivery)
    await session.commit()
    return delivery


async def get_receipt_deliveries(
    session: AsyncSession,
    *,
    order_id: int,
    receipt_id: int | None = None,
) -> list[AdminReceiptDelivery]:
    """Fetch all admin message delivery refs for an order or specific receipt."""
    stmt = select(AdminReceiptDelivery).where(AdminReceiptDelivery.order_id == order_id)
    if receipt_id is not None:
        stmt = stmt.where(AdminReceiptDelivery.receipt_id == receipt_id)
    stmt = stmt.order_by(AdminReceiptDelivery.id.asc())
    return list((await session.scalars(stmt)).all())


async def receipt_count(session: AsyncSession, order_id: int) -> int:
    """How many receipt photos have been saved for this order (0..N)."""
    total = await session.scalar(
        select(func.count(PaymentReceipt.id)).where(PaymentReceipt.order_id == order_id)
    )
    return int(total or 0)


async def receipt_attempts_remaining(session: AsyncSession, order_id: int) -> int:
    return max(0, MAX_RECEIPTS_PER_ORDER - await receipt_count(session, order_id))


async def order_awaiting_payment(session: AsyncSession, order_id: int) -> Order | None:
    """An order still in 'new' (payment pending) — the only kind that accepts a receipt."""
    obj = await session.get(Order, order_id)
    if obj is None or obj.status != "new":
        return None
    return obj


async def mark_delivery_synced(
    session: AsyncSession,
    delivery_id: int,
    *,
    actor_id: int,
    status: str,
) -> None:
    """Persist successful sync outcome on an admin receipt delivery."""
    delivery = await session.get(AdminReceiptDelivery, delivery_id)
    if delivery is not None:
        delivery.synced_at = _utcnow()
        delivery.sync_status = "synced"
        delivery.final_actor_id = actor_id
        delivery.final_status = status
        await session.commit()


async def mark_delivery_failed(
    session: AsyncSession,
    delivery_id: int,
    *,
    actor_id: int,
    status: str,
) -> None:
    """Persist failed sync outcome on an admin receipt delivery."""
    delivery = await session.get(AdminReceiptDelivery, delivery_id)
    if delivery is not None:
        delivery.sync_status = "failed"
        delivery.final_actor_id = actor_id
        delivery.final_status = status
        await session.commit()


async def get_unsynced_receipt_deliveries(
    session: AsyncSession,
    *,
    order_id: int | None = None,
) -> list[tuple[AdminReceiptDelivery, Order]]:
    """Return deliveries for decided orders (status != 'new') needing sync (synced_at IS NULL)."""
    stmt = (
        select(AdminReceiptDelivery, Order)
        .join(Order, AdminReceiptDelivery.order_id == Order.id)
        .where(Order.status != "new", AdminReceiptDelivery.synced_at.is_(None))
        .order_by(AdminReceiptDelivery.id.asc())
    )
    if order_id is not None:
        stmt = stmt.where(AdminReceiptDelivery.order_id == order_id)
    rows = (await session.execute(stmt)).all()
    return [(row[0], row[1]) for row in rows]


async def cancel_pending_payment(
    session: AsyncSession, order_id: int, *, actor_id: int = 0
) -> Order:
    """Cancel only an order that is still awaiting payment and release its reservation."""
    async with _get_order_lock(order_id):
        # Read / lock order within critical section
        order_stmt = select(Order).where(Order.id == order_id)
        if session.bind and session.bind.dialect.name == "postgresql":
            order_stmt = order_stmt.with_for_update()
        order = (await session.scalars(order_stmt)).first()
        if order is None or order.status != "new":
            raise BadTransition("order no longer pending payment")

        items = await get_order_items(session, order_id)
        product_ids = sorted({it.product_id for it in items if it.product_id is not None})

        async with AsyncExitStack() as stack:
            for pid in product_ids:
                await stack.enter_async_context(_get_product_lock(pid))

            stmt = select(Product).where(Product.id.in_(product_ids)).order_by(Product.id)
            if session.bind and session.bind.dialect.name == "postgresql":
                stmt = stmt.with_for_update()
            prods = (await session.scalars(stmt)).all()
            prod_map = {p.id: p for p in prods}

            released_grams = 0
            if order.allocated_grams > 0:
                for it in items:
                    if it.product_id and it.product_id in prod_map:
                        p = prod_map[it.product_id]
                        grams = _item_grams(it)
                        p.order_reserved_grams = max(0, p.order_reserved_grams - grams)
                released_grams = order.allocated_grams
                order.allocated_grams = 0

            order.status = "cancelled"
            session.add(
                OrderEvent(
                    order_id=order_id,
                    event="status:cancelled",
                    actor_type="customer",
                    actor_id=actor_id,
                    delta_grams=-released_grams,
                    note=None,
                )
            )
            await session.commit()
            return order


async def mark_paid(
    session: AsyncSession,
    order_id: int,
    *,
    admin_id: int = 0,
    actor_type: str = "admin",
    event_note: str = "admin approved payment",
    payment_transaction: BalePaymentTransaction | None = None,
) -> Order:
    """Convert a reserved order to sold, optionally recording native payment."""
    if actor_type != "admin" and payment_transaction is None:
        raise ValueError("native payment requires a transaction")

    async with _get_order_lock(order_id):
        order_stmt = select(Order).where(Order.id == order_id)
        if session.bind and session.bind.dialect.name == "postgresql":
            order_stmt = order_stmt.with_for_update()
        order = (await session.scalars(order_stmt)).first()
        if order is None:
            raise ValueError("order does not exist")
        if order.status != "new":
            raise BadTransition("order no longer pending payment")

        items = await get_order_items(session, order_id)
        product_ids = sorted({it.product_id for it in items if it.product_id is not None})

        async with AsyncExitStack() as stack:
            for pid in product_ids:
                await stack.enter_async_context(_get_product_lock(pid))

            stmt = select(Product).where(Product.id.in_(product_ids)).order_by(Product.id)
            if session.bind and session.bind.dialect.name == "postgresql":
                stmt = stmt.with_for_update()
            prods = (await session.scalars(stmt)).all()
            prod_map = {p.id: p for p in prods}

            for it in items:
                if it.product_id and it.product_id in prod_map:
                    p = prod_map[it.product_id]
                    grams = _item_grams(it)
                    p.order_reserved_grams = max(0, p.order_reserved_grams - grams)
                    p.sold_grams += grams

            order.status = STATUS_PAID
            if payment_transaction is not None:
                order.payment_method = "bale_pay"
                order.bale_transaction_id = payment_transaction.transaction_id
                session.add(payment_transaction)
            session.add(
                OrderEvent(
                    order_id=order_id,
                    event="paid",
                    actor_type=actor_type,
                    actor_id=admin_id,
                    delta_grams=0,
                    note=event_note,
                )
            )
            await session.commit()
            return order


async def reject_payment(
    session: AsyncSession, order_id: int, reason: str, *, admin_id: int = 0
) -> Order:
    async with _get_order_lock(order_id):
        order_stmt = select(Order).where(Order.id == order_id)
        if session.bind and session.bind.dialect.name == "postgresql":
            order_stmt = order_stmt.with_for_update()
        order = (await session.scalars(order_stmt)).first()
        if order is None:
            raise ValueError("order does not exist")
        if order.status != "new":
            raise BadTransition("order no longer pending payment")

        items = await get_order_items(session, order_id)
        product_ids = sorted({it.product_id for it in items if it.product_id is not None})

        async with AsyncExitStack() as stack:
            for pid in product_ids:
                await stack.enter_async_context(_get_product_lock(pid))

            stmt = select(Product).where(Product.id.in_(product_ids)).order_by(Product.id)
            if session.bind and session.bind.dialect.name == "postgresql":
                stmt = stmt.with_for_update()
            prods = (await session.scalars(stmt)).all()
            prod_map = {p.id: p for p in prods}

            released_grams = 0
            if order.allocated_grams > 0:
                for it in items:
                    if it.product_id and it.product_id in prod_map:
                        p = prod_map[it.product_id]
                        grams = _item_grams(it)
                        p.order_reserved_grams = max(0, p.order_reserved_grams - grams)
                released_grams = order.allocated_grams
                order.allocated_grams = 0

            order.status = STATUS_REJECTED
            session.add(
                OrderEvent(
                    order_id=order_id,
                    event="payment_rejected",
                    actor_type="admin",
                    actor_id=admin_id,
                    delta_grams=-released_grams,
                    note=(reason or "")[:500],
                )
            )
            await session.commit()
            return order


async def resubmit_receipt(
    session: AsyncSession, order_id: int, *, actor_id: int = 0
) -> Order | None:
    """Move a rejected order back to 'new' so the customer can re-submit,
    re-reserving stock if available or failing closed."""
    async with _get_order_lock(order_id):
        order_stmt = select(Order).where(Order.id == order_id)
        if session.bind and session.bind.dialect.name == "postgresql":
            order_stmt = order_stmt.with_for_update()
        order = (await session.scalars(order_stmt)).first()
        if order is None or order.status != STATUS_REJECTED:
            return None

        items = await get_order_items(session, order_id)
        product_ids = sorted({it.product_id for it in items if it.product_id is not None})

        async with AsyncExitStack() as stack:
            for pid in product_ids:
                await stack.enter_async_context(_get_product_lock(pid))

            stmt = select(Product).where(Product.id.in_(product_ids)).order_by(Product.id)
            if session.bind and session.bind.dialect.name == "postgresql":
                stmt = stmt.with_for_update()
            prods = (await session.scalars(stmt)).all()
            prod_map = {p.id: p for p in prods}

            req_per_prod: dict[int, int] = defaultdict(int)
            for it in items:
                if it.product_id:
                    req_per_prod[it.product_id] += _item_grams(it)

            for pid, req in req_per_prod.items():
                p = prod_map.get(pid)
                if p is None or not p.active or p.available_grams < req:
                    raise InsufficientStockError(f"Insufficient stock to resubmit order {order_id}")

            total_reallocated = 0
            for it in items:
                if it.product_id and it.product_id in prod_map:
                    p = prod_map[it.product_id]
                    grams = _item_grams(it)
                    p.order_reserved_grams += grams
                    it.allocated_grams = grams
                    total_reallocated += grams

            order.allocated_grams = total_reallocated
            order.status = "new"
            session.add(
                OrderEvent(
                    order_id=order_id,
                    event="receipt_resubmit",
                    actor_type="customer",
                    actor_id=actor_id,
                    delta_grams=total_reallocated,
                    note=None,
                )
            )
            await session.commit()
            return order


async def change_status(
    session: AsyncSession,
    order_id: int,
    status: str,
    *,
    tracking_note: str | None = None,
    admin_id: int = 0,
) -> Order | None:
    """Move an order to a new status; optionally attach a delivery note."""
    if status not in ORDER_STATUSES:
        raise ValueError(f"invalid order status {status!r}")

    async with _get_order_lock(order_id):
        order_stmt = select(Order).where(Order.id == order_id)
        if session.bind and session.bind.dialect.name == "postgresql":
            order_stmt = order_stmt.with_for_update()
        order = (await session.scalars(order_stmt)).first()
        if order is None:
            return None

        if status == "cancelled":
            if order.status in ("shipped", "done"):
                raise BadTransition("cannot cancel shipped or delivered order")
            if order.status == "cancelled":
                raise BadTransition("order is already cancelled")
            if order.status not in ("new", STATUS_PAID, "confirmed"):
                raise BadTransition(f"cannot cancel order in status {order.status!r}")

            items = await get_order_items(session, order_id)
            product_ids = sorted({it.product_id for it in items if it.product_id is not None})

            async with AsyncExitStack() as stack:
                for pid in product_ids:
                    await stack.enter_async_context(_get_product_lock(pid))

                stmt = select(Product).where(Product.id.in_(product_ids)).order_by(Product.id)
                if session.bind and session.bind.dialect.name == "postgresql":
                    stmt = stmt.with_for_update()
                prods = (await session.scalars(stmt)).all()
                prod_map = {p.id: p for p in prods}

                released_grams = 0
                if order.allocated_grams > 0:
                    for it in items:
                        if it.product_id and it.product_id in prod_map:
                            p = prod_map[it.product_id]
                            grams = _item_grams(it)
                            if order.status == "new":
                                p.order_reserved_grams = max(0, p.order_reserved_grams - grams)
                            elif order.status in (STATUS_PAID, "confirmed"):
                                p.sold_grams = max(0, p.sold_grams - grams)
                    released_grams = order.allocated_grams
                    order.allocated_grams = 0

                order.status = "cancelled"
                if tracking_note is not None:
                    order.tracking_note = tracking_note
                session.add(
                    OrderEvent(
                        order_id=order_id,
                        event="status:cancelled",
                        actor_type="admin",
                        actor_id=admin_id,
                        delta_grams=-released_grams,
                        note=tracking_note,
                    )
                )
                await session.commit()
                return order

        order.status = status
        if tracking_note is not None:
            order.tracking_note = tracking_note
        session.add(
            OrderEvent(
                order_id=order_id,
                event=f"status:{status}",
                actor_type="admin",
                actor_id=admin_id,
                delta_grams=0,
                note=tracking_note,
            )
        )
        await session.commit()
        return order


async def set_tracking_note(
    session: AsyncSession,
    order_id: int,
    note: str | None,
    *,
    admin_id: int = 0,
) -> Order | None:
    """Attach/clear the customer-visible delivery note and log an audit event."""
    order = await session.get(Order, order_id)
    if order is None:
        return None
    order.tracking_note = note or None
    session.add(
        OrderEvent(
            order_id=order_id,
            event="tracking_note",
            actor_type="admin",
            actor_id=admin_id,
            delta_grams=0,
            note=note or None,
        )
    )
    await session.commit()
    return order


async def list_user_orders(session: AsyncSession, user_id: int, limit: int = 20) -> list[Order]:
    rows = await session.execute(
        select(Order).where(Order.user_id == user_id).order_by(Order.id.desc()).limit(limit)
    )
    return list(rows.scalars())


async def list_orders(session: AsyncSession, limit: int = 30) -> list[Order]:
    """All orders newest-first, optionally capped. Admin list is paginated via
    :func:`list_orders_paged` — keep this for tests and small call sites."""
    rows = (await session.execute(select(Order).order_by(Order.id.desc()).limit(limit))).scalars()
    return list(rows)


def _clamp_page(page: int, total_items: int, page_size: int) -> tuple[int, int]:
    total_pages = max(1, math.ceil(total_items / page_size)) if total_items else 1
    page = max(1, min(page, total_pages))
    return page, total_pages


async def list_orders_paged(
    session: AsyncSession,
    page: int,
    page_size: int = 8,
    status: str | None = None,
    user_id: int | None = None,
) -> tuple[list[Order], int, int]:
    """Admin order paging with an optional status and user_id filter.

    Returns (orders, page, total_pages) and queries ONLY one page
    (LIMIT/OFFSET) so a heavy orders table stays cheap.
    """
    base = select(Order)
    count_base = select(func.count(Order.id))
    if status:
        base = base.where(Order.status == status)
        count_base = count_base.where(Order.status == status)
    if user_id is not None:
        base = base.where(Order.user_id == user_id)
        count_base = count_base.where(Order.user_id == user_id)
    total = await session.scalar(count_base)
    total = int(total or 0)
    page, total_pages = _clamp_page(page, total, page_size)
    rows = await session.execute(
        base.order_by(Order.id.desc()).offset((page - 1) * page_size).limit(page_size)
    )
    return list(rows.scalars()), page, total_pages


async def get_order_items(session: AsyncSession, order_id: int) -> list[OrderItem]:
    rows = (
        await session.execute(select(OrderItem).where(OrderItem.order_id == order_id))
    ).scalars()
    return list(rows)


async def get_order_events(session: AsyncSession, order_id: int) -> list[OrderEvent]:
    rows = (
        await session.execute(
            select(OrderEvent).where(OrderEvent.order_id == order_id).order_by(OrderEvent.id)
        )
    ).scalars()
    return list(rows)


async def expire_stale_orders(
    session: AsyncSession, *, max_age: timedelta = timedelta(hours=2)
) -> list[int]:
    """Cancel orders stuck in 'new' beyond *max_age* and release their reserved stock.

    Returns list of expired order IDs.
    """
    cutoff = _utcnow() - max_age
    stale = (
        await session.scalars(
            select(Order).where(
                Order.status == "new", Order.created_at < cutoff
            )
        )
    ).all()

    expired_ids: list[int] = []
    for order in stale:
        async with _get_order_lock(order.id):
            order_stmt = select(Order).where(Order.id == order.id)
            if session.bind and session.bind.dialect.name == "postgresql":
                order_stmt = order_stmt.with_for_update()
            order = (await session.scalars(order_stmt)).first()
            if order is None or order.status != "new":
                continue

            items = await get_order_items(session, order.id)
            product_ids = sorted({it.product_id for it in items if it.product_id is not None})

            async with AsyncExitStack() as stack:
                for pid in product_ids:
                    await stack.enter_async_context(_get_product_lock(pid))

                stmt = select(Product).where(Product.id.in_(product_ids)).order_by(Product.id)
                if session.bind and session.bind.dialect.name == "postgresql":
                    stmt = stmt.with_for_update()
                prods = (await session.scalars(stmt)).all()
                prod_map = {p.id: p for p in prods}

                released_grams = 0
                if order.allocated_grams > 0:
                    for it in items:
                        if it.product_id and it.product_id in prod_map:
                            p = prod_map[it.product_id]
                            grams = _item_grams(it)
                            p.order_reserved_grams = max(0, p.order_reserved_grams - grams)
                    released_grams = order.allocated_grams
                    order.allocated_grams = 0

                order.status = "cancelled"
                session.add(
                    OrderEvent(
                        order_id=order.id,
                        event="expired",
                        actor_type="system",
                        actor_id=0,
                        delta_grams=-released_grams,
                        note=None,
                    )
                )
                await session.commit()
                expired_ids.append(order.id)

    return expired_ids


async def cleanup_old_orders(
    session: AsyncSession, *, max_age: timedelta = timedelta(days=7)
) -> list[int]:
    """Delete cancelled/rejected orders older than *max_age* and their child rows.

    Returns list of deleted order IDs.
    """
    cutoff = _utcnow() - max_age
    old_orders = (
        await session.scalars(
            select(Order).where(
                Order.status.in_(("cancelled", "payment_rejected")),
                Order.created_at < cutoff,
            )
        )
    ).all()
    deleted_ids: list[int] = []
    for order in old_orders:
        # Delete child rows explicitly before the order (CASCADE should handle
        # it, but we're explicit per the spec).
        for model in (
            AdminReceiptDelivery,
            PaymentReceipt,
            BalePaymentTransaction,
            OrderEvent,
            OrderItem,
        ):
            child_rows = await session.execute(
                select(model).where(model.order_id == order.id)  # type: ignore[attr-defined]
            )
            for row in child_rows.scalars():
                await session.delete(row)
        await session.delete(order)
        deleted_ids.append(order.id)
    if deleted_ids:
        await session.commit()
    return deleted_ids
