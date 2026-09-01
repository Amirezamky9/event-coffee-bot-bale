"""Payment receipt flow, admin two-stage approval, status transitions, audit."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.models import Order, OrderEvent, PaymentReceipt
from app.services import accounts, cart, catalog, checkout, purchase


async def _events(session, order_id):
    return (await session.scalars(select(OrderEvent).where(OrderEvent.order_id == order_id))).all()


async def _order(session, user_id=1):
    products, _, _ = await catalog.public_page(session, 1)
    product = products[0]
    await accounts.upsert_user(session, tg_id=user_id, username="tester", display_name="Test User")
    await cart.add_or_bump(
        session, user_id=user_id, product_id=product.id, weight="250", grind_key="w", qty=1
    )
    return await checkout.commit_order(
        session,
        user_id=user_id,
        first_name="علی",
        last_name="محمدی",
        phone="09123456789",
        postal_code="1234567890",
        address="خیابان آزادی، پلاک ۵",
    )


async def test_receipt_submission(seeded):
    async with seeded.session() as session:
        order = await _order(session)
        await purchase.save_receipt(
            session, order_id=order.id, file_id="AgAC_123", unique_id="u123"
        )
        receipt = await session.scalar(
            select(PaymentReceipt).where(PaymentReceipt.order_id == order.id)
        )
        assert receipt is not None
        assert receipt.file_id == "AgAC_123"
        events = await _events(session, order.id)
        assert [e.event for e in events] == ["created", "receipt_submitted"]


async def test_order_awaiting_payment_only_new(seeded):
    async with seeded.session() as session:
        order = await _order(session)
        assert await purchase.order_awaiting_payment(session, order.id) is not None
        await purchase.change_status(session, order.id, "confirmed")
        assert await purchase.order_awaiting_payment(session, order.id) is None
        assert await purchase.order_awaiting_payment(session, 999999) is None


async def test_approve_two_stage(seeded):
    """The service layer only mutates on the FINAL call (mark_paid). The
    intermediate "confirm?" step is handler-only and writes nothing."""
    async with seeded.session() as session:
        order = await _order(session)
        # "admin tapped approve, sees confirm prompt" — no DB change yet
        current = await session.get(Order, order.id)
        assert current.status == "new"

        # final confirmation
        paid = await purchase.mark_paid(session, order.id)
        assert paid.status == purchase.STATUS_PAID
        events = await _events(session, order.id)
        assert [e.event for e in events] == ["created", "paid"]


async def test_approve_twice_is_rejected(seeded):
    async with seeded.session() as session:
        order = await _order(session)
        await purchase.mark_paid(session, order.id)
        with pytest.raises(purchase.BadTransition):
            await purchase.mark_paid(session, order.id)


async def test_reject_with_reason(seeded):
    async with seeded.session() as session:
        order = await _order(session)
        rejected = await purchase.reject_payment(session, order.id, "فیش خوانا نیست")
        assert rejected.status == purchase.STATUS_REJECTED
        events = await _events(session, order.id)
        assert events[-1].event == "payment_rejected"
        assert events[-1].note == "فیش خوانا نیست"


async def test_resubmit_moves_back_to_new(seeded):
    async with seeded.session() as session:
        order = await _order(session)
        await purchase.reject_payment(session, order.id, "dummy")
        moved = await purchase.resubmit_receipt(session, order.id)
        assert moved is not None
        assert moved.status == "new"
        events = await _events(session, order.id)
        assert events[-1].event == "receipt_resubmit"


async def test_resubmit_only_from_rejected(seeded):
    async with seeded.session() as session:
        order = await _order(session)
        assert await purchase.resubmit_receipt(session, order.id) is None


async def test_change_status_transitions(seeded):
    async with seeded.session() as session:
        order = await _order(session)
        for status in ("confirmed", "shipped", "done"):
            result = await purchase.change_status(session, order.id, status)
            assert result.status == status
        events = await _events(session, order.id)
        assert [e.event for e in events] == [
            "created",
            "status:confirmed",
            "status:shipped",
            "status:done",
        ]


async def test_change_status_invalid(seeded):
    async with seeded.session() as session:
        order = await _order(session)
        with pytest.raises(ValueError):
            await purchase.change_status(session, order.id, "nonsense")
        # unchanged
        assert (await session.get(Order, order.id)).status == "new"


async def test_change_status_missing_order(seeded):
    async with seeded.session() as session:
        assert await purchase.change_status(session, 424242, "confirmed") is None


async def test_order_event_audit_trail(seeded):
    """Every irreversible mutation appends to order_events, in order."""
    async with seeded.session() as session:
        order = await _order(session)
        await purchase.save_receipt(session, order_id=order.id, file_id="f", unique_id="u")
        await purchase.mark_paid(session, order.id)
        await purchase.change_status(session, order.id, "shipped")
        events = await purchase.get_order_events(session, order.id)
    assert [e.event for e in events] == ["created", "receipt_submitted", "paid", "status:shipped"]


async def test_order_item_snapshot(seeded):
    async with seeded.session() as session:
        order = await _order(session)
        items = await purchase.get_order_items(session, order.id)
        assert len(items) == 1
        assert items[0].name == "Espresso"
        assert items[0].weight == "250"
        assert items[0].qty == 1


async def test_list_orders_newest_first(seeded):
    async with seeded.session() as session:
        await _order(session, user_id=1)
        await _order(session, user_id=2)
        orders = await purchase.list_orders(session)
        assert len(orders) == 2
        assert orders[0].id > orders[1].id


# --- C2: multi-row receipts + 2-attempt limit ---------------------------------


async def test_save_two_receipts_allowed(seeded):
    """Resubmitting a receipt after a rejection saves a SECOND row (multi-row,
    no unique constraint on order_id) and _last_receipt returns the newest."""
    async with seeded.session() as session:
        order = await _order(session)
        await purchase.save_receipt(
            session, order_id=order.id, file_id="AgAC_first", unique_id="u1"
        )
        await purchase.save_receipt(
            session, order_id=order.id, file_id="AgAC_second", unique_id="u2"
        )
        count = await purchase.receipt_count(session, order.id)
        assert count == 2
        # newest first by id desc
        rows = (
            (
                await session.execute(
                    select(PaymentReceipt)
                    .where(PaymentReceipt.order_id == order.id)
                    .order_by(PaymentReceipt.id.desc())
                )
            )
            .scalars()
            .all()
        )
        assert rows[0].file_id == "AgAC_second"
        assert [e.event for e in await _events(session, order.id)] == [
            "created",
            "receipt_submitted",
            "receipt_submitted",
        ]


async def test_receipt_limit_three_denied(seeded):
    """At MAX_RECEIPTS_PER_ORDER rows the next upload is refused by the
    attempts-remaining check (handler-level guard)."""
    async with seeded.session() as session:
        order = await _order(session)
        assert await purchase.receipt_attempts_remaining(session, order.id) == 2
        await purchase.save_receipt(session, order_id=order.id, file_id="f1", unique_id=None)
        assert await purchase.receipt_attempts_remaining(session, order.id) == 1
        await purchase.save_receipt(session, order_id=order.id, file_id="f2", unique_id=None)
        assert await purchase.receipt_attempts_remaining(session, order.id) == 0
        # a third upload is refused by the caller-side check (no save call here)
        assert await purchase.receipt_count(session, order.id) == 2


async def test_resubmit_then_new_receipt_is_last(seeded):
    """The full C2 loop: reject → resubmit → save a new receipt → _last_receipt
    (ordered id desc) returns the NEW photo, proving admins get the resubmit's
    fresh image."""
    async with seeded.session() as session:
        order = await _order(session)
        await purchase.save_receipt(
            session, order_id=order.id, file_id="AgAC_first", unique_id="u1"
        )
        await purchase.reject_payment(session, order.id, "فیش خوانا نیست")
        await purchase.resubmit_receipt(session, order.id)
        await purchase.save_receipt(
            session, order_id=order.id, file_id="AgAC_second", unique_id="u2"
        )
        # the newest receipt is the re-submitted photo
        row = await session.scalar(
            select(PaymentReceipt)
            .where(PaymentReceipt.order_id == order.id)
            .order_by(PaymentReceipt.id.desc())
            .limit(1)
        )
        assert row.file_id == "AgAC_second"
        assert (await session.get(Order, order.id)).status == "new"


# --- O2: tracking note --------------------------------------------------------


async def test_change_status_with_note(seeded):
    async with seeded.session() as session:
        order = await _order(session)
        await purchase.change_status(
            session,
            order.id,
            "shipped",
            tracking_note="تحویل اداره پست شد، کد رهگیری: 123456",
        )
        updated = await session.get(Order, order.id)
        assert updated.status == "shipped"
        assert updated.tracking_note == "تحویل اداره پست شد، کد رهگیری: 123456"
        events = await _events(session, order.id)
        assert events[-1].event == "status:shipped"
        assert events[-1].note == "تحویل اداره پست شد، کد رهگیری: 123456"


async def test_set_tracking_note_standalone(seeded):
    async with seeded.session() as session:
        order = await _order(session)
        result = await purchase.set_tracking_note(session, order.id, "بسته پست شد")
        assert result is not None
        assert (await session.get(Order, order.id)).tracking_note == "بسته پست شد"
        events = await _events(session, order.id)
        assert events[-1].event == "tracking_note"
        # clearing the note works too
        await purchase.set_tracking_note(session, order.id, None)
        assert (await session.get(Order, order.id)).tracking_note is None


# --- A1: admin order pagination -----------------------------------------------


async def test_list_orders_paged_limits_and_filters(seeded):
    async with seeded.session() as session:
        o1 = await _order(session, user_id=1)  # new
        await purchase.change_status(session, o1.id, "shipped")
        await _order(session, user_id=2)  # new

        # page 1 of 8 → both orders, 1 total page
        orders, page, total_pages = await purchase.list_orders_paged(session, 1)
        assert page == 1 and total_pages == 1 and len(orders) == 2

        # filter by shipped only returns the shipped one
        shipped, _, _ = await purchase.list_orders_paged(session, 1, status="shipped")
        assert len(shipped) == 1 and shipped[0].status == "shipped"

        # filter by new returns the remaining
        new_orders, _, _ = await purchase.list_orders_paged(session, 1, status="new")
        assert len(new_orders) == 1 and new_orders[0].status == "new"

        # many orders → multple pages; an out-of-range page clamps to the last
        for _ in range(10):
            await _order(session, user_id=3)
        _, page2, total_pages = await purchase.list_orders_paged(session, 99, page_size=8)
        assert page2 <= total_pages
        assert total_pages >= 2


async def test_cancel_pending_payment_only_cancels_new_order(seeded):
    async with seeded.session() as session:
        order = await _order(session)
        cancelled = await purchase.cancel_pending_payment(session, order.id)
        assert cancelled.status == "cancelled"
        with pytest.raises(purchase.BadTransition):
            await purchase.cancel_pending_payment(session, order.id)

        events = await _events(session, order.id)
        assert events[-1].event == "status:cancelled"


async def test_cancel_pending_payment_missing_order_is_safe(seeded):
    async with seeded.session() as session:
        with pytest.raises(purchase.BadTransition):
            await purchase.cancel_pending_payment(session, 424242)
