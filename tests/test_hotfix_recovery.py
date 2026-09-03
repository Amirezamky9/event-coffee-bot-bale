"""Recovery hotfix tests: expire stale orders, payment keyboard gate, +/- labels."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.db.models import Order, OrderEvent, OrderItem
from app.services import purchase

# ---------------------------------------------------------------------------
# Defect 1 — expire_stale_orders
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_expire_stale_orders_releases_reserved_grams(db):
    """Stale order (3h old) gets cancelled and stock released."""
    from app.services import products

    async with db.session() as session:
        prod = await products.create(
            session,
            name="Test",
            stock_grams=5000,
            weights=[250],
        )
        # Simulate reserved stock
        prod.order_reserved_grams = 1000
        await session.commit()

        # Create stale order (3 hours old)
        order = Order(
            user_id=1,
            status="new",
            total=150_000,
            allocated_grams=1000,
            shipping={},
            created_at=datetime.now(UTC) - timedelta(hours=3),
        )
        session.add(order)
        await session.flush()

        item = OrderItem(
            order_id=order.id,
            product_id=prod.id,
            name="Test",
            price=150_000,
            weight="250",
            weight_grams=250,
            allocated_grams=1000,
            qty=4,
        )
        session.add(item)
        await session.commit()

    async with db.session() as session:
        expired = await purchase.expire_stale_orders(session)
        assert expired == [order.id]

    # Verify state
    async with db.session() as session:
        o = await session.get(Order, order.id)
        assert o.status == "cancelled"
        assert o.allocated_grams == 0

        p = await session.get(type(prod), prod.id)
        assert p.order_reserved_grams == 0

        # Audit event logged
        events = (
            await session.scalars(
                select(OrderEvent).where(
                    OrderEvent.order_id == order.id,
                    OrderEvent.event == "expired",
                )
            )
        ).all()
        assert len(events) == 1
        assert events[0].actor_type == "system"
        assert events[0].actor_id == 0
        assert events[0].delta_grams == -1000


@pytest.mark.asyncio
async def test_expire_stale_orders_skips_recent_orders(db):
    """Order created 30 min ago is NOT expired."""
    from app.services import products

    async with db.session() as session:
        prod = await products.create(
            session,
            name="Test",
            stock_grams=5000,
            weights=[250],
        )
        prod.order_reserved_grams = 500
        await session.commit()

        order = Order(
            user_id=1,
            status="new",
            total=75_000,
            allocated_grams=500,
            shipping={},
            created_at=datetime.now(UTC) - timedelta(minutes=30),
        )
        session.add(order)
        await session.flush()

        item = OrderItem(
            order_id=order.id,
            product_id=prod.id,
            name="Test",
            price=150_000,
            weight="250",
            weight_grams=250,
            allocated_grams=500,
            qty=2,
        )
        session.add(item)
        await session.commit()

    async with db.session() as session:
        expired = await purchase.expire_stale_orders(session)
        assert expired == []

    async with db.session() as session:
        o = await session.get(Order, order.id)
        assert o.status == "new"
        assert o.allocated_grams == 500


@pytest.mark.asyncio
async def test_expire_stale_orders_skips_non_new_status(db):
    """Order with status='confirmed' is NOT expired even if old."""
    from app.services import products

    async with db.session() as session:
        prod = await products.create(
            session,
            name="Test",
            stock_grams=5000,
            weights=[250],
        )
        prod.order_reserved_grams = 500
        await session.commit()

        order = Order(
            user_id=1,
            status="confirmed",
            total=75_000,
            allocated_grams=500,
            shipping={},
            created_at=datetime.now(UTC) - timedelta(hours=5),
        )
        session.add(order)
        await session.flush()

        item = OrderItem(
            order_id=order.id,
            product_id=prod.id,
            name="Test",
            price=150_000,
            weight="250",
            weight_grams=250,
            allocated_grams=500,
            qty=2,
        )
        session.add(item)
        await session.commit()

    async with db.session() as session:
        expired = await purchase.expire_stale_orders(session)
        assert expired == []

    async with db.session() as session:
        o = await session.get(Order, order.id)
        assert o.status == "confirmed"


# ---------------------------------------------------------------------------
# Defect 2 — payment_choice_keyboard native button gate
# ---------------------------------------------------------------------------


def _mock_settings(**overrides):
    defaults = {"bale_payment_sandbox": False, "bale_provider_token": ""}
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_payment_choice_keyboard_with_sandbox_on():
    from app import keyboards

    with patch.object(
        keyboards,
        "get_settings",
        return_value=_mock_settings(
            bale_payment_sandbox=True,
            bale_provider_token="TEST:abc",
        ),
    ):
        mark = keyboards.payment_choice_keyboard(order_id=42)

    cb_data = [
        btn.callback_data
        for row in mark.inline_keyboard
        for btn in row
        if btn.callback_data is not None
    ]
    assert "payment:native:42" in cb_data
    assert "payment:c2c:42" in cb_data


def test_payment_choice_keyboard_with_sandbox_off():
    from app import keyboards

    with patch.object(
        keyboards,
        "get_settings",
        return_value=_mock_settings(
            bale_payment_sandbox=False,
            bale_provider_token="real_token",
        ),
    ):
        mark = keyboards.payment_choice_keyboard(order_id=42)

    cb_data = [
        btn.callback_data
        for row in mark.inline_keyboard
        for btn in row
        if btn.callback_data is not None
    ]
    assert "payment:native:42" not in cb_data
    assert "payment:c2c:42" in cb_data


def test_payment_choice_keyboard_always_has_c2c():
    from app import keyboards

    with patch.object(
        keyboards,
        "get_settings",
        return_value=_mock_settings(
            bale_payment_sandbox=True,
            bale_provider_token="TEST:abc",
        ),
    ):
        mark = keyboards.payment_choice_keyboard(order_id=99)

    cb_data = [
        btn.callback_data
        for row in mark.inline_keyboard
        for btn in row
        if btn.callback_data is not None
    ]
    assert "payment:c2c:99" in cb_data


# ---------------------------------------------------------------------------
# Defect 3 — simple +/- labels on product card
# ---------------------------------------------------------------------------


def test_product_detail_uses_simple_plus_minus():
    from app import keyboards

    mark = keyboards.product_detail(pid=1, weights=["250"], weight="250", qty=3)
    # Find the qty row (contains the noop in the middle)
    for row in mark.inline_keyboard:
        texts = [btn.text for btn in row]
        if "3" in texts and "pd:noop" in [btn.callback_data for btn in row if btn.callback_data]:
            assert texts[0] == "−"
            assert texts[2] == "+"
            return
    pytest.fail("qty row not found")


def test_cart_view_labels_match_product_detail():
    """Cart keyboard also uses '−' and '+' (regression guard)."""
    from app import keyboards

    items = [{"id": 1, "name": "X", "weight": "250", "grind_key": "w", "qty": 2}]
    mark = keyboards.cart_view(items, total=100_000, empty=False)
    for row in mark.inline_keyboard:
        texts = [btn.text for btn in row]
        if (
            "2" in texts
            and any(cb and cb.startswith("cart:") for btn in row if (cb := btn.callback_data))
            and "−" in texts
            and "+" in texts
        ):
            return
    pytest.fail("cart qty row with −/+ not found")


# --- Defect A fix: OR gate for native payment button ---


def test_payment_choice_keyboard_shows_native_with_sandbox_only():
    """Native button shows when sandbox=True even without TEST: token."""
    from app import keyboards

    with patch.object(
        keyboards,
        "get_settings",
        return_value=_mock_settings(
            bale_payment_sandbox=True,
            bale_provider_token="real_token_here",
        ),
    ):
        mark = keyboards.payment_choice_keyboard(order_id=42)
    cb_data = [
        btn.callback_data
        for row in mark.inline_keyboard
        for btn in row
        if btn.callback_data is not None
    ]
    assert "payment:native:42" in cb_data


def test_payment_choice_keyboard_shows_native_with_test_token_only():
    """Native button shows when token starts with TEST: even with sandbox=False."""
    from app import keyboards

    with patch.object(
        keyboards,
        "get_settings",
        return_value=_mock_settings(
            bale_payment_sandbox=False,
            bale_provider_token="TEST:abc123",
        ),
    ):
        mark = keyboards.payment_choice_keyboard(order_id=42)
    cb_data = [
        btn.callback_data
        for row in mark.inline_keyboard
        for btn in row
        if btn.callback_data is not None
    ]
    assert "payment:native:42" in cb_data


def test_payment_choice_keyboard_hides_native_with_no_sandbox_and_real_token():
    """Native button hidden when sandbox=False and token is not TEST: prefixed."""
    from app import keyboards

    with patch.object(
        keyboards,
        "get_settings",
        return_value=_mock_settings(
            bale_payment_sandbox=False,
            bale_provider_token="real_production_token",
        ),
    ):
        mark = keyboards.payment_choice_keyboard(order_id=42)
    cb_data = [
        btn.callback_data
        for row in mark.inline_keyboard
        for btn in row
        if btn.callback_data is not None
    ]
    assert "payment:native:42" not in cb_data


def test_payment_choice_keyboard_hides_native_with_empty_token():
    """Native button hidden when token is empty string (no crash on startswith)."""
    from app import keyboards

    with patch.object(
        keyboards,
        "get_settings",
        return_value=_mock_settings(
            bale_payment_sandbox=False,
            bale_provider_token="",
        ),
    ):
        mark = keyboards.payment_choice_keyboard(order_id=42)
    cb_data = [
        btn.callback_data
        for row in mark.inline_keyboard
        for btn in row
        if btn.callback_data is not None
    ]
    assert "payment:native:42" not in cb_data
