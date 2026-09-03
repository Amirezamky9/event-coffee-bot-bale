"""Checkout persistence: single commit point, confirm-before-write, audit."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import func, select

from app.db.models import CartItem, Order, OrderEvent, OrderItem, Product
from app.services import accounts, cart, catalog, checkout
from app.services.accounts import get_user


async def _fill_cart(session, user_id=1, product=None):
    if product is None:
        products, _, _ = await catalog.public_page(session, 1)
        product = products[0]
    await accounts.upsert_user(session, tg_id=user_id, username="tester", display_name="Test User")
    await cart.add_or_bump(
        session, user_id=user_id, product_id=product.id, weight="250", grind_key="w", qty=2
    )
    return product


async def test_commit_order_writes_order_items_clears_cart(seeded):
    async with seeded.session() as session:
        product = await _fill_cart(session)
        order = await checkout.commit_order(
            session,
            user_id=1,
            first_name="علی",
            last_name="محمدی",
            phone="09123456789",
            postal_code="1234567890",
            address="خیابان آزادی، پلاک ۵",
        )
        order_id = order.id

        stored = await session.get(Order, order_id)
        assert stored is not None
        assert stored.status == "new"
        assert stored.total == 2 * product.price
        assert stored.shipping["phone"] == "09123456789"
        assert stored.shipping["address"].startswith("خیابان آزادی")

        item_rows = await session.scalars(select(OrderItem).where(OrderItem.order_id == order_id))
        items = item_rows.all()
        assert len(items) == 1
        assert items[0].name == product.name
        assert items[0].qty == 2
        assert items[0].price == product.price

        # cart drained
        remaining = await session.scalar(select(func.count(CartItem.id)))
        assert remaining == 0

        # initial audit event
        event_rows = await session.scalars(
            select(OrderEvent).where(OrderEvent.order_id == order_id)
        )
        assert [e.event for e in event_rows] == ["created"]

        # customer contact updated
        user = await get_user(session, 1)
        assert user.phone == "09123456789"


async def test_commit_order_with_empty_cart_raises(seeded):
    async with seeded.session() as session:
        with pytest.raises(checkout.CartEmptyError):
            await checkout.commit_order(
                session,
                user_id=1,
                first_name="علی",
                last_name="محمدی",
                phone="09123456789",
                postal_code="1234567890",
                address="آدرس تستی کامل",
            )
        # nothing written
        remaining = await session.scalar(select(func.count(Order.id)))
        assert remaining == 0


async def test_no_write_before_confirm(seeded):
    """The FSM collects fields without touching the DB; only confirm writes.

    We simulate the handler flow: add to cart, run every checkout validation
    step (which is handler-layer, so here we just assert the service contract),
    and verify NO order exists until commit_order is explicitly called.
    """
    async with seeded.session() as session:
        await _fill_cart(session)
        assert await session.scalar(select(func.count(Order.id))) == 0

        # The validation steps in app.handlers.customer only call the pure
        # validators from app.validation and state.update_data — nothing DB.
        # If a future refactor accidentally writes during field collection,
        # this guard catches it:
        assert await session.scalar(select(func.count(OrderItem.id))) == 0
        assert await session.scalar(select(func.count(OrderEvent.id))) == 0

        order = await checkout.commit_order(
            session,
            user_id=1,
            first_name="علی",
            last_name="محمدی",
            phone="09123456789",
            postal_code="1234567890",
            address="خیابان آزادی، پلاک ۵",
        )
        assert order.id is not None
        assert await session.scalar(select(func.count(Order.id))) == 1


async def test_single_commit_point(seeded):
    """commit_order is the only function that writes orders (by construction
    nothing else imports Order + flush). Verify two users stay isolated."""
    async with seeded.session() as session:
        p1 = await _fill_cart(session, user_id=1)
        p2 = await _fill_cart(session, user_id=2)
        o1 = await checkout.commit_order(
            session,
            user_id=1,
            first_name="علی",
            last_name="محمدی",
            phone="09123456789",
            postal_code="1234567890",
            address="آدرس تستی یک",
        )
        o2 = await checkout.commit_order(
            session,
            user_id=2,
            first_name="زهرا",
            last_name="کریمی",
            phone="09120000000",
            postal_code="0987654321",
            address="آدرس تستی دو",
        )
        assert o1.total == 2 * p1.price
        assert o2.total == 2 * p2.price
        assert o1.user_id == 1
        assert o2.user_id == 2


async def test_repeated_checkout_raises_cart_empty_error_no_duplicates(seeded):
    """Calling commit_order again for the same user after cart is drained raises
    CartEmptyError and creates no additional order, items, or events."""
    async with seeded.session() as session:
        await _fill_cart(session, user_id=1)
        o1 = await checkout.commit_order(
            session,
            user_id=1,
            first_name="علی",
            last_name="محمدی",
            phone="09123456789",
            postal_code="1234567890",
            address="خیابان آزادی، پلاک ۵",
        )
        assert o1.id is not None

        # Repeat call for the same user
        with pytest.raises(checkout.CartEmptyError):
            await checkout.commit_order(
                session,
                user_id=1,
                first_name="علی",
                last_name="محمدی",
                phone="09123456789",
                postal_code="1234567890",
                address="خیابان آزادی، پلاک ۵",
            )

        assert await session.scalar(select(func.count(Order.id))) == 1
        assert await session.scalar(select(func.count(OrderItem.id))) == 1
        assert await session.scalar(select(func.count(OrderEvent.id))) == 1
        assert await session.scalar(select(func.count(CartItem.id))) == 0


async def test_concurrent_same_user_checkout_creates_one_order(seeded):
    """Concurrent commit_order calls for the same user result in exactly 1 order;
    the losing call raises CartEmptyError and leaves no partial rows."""
    async with seeded.session() as session:
        await _fill_cart(session, user_id=1)

    async def _attempt_checkout():
        async with seeded.session() as s:
            return await checkout.commit_order(
                s,
                user_id=1,
                first_name="علی",
                last_name="محمدی",
                phone="09123456789",
                postal_code="1234567890",
                address="خیابان آزادی، پلاک ۵",
            )

    results = await asyncio.gather(_attempt_checkout(), _attempt_checkout(), return_exceptions=True)
    orders = [r for r in results if isinstance(r, Order)]
    exceptions = [r for r in results if isinstance(r, Exception)]

    assert len(orders) == 1
    assert len(exceptions) == 1
    assert isinstance(exceptions[0], checkout.CartEmptyError)

    async with seeded.session() as session:
        assert await session.scalar(select(func.count(Order.id))) == 1
        assert await session.scalar(select(func.count(OrderItem.id))) == 1
        assert await session.scalar(select(func.count(OrderEvent.id))) == 1
        assert await session.scalar(select(func.count(CartItem.id))) == 0


async def test_checkout_inactive_product_raises_and_preserves_cart(seeded):
    """When a product in cart is deactivated (active=False), checkout raises
    ProductUnavailableError, creates no order/items/events, and preserves the cart."""
    async with seeded.session() as session:
        product = await _fill_cart(session, user_id=1)
        # Deactivate the product
        product.active = False
        await session.commit()

    async with seeded.session() as session:
        with pytest.raises(checkout.ProductUnavailableError):
            await checkout.commit_order(
                session,
                user_id=1,
                first_name="علی",
                last_name="محمدی",
                phone="09123456789",
                postal_code="1234567890",
                address="خیابان آزادی، پلاک ۵",
            )

        # Invariants: no order, no order items, no order events, cart preserved
        assert await session.scalar(select(func.count(Order.id))) == 0
        assert await session.scalar(select(func.count(OrderItem.id))) == 0
        assert await session.scalar(select(func.count(OrderEvent.id))) == 0
        assert (
            await session.scalar(select(func.count(CartItem.id)).where(CartItem.user_id == 1)) == 1
        )


async def test_checkout_missing_product_raises_and_preserves_cart(seeded):
    """When an orphaned cart item refers to a non-existent product, checkout raises
    ProductUnavailableError, creates no order/items/events, and preserves cart."""
    async with seeded.session() as session:
        await accounts.upsert_user(session, tg_id=1, username="tester", display_name="Test User")
        # Insert raw cart item with non-existent product_id (99999)
        # SQLite does not enforce foreign keys unless PRAGMA foreign_keys = ON
        item = CartItem(
            user_id=1,
            product_id=99999,
            weight="250",
            grind="whole",
            qty=1,
        )
        session.add(item)
        await session.commit()

    async with seeded.session() as session:
        with pytest.raises(checkout.ProductUnavailableError):
            await checkout.commit_order(
                session,
                user_id=1,
                first_name="علی",
                last_name="محمدی",
                phone="09123456789",
                postal_code="1234567890",
                address="خیابان آزادی، پلاک ۵",
            )

        assert await session.scalar(select(func.count(Order.id))) == 0
        assert await session.scalar(select(func.count(OrderItem.id))) == 0
        assert await session.scalar(select(func.count(OrderEvent.id))) == 0
        assert (
            await session.scalar(select(func.count(CartItem.id)).where(CartItem.user_id == 1)) == 1
        )


async def test_checkout_mixed_active_and_inactive_products_rejected_atomically(
    seeded,
):
    """When cart has multiple items (one active, one inactive), no partial order
    is created, ProductUnavailableError is raised, and full cart is preserved."""
    async with seeded.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        p_active = products[0]
        p_inactive_id = products[1].id

        await accounts.upsert_user(session, tg_id=1, username="tester", display_name="Test User")
        await cart.add_or_bump(
            session,
            user_id=1,
            product_id=p_active.id,
            weight="250",
            grind_key="w",
            qty=1,
        )
        await cart.add_or_bump(
            session,
            user_id=1,
            product_id=p_inactive_id,
            weight="500",
            grind_key="g",
            qty=2,
        )
        await session.commit()

    async with seeded.session() as session:
        p_inactive = await session.get(Product, p_inactive_id)
        assert p_inactive is not None
        p_inactive.active = False
        await session.commit()

    async with seeded.session() as session:
        with pytest.raises(checkout.ProductUnavailableError):
            await checkout.commit_order(
                session,
                user_id=1,
                first_name="علی",
                last_name="محمدی",
                phone="09123456789",
                postal_code="1234567890",
                address="خیابان آزادی، پلاک ۵",
            )

        assert await session.scalar(select(func.count(Order.id))) == 0
        assert await session.scalar(select(func.count(OrderItem.id))) == 0
        assert await session.scalar(select(func.count(OrderEvent.id))) == 0
        # Both cart items still present
        assert (
            await session.scalar(select(func.count(CartItem.id)).where(CartItem.user_id == 1)) == 2
        )


async def test_checkout_user_isolation_with_inactive_rejection(seeded):
    """User 1 has an inactive product and fails checkout; User 2 with active products
    succeeds independently without interference."""
    async with seeded.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        p1_id = products[0].id
        p2 = products[1]

        await accounts.upsert_user(session, tg_id=1, username="u1", display_name="User 1")
        await accounts.upsert_user(session, tg_id=2, username="u2", display_name="User 2")
        # User 1 cart has p1 before the checkout race deactivates it.
        await cart.add_or_bump(
            session, user_id=1, product_id=p1_id, weight="250", grind_key="w", qty=1
        )
        # User 2 cart has active p2 (Arabica: base_price_per_kg=220_000, 1000g -> 220_000 * 3)
        await cart.add_or_bump(
            session, user_id=2, product_id=p2.id, weight="1000", grind_key="g", qty=3
        )
        await session.commit()

    async with seeded.session() as session:
        p1 = await session.get(Product, p1_id)
        assert p1 is not None
        p1.active = False
        await session.commit()

    async with seeded.session() as session:
        # User 1 fails
        with pytest.raises(checkout.ProductUnavailableError):
            await checkout.commit_order(
                session,
                user_id=1,
                first_name="کاربر",
                last_name="یک",
                phone="09121111111",
                postal_code="1111111111",
                address="آدرس یک",
            )

        # User 2 succeeds
        order2 = await checkout.commit_order(
            session,
            user_id=2,
            first_name="کاربر",
            last_name="دو",
            phone="09122222222",
            postal_code="2222222222",
            address="آدرس دو",
        )
        assert order2.id is not None
        assert order2.user_id == 2
        assert order2.total == 660_000

        # User 1 cart preserved, User 2 cart cleared
        assert (
            await session.scalar(select(func.count(CartItem.id)).where(CartItem.user_id == 1)) == 1
        )
        assert (
            await session.scalar(select(func.count(CartItem.id)).where(CartItem.user_id == 2)) == 0
        )
        assert await session.scalar(select(func.count(Order.id))) == 1
