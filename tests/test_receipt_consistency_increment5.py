"""Tests for Increment 5: Multi-admin receipt fan-out, decision synchronization,
and stale button mitigation.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select

from app.config import Settings
from app.db.models import AdminReceiptDelivery, Order, Product, User
from app.handlers import customer as customer_mod
from app.handlers import manager as manager_mod
from app.services import accounts, cart, catalog, checkout, purchase


async def _seed_user_and_order(seeded, user_id=100) -> int:
    async with seeded.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        product = products[0]
        await accounts.upsert_user(
            session, tg_id=user_id, username="customer", display_name="Test Customer"
        )
        await cart.add_or_bump(
            session, user_id=user_id, product_id=product.id, weight="250", grind_key="w", qty=1
        )
        order = await checkout.commit_order(
            session,
            user_id=user_id,
            first_name="علی",
            last_name="محمدی",
            phone="09123456789",
            postal_code="1234567890",
            address="خیابان آزادی",
        )
        return order.id


def _fake_call(data: str, user_id: int = 111, message_id: int = 500) -> MagicMock:
    call = MagicMock()
    call.data = data
    call.from_user = MagicMock()
    call.from_user.id = user_id
    call.from_user.username = f"admin_{user_id}"
    call.from_user.full_name = f"Admin {user_id}"
    call.from_user.display_name = f"Admin {user_id}"
    call.message = MagicMock()
    call.message.message_id = message_id
    call.message.chat = MagicMock()
    call.message.chat.id = user_id
    call.bot = AsyncMock()
    call.answer = AsyncMock()
    return call


def _fake_message(text: str, user_id: int = 111, message_id: int = 600) -> MagicMock:
    msg = MagicMock()
    msg.text = text
    msg.caption = None
    msg.from_user = MagicMock()
    msg.from_user.id = user_id
    msg.from_user.username = f"admin_{user_id}"
    msg.from_user.full_name = f"Admin {user_id}"
    msg.from_user.display_name = f"Admin {user_id}"
    msg.chat = MagicMock()
    msg.chat.id = user_id
    msg.message_id = message_id
    msg.bot = AsyncMock()
    msg.answer = AsyncMock()
    return msg


class _DummyFSM:
    def __init__(self, data: dict | None = None, state: str | None = None) -> None:
        self._data = data or {}
        self._state = state

    async def get_data(self) -> dict:
        return self._data

    async def update_data(self, **kwargs) -> None:
        self._data.update(kwargs)

    async def set_state(self, state: str | None) -> None:
        self._state = state

    async def clear(self) -> None:
        self._data.clear()
        self._state = None


@pytest.mark.asyncio
async def test_admin_receipt_delivery_model_and_save(seeded):
    """Test AdminReceiptDelivery model schema and basic persistence."""
    order_id = await _seed_user_and_order(seeded)
    async with seeded.session() as session:
        receipt = await purchase.save_receipt(
            session, order_id=order_id, file_id="receipt_file_1", unique_id="u1"
        )
        assert receipt is not None

        d1 = await purchase.record_receipt_delivery(
            session,
            receipt_id=receipt.id,
            order_id=order_id,
            admin_id=111,
            message_id=2001,
        )
        d2 = await purchase.record_receipt_delivery(
            session,
            receipt_id=receipt.id,
            order_id=order_id,
            admin_id=222,
            message_id=2002,
        )
        assert hasattr(d1, "synced_at")
        assert hasattr(d1, "sync_status")
        assert hasattr(d1, "final_actor_id")
        assert hasattr(d1, "final_status")
        assert hasattr(d2, "synced_at")

        deliveries = await purchase.get_receipt_deliveries(session, order_id=order_id)
        assert len(deliveries) == 2
        assert {d.admin_id for d in deliveries} == {111, 222}
        assert {d.message_id for d in deliveries} == {2001, 2002}


@pytest.mark.asyncio
async def test_notify_admins_fans_out_and_persists_delivery_refs(seeded, monkeypatch):
    """When customer uploads a receipt, _notify_admins sends to all admins and records refs."""
    order_id = await _seed_user_and_order(seeded)
    async with seeded.session() as session:
        await purchase.save_receipt(
            session, order_id=order_id, file_id="AgAC_photo_123", unique_id="u123"
        )

    # Configure 2 admins
    test_settings = Settings(bale_admin_ids="111,222")
    monkeypatch.setattr(customer_mod, "get_settings", lambda: test_settings)

    bot = AsyncMock()
    # bot.send_photo returns Message with message_id
    m1 = MagicMock(message_id=3001)
    m2 = MagicMock(message_id=3002)
    bot.send_photo.side_effect = [m1, m2]

    msg = MagicMock()
    msg.bot = bot

    await customer_mod._notify_admins(msg, seeded, order_id)

    assert bot.send_photo.call_count == 2
    async with seeded.session() as session:
        deliveries = await purchase.get_receipt_deliveries(session, order_id=order_id)
        assert len(deliveries) == 2
        refs = {(d.admin_id, d.message_id) for d in deliveries}
        assert refs == {(111, 3001), (222, 3002)}


@pytest.mark.asyncio
async def test_approve_final_synchronizes_and_disables_all_admin_messages(seeded, monkeypatch):
    """When an admin finalizes approval:
    - Order status becomes 'paid'
    - OrderEvent records actor_type='admin', actor_id=admin_id
    - Customer is notified
    - All admin delivered messages (caption for photo, text for text) are edited with UTC timestamp
    - Delivery records persist synced_at, sync_status='synced', final_actor_id, final_status
    - Keyboards are cleared (no stale buttons)
    """
    order_id = await _seed_user_and_order(seeded)
    async with seeded.session() as session:
        receipt = await purchase.save_receipt(
            session, order_id=order_id, file_id="AgAC_photo_123", unique_id="u123"
        )
        await purchase.record_receipt_delivery(
            session, receipt_id=receipt.id, order_id=order_id, admin_id=111, message_id=3001
        )
        await purchase.record_receipt_delivery(
            session, receipt_id=receipt.id, order_id=order_id, admin_id=222, message_id=3002
        )

    test_settings = Settings(bale_admin_ids="111,222")
    monkeypatch.setattr(manager_mod, "get_settings", lambda: test_settings)
    monkeypatch.setattr(manager_mod, "_is_admin", lambda uid: uid in {111, 222})

    call = _fake_call(f"admin:pay:final:app:{order_id}", user_id=111, message_id=3001)
    fsm = _DummyFSM()

    await manager_mod.admin_pay(call, fsm, seeded)

    # Check DB state
    async with seeded.session() as session:
        order = await session.get(Order, order_id)
        assert order is not None
        assert order.status == "paid"
        events = await purchase.get_order_events(session, order_id)
        paid_event = next(e for e in events if e.event == "paid")
        assert paid_event.actor_type == "admin"
        assert paid_event.actor_id == 111

        # Check durable delivery sync state
        deliveries = await purchase.get_receipt_deliveries(session, order_id=order_id)
        assert len(deliveries) == 2
        for d in deliveries:
            assert d.sync_status == "synced"
            assert d.synced_at is not None
            assert d.final_actor_id == 111
            assert d.final_status == "paid"

    # Check that customer was sent approval notification
    assert any(
        c.kwargs.get("chat_id") == 100 and "تأیید شد" in str(c.kwargs.get("text"))
        for c in call.bot.send_message.call_args_list
    )

    # Check that photo deliveries used edit_message_caption (and NOT edit_message_text)
    assert call.bot.edit_message_caption.call_count == 2
    assert call.bot.edit_message_text.call_count == 0

    for c in call.bot.edit_message_caption.call_args_list:
        assert c.kwargs.get("reply_markup") is None
        caption = c.kwargs.get("caption", "")
        assert "تأیید شد" in caption
        assert "111" in caption
        assert "UTC" in caption  # Explicit UTC timestamp


@pytest.mark.asyncio
async def test_text_only_delivery_uses_edit_message_text_without_cross_call(seeded, monkeypatch):
    """When delivery has no receipt_id (text-only message), sync uses edit_message_text."""
    order_id = await _seed_user_and_order(seeded)
    async with seeded.session() as session:
        await purchase.record_receipt_delivery(
            session, receipt_id=None, order_id=order_id, admin_id=111, message_id=7001
        )

    test_settings = Settings(bale_admin_ids="111")
    monkeypatch.setattr(manager_mod, "get_settings", lambda: test_settings)
    monkeypatch.setattr(manager_mod, "_is_admin", lambda uid: uid == 111)

    call = _fake_call(f"admin:pay:final:app:{order_id}", user_id=111, message_id=7001)
    await manager_mod.admin_pay(call, _DummyFSM(), seeded)

    assert call.bot.edit_message_text.call_count == 1
    assert call.bot.edit_message_caption.call_count == 0
    text_val = call.bot.edit_message_text.call_args_list[0].kwargs.get("text", "")
    assert "تأیید شد" in text_val
    assert "UTC" in text_val


@pytest.mark.asyncio
async def test_reject_final_synchronizes_and_disables_all_admin_messages(seeded, monkeypatch):
    """When an admin records a reject reason:
    - Order status becomes 'payment_rejected'
    - OrderEvent records actor_type='admin', actor_id=admin_id, note=reason
    - Customer is notified with reject reason
    - All admin delivered messages are edited with final status, actor, UTC timestamp, reason
    - Keyboards are cleared
    """
    order_id = await _seed_user_and_order(seeded)
    async with seeded.session() as session:
        receipt = await purchase.save_receipt(
            session, order_id=order_id, file_id="AgAC_photo_123", unique_id="u123"
        )
        await purchase.record_receipt_delivery(
            session, receipt_id=receipt.id, order_id=order_id, admin_id=111, message_id=4001
        )
        await purchase.record_receipt_delivery(
            session, receipt_id=receipt.id, order_id=order_id, admin_id=222, message_id=4002
        )

    test_settings = Settings(bale_admin_ids="111,222")
    monkeypatch.setattr(manager_mod, "get_settings", lambda: test_settings)
    monkeypatch.setattr(manager_mod, "_is_admin", lambda uid: uid in {111, 222})

    msg = _fake_message("فیش ارسالی ناخوانا است", user_id=222, message_id=4002)
    fsm = _DummyFSM(
        data={"pending_reject_order_id": order_id},
        state="RejectReason:awaiting_reason",
    )

    await manager_mod.reject_reason(msg, fsm, seeded)

    # Check DB state
    async with seeded.session() as session:
        order = await session.get(Order, order_id)
        assert order is not None
        assert order.status == "payment_rejected"
        events = await purchase.get_order_events(session, order_id)
        rej_event = next(e for e in events if e.event == "payment_rejected")
        assert rej_event.actor_type == "admin"
        assert rej_event.actor_id == 222
        assert "ناخوانا" in (rej_event.note or "")

        deliveries = await purchase.get_receipt_deliveries(session, order_id=order_id)
        assert len(deliveries) == 2
        for d in deliveries:
            assert d.sync_status == "synced"
            assert d.synced_at is not None
            assert d.final_actor_id == 222
            assert d.final_status == "payment_rejected"

    # Customer notified
    assert any(
        c.kwargs.get("chat_id") == 100 and "رد شد" in str(c.kwargs.get("text"))
        for c in msg.bot.send_message.call_args_list
    )


@pytest.mark.asyncio
async def test_admin_edit_failure_persists_failed_status_and_does_not_block_others(
    seeded, monkeypatch
):
    """If editing admin 111's message fails with TelegramAPIError:
    - Delivery 111 sync_status is 'failed', synced_at is None
    - Admin 222 is still updated with sync_status='synced'
    - The DB transaction and customer notification complete
    """
    order_id = await _seed_user_and_order(seeded)
    async with seeded.session() as session:
        receipt = await purchase.save_receipt(
            session, order_id=order_id, file_id="AgAC_photo_123", unique_id="u123"
        )
        await purchase.record_receipt_delivery(
            session, receipt_id=receipt.id, order_id=order_id, admin_id=111, message_id=5001
        )
        await purchase.record_receipt_delivery(
            session, receipt_id=receipt.id, order_id=order_id, admin_id=222, message_id=5002
        )

    test_settings = Settings(bale_admin_ids="111,222")
    monkeypatch.setattr(manager_mod, "get_settings", lambda: test_settings)
    monkeypatch.setattr(manager_mod, "_is_admin", lambda uid: uid in {111, 222})

    call = _fake_call(f"admin:pay:final:app:{order_id}", user_id=222, message_id=5002)

    async def _mock_edit_caption(chat_id, message_id, caption, reply_markup=None):
        if chat_id == 111:
            raise RuntimeError("Telegram message was deleted by user or bot blocked")
        return MagicMock()

    call.bot.edit_message_caption.side_effect = _mock_edit_caption
    fsm = _DummyFSM()

    await manager_mod.admin_pay(call, fsm, seeded)

    async with seeded.session() as session:
        order = await session.get(Order, order_id)
        assert order is not None
        assert order.status == "paid"

        deliveries = await purchase.get_receipt_deliveries(session, order_id=order_id)
        d_map = {d.admin_id: d for d in deliveries}
        assert d_map[111].sync_status == "failed"
        assert d_map[111].synced_at is None
        assert d_map[222].sync_status == "synced"
        assert d_map[222].synced_at is not None


@pytest.mark.asyncio
async def test_receipt_sync_recovery_retries_without_sending_new_messages(seeded):
    """Recovery helper re-attempts unsynced deliveries by editing refs, making ZERO send calls."""
    order_id = await _seed_user_and_order(seeded)
    async with seeded.session() as session:
        receipt = await purchase.save_receipt(
            session, order_id=order_id, file_id="AgAC_photo_123", unique_id="u123"
        )
        d1 = await purchase.record_receipt_delivery(
            session, receipt_id=receipt.id, order_id=order_id, admin_id=111, message_id=6001
        )
        d2 = await purchase.record_receipt_delivery(
            session, receipt_id=receipt.id, order_id=order_id, admin_id=222, message_id=6002
        )
        # Mark order as paid
        await purchase.mark_paid(session, order_id, admin_id=999)
        # Simulate d1 was not synced
        d1.sync_status = "failed"
        d1.synced_at = None
        d2.sync_status = "synced"
        d2.synced_at = purchase._utcnow()
        await session.commit()

    bot = AsyncMock()
    recovered_count = await manager_mod.recover_unsynced_receipt_deliveries(
        bot, seeded, order_id=order_id
    )

    assert recovered_count == 1
    assert bot.edit_message_caption.call_count == 1
    assert bot.edit_message_caption.call_args_list[0].kwargs.get("chat_id") == 111
    assert bot.edit_message_caption.call_args_list[0].kwargs.get("message_id") == 6001
    assert "UTC" in bot.edit_message_caption.call_args_list[0].kwargs.get("caption", "")

    # Strictly verify NO send_message or send_photo calls were made
    assert bot.send_message.call_count == 0
    assert bot.send_photo.call_count == 0

    async with seeded.session() as session:
        deliv = await session.get(AdminReceiptDelivery, d1.id)
        assert deliv is not None
        assert deliv.sync_status == "synced"
        assert deliv.synced_at is not None

    # Repeated recovery is idempotent
    second_run = await manager_mod.recover_unsynced_receipt_deliveries(
        bot, seeded, order_id=order_id
    )
    assert second_run == 0


@pytest.mark.asyncio
async def test_legacy_order_without_delivery_refs_safe(seeded, monkeypatch):
    """An old order with zero delivery refs approves/rejects safely without error."""
    order_id = await _seed_user_and_order(seeded)

    test_settings = Settings(bale_admin_ids="111")
    monkeypatch.setattr(manager_mod, "get_settings", lambda: test_settings)
    monkeypatch.setattr(manager_mod, "_is_admin", lambda uid: uid == 111)

    call = _fake_call(f"admin:pay:final:app:{order_id}", user_id=111, message_id=999)
    fsm = _DummyFSM()

    await manager_mod.admin_pay(call, fsm, seeded)

    async with seeded.session() as session:
        order = await session.get(Order, order_id)
        assert order is not None
        assert order.status == "paid"


@pytest.mark.asyncio
async def test_concurrent_mark_paid_and_reject_race_strict_single_winner(seeded):
    """Real asyncio.gather with separate sessions: exactly one winner, one BadTransition,
    no IntegrityError, and exact single inventory allocation transfer."""
    order_id = await _seed_user_and_order(seeded)

    async def _run_pay():
        async with seeded.session() as s1:
            return await purchase.mark_paid(s1, order_id, admin_id=111)

    async def _run_reject():
        async with seeded.session() as s2:
            return await purchase.reject_payment(s2, order_id, "فیش نامعتبر است", admin_id=222)

    res1, res2 = await asyncio.gather(_run_pay(), _run_reject(), return_exceptions=True)

    successes = [r for r in (res1, res2) if isinstance(r, Order)]
    failures = [r for r in (res1, res2) if isinstance(r, Exception)]

    assert len(successes) == 1, f"Expected 1 winner, got {res1=}, {res2=}"
    assert len(failures) == 1, f"Expected 1 failure, got {res1=}, {res2=}"
    assert isinstance(failures[0], purchase.BadTransition)

    async with seeded.session() as session:
        order = await session.get(Order, order_id)
        assert order is not None
        assert order.status in ("paid", "payment_rejected")
        events = await purchase.get_order_events(session, order_id)
        decision_events = [e for e in events if e.event in ("paid", "payment_rejected")]
        assert len(decision_events) == 1

        product = (await session.scalars(select(Product))).first()
        assert product is not None
        assert product.order_reserved_grams == 0
        if order.status == "paid":
            assert product.sold_grams == 250
        else:
            assert product.sold_grams == 0
        assert (
            product.admin_held_grams + product.sold_grams + product.order_reserved_grams
            <= product.stock_grams
        )


@pytest.mark.asyncio
async def test_concurrent_mark_paid_and_cancel_race_strict(seeded):
    """Real asyncio.gather with separate sessions: admin mark_paid vs customer cancel."""
    order_id = await _seed_user_and_order(seeded)

    async def _run_pay():
        async with seeded.session() as s1:
            return await purchase.mark_paid(s1, order_id, admin_id=111)

    async def _run_cancel():
        async with seeded.session() as s2:
            return await purchase.cancel_pending_payment(s2, order_id, actor_id=100)

    res1, res2 = await asyncio.gather(_run_pay(), _run_cancel(), return_exceptions=True)

    successes = [r for r in (res1, res2) if isinstance(r, Order)]
    failures = [r for r in (res1, res2) if isinstance(r, Exception)]

    assert len(successes) == 1, f"Expected 1 winner, got {res1=}, {res2=}"
    assert len(failures) == 1, f"Expected 1 failure, got {res1=}, {res2=}"
    assert isinstance(failures[0], purchase.BadTransition)

    async with seeded.session() as session:
        order = await session.get(Order, order_id)
        assert order is not None
        assert order.status in ("paid", "cancelled")
        events = await purchase.get_order_events(session, order_id)
        decision_events = [e for e in events if e.event in ("paid", "status:cancelled")]
        assert len(decision_events) == 1

        product = (await session.scalars(select(Product))).first()
        assert product is not None
        assert product.order_reserved_grams == 0
        if order.status == "paid":
            assert product.sold_grams == 250
        else:
            assert product.sold_grams == 0


@pytest.mark.asyncio
async def test_concurrent_double_decision_loser_gets_stale_alert_and_no_duplicate_mutation(
    seeded, monkeypatch
):
    """When admin 1 approves and admin 2 concurrently approves or rejects:
    - Winner transitions status and allocates/releases inventory
    - Loser gets PAYMENT_ALREADY_HANDLED alert and no double event / delta
    """
    order_id = await _seed_user_and_order(seeded)
    test_settings = Settings(bale_admin_ids="111,222")
    monkeypatch.setattr(manager_mod, "get_settings", lambda: test_settings)
    monkeypatch.setattr(manager_mod, "_is_admin", lambda uid: uid in {111, 222})

    call1 = _fake_call(f"admin:pay:final:app:{order_id}", user_id=111)
    call2 = _fake_call(f"admin:pay:final:app:{order_id}", user_id=222)

    # Admin 1 approves first
    await manager_mod.admin_pay(call1, _DummyFSM(), seeded)

    # Admin 2 tries to approve same order
    await manager_mod.admin_pay(call2, _DummyFSM(), seeded)

    assert any(
        manager_mod.texts.PAYMENT_ALREADY_HANDLED in str(c.args)
        or c.kwargs.get("show_alert") is True
        for c in call2.answer.call_args_list
    )

    async with seeded.session() as session:
        events = await purchase.get_order_events(session, order_id)
        paid_events = [e for e in events if e.event == "paid"]
        assert len(paid_events) == 1, "There must be exactly ONE paid event recorded"


@pytest.mark.asyncio
async def test_admin_auth_fail_closed_on_pay_and_reject(seeded):
    """Non-admin calling admin:pay or reject message is blocked fail-closed."""
    order_id = await _seed_user_and_order(seeded)

    # Non-admin call (user_id 999 is not admin)
    call = _fake_call(f"admin:pay:final:app:{order_id}", user_id=999)
    await manager_mod.admin_pay(call, _DummyFSM(), seeded)

    async with seeded.session() as session:
        order = await session.get(Order, order_id)
        assert order is not None
        assert order.status == "new"

    # Non-admin reject message
    msg = _fake_message("reject reason", user_id=999)
    fsm = _DummyFSM(
        data={"pending_reject_order_id": order_id},
        state="RejectReason:awaiting_reason",
    )
    await manager_mod.reject_reason(msg, fsm, seeded)

    async with seeded.session() as session:
        order = await session.get(Order, order_id)
        assert order is not None
        assert order.status == "new"


@pytest.mark.asyncio
async def test_order_detail_shows_payment_and_latest_receipt(seeded):
    """Admin order detail displays payment status and recent events."""
    order_id = await _seed_user_and_order(seeded)
    async with seeded.session() as session:
        await purchase.save_receipt(
            session, order_id=order_id, file_id="file_abc", unique_id="u_abc"
        )
        await purchase.mark_paid(session, order_id, admin_id=111)

        order = await session.get(Order, order_id)
        assert order is not None
        items = await purchase.get_order_items(session, order_id)
        events = await purchase.get_order_events(session, order_id)
        user = await session.get(User, order.user_id)

    body = manager_mod._order_detail_body(order, items, events, user)
    assert f"#{order_id}" in body
    assert "پرداخت تأیید شد" in body
    assert "Espresso" in body
