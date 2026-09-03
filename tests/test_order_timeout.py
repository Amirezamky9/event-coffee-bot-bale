"""Tests for expire_stale_orders (Feature 2) and cleanup_old_orders (Feature 3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.db.models import Order, Product
from app.services import accounts, cart, catalog, checkout
from app.services.purchase import cleanup_old_orders, expire_stale_orders


async def _create_order(seeded, session, tg_id: int) -> Order:
    """Create a user with a cart item and commit an order."""
    products, _, _ = await catalog.public_page(session, 1)
    product = products[0]
    await accounts.upsert_user(
        session, tg_id=tg_id, username=f"user{tg_id}", display_name=f"User {tg_id}"
    )
    await cart.add_or_bump(
        session, user_id=tg_id, product_id=product.id, weight="250", grind_key="w", qty=1
    )
    return await checkout.commit_order(
        session,
        user_id=tg_id,
        first_name="Test",
        last_name="User",
        phone="09120000000",
        postal_code="1234567890",
        address="Tehran",
    )


async def test_expire_stale_orders_releases_stock(seeded):
    """expire_stale_orders with max_age=0 cancels all 'new' orders and releases stock."""
    async with seeded.session() as session:
        order = await _create_order(seeded, session, 200)
        assert order.status == "new"

        stmt = select(Product).where(Product.name == "Espresso")
        prod = (await session.execute(stmt)).scalar_one()
        assert prod.order_reserved_grams > 0

    # Expire with max_age=0 → should cancel all "new" orders
    async with seeded.session() as session:
        expired = await expire_stale_orders(session, max_age=timedelta(minutes=0))
        assert order.id in expired

    # Verify stock released
    async with seeded.session() as session:
        stmt = select(Product).where(Product.name == "Espresso")
        prod = (await session.execute(stmt)).scalar_one()
        assert prod.order_reserved_grams == 0

        updated = await session.get(Order, order.id)
        assert updated.status == "cancelled"


async def test_cleanup_old_orders_deletes_old_orders(seeded):
    """cleanup_old_orders deletes old cancelled/rejected orders."""
    async with seeded.session() as session:
        order = await _create_order(seeded, session, 300)
        oid = order.id

        # Cancel the order
        from app.services.purchase import change_status

        await change_status(session, oid, "cancelled")

        # Backdate the created_at to simulate old order
        order = await session.get(Order, oid)
        order.created_at = datetime.now(UTC) - timedelta(days=8)
        await session.commit()

    # Cleanup with default 7 days
    async with seeded.session() as session:
        deleted = await cleanup_old_orders(session)
        assert oid in deleted

    # Verify order is gone
    async with seeded.session() as session:
        order = await session.get(Order, oid)
        assert order is None
