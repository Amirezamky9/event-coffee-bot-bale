"""Tests for Increment 3: Transactional Inventory Lifecycle & Checkout Allocation Ledger.

Covers:
1. Reservation at order creation (Product.order_reserved_grams += req, snapshot)
2. Insufficient stock fails atomically & preserves cart (no overselling, rollback)
3. Available grams formula: stock_grams - admin_held_grams - sold_grams - order_reserved_grams
4. Customer cancel in status 'new' releases reservation exactly once (idempotent)
5. Admin reject in status 'new' releases reservation exactly once (idempotent)
6. Admin approve (mark_paid) moves reservation to sold_grams exactly once
7. Status transitions paid -> confirmed -> shipped -> done do not mutate inventory
8. Admin cancel on 'new', 'paid', 'confirmed' and forbids shipped/done
9. Reject -> Resubmit re-reserves stock if available, fails closed if unavailable
10. Concurrent checkout for last available package (two independent DB sessions)
11. Atomic rollback on midway failure preserves cart and original product inventory
12. Legacy/unconfigured product (is_canonical=False or stock_grams=0) fails closed
13. Deterministic integer half-up pricing snapshot in checkout
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import func, select

from app.db.engine import SessionManager
from app.db.models import CartItem, Order, OrderEvent, OrderItem, Product
from app.services import accounts, checkout, purchase
from app.validation import calculate_package_price


@pytest.fixture
async def inventory_db():
    mgr = SessionManager("sqlite+aiosqlite:///:memory:")
    await mgr.initdb()
    yield mgr
    await mgr.close()


async def _setup_canonical_product(
    session,
    *,
    name: str = "Ethiopia Guji",
    base_price_per_kg: int = 1_200_000,
    stock_grams: int = 10_000,
    admin_held_grams: int = 0,
    weights: list[int] | None = None,
    active: bool = True,
    is_canonical: bool = True,
) -> Product:
    product = Product(
        name=name,
        description="Single origin",
        base_price_per_kg=base_price_per_kg,
        price=0,
        stock_grams=stock_grams,
        admin_held_grams=admin_held_grams,
        order_reserved_grams=0,
        sold_grams=0,
        weight_variants=weights or [250, 500, 1000],
        grind_option=False,
        image_url=None,
        is_canonical=is_canonical,
        active=active,
        sort_order=0,
    )
    session.add(product)
    await session.commit()
    await session.refresh(product)
    return product


async def _fill_user_cart(
    session,
    user_id: int,
    product_id: int,
    *,
    weight_grams: int = 250,
    qty: int = 1,
) -> None:
    await accounts.upsert_user(
        session, tg_id=user_id, username=f"user_{user_id}", display_name=f"User {user_id}"
    )
    item = CartItem(
        user_id=user_id,
        product_id=product_id,
        weight=str(weight_grams),
        weight_grams=weight_grams,
        grind="whole",
        qty=qty,
    )
    session.add(item)
    await session.commit()


# 1. Reservation at order creation
async def test_reservation_at_order_creation_snapshots_allocated_grams(inventory_db):
    async with inventory_db.session() as session:
        p = await _setup_canonical_product(
            session, stock_grams=5000, base_price_per_kg=1_000_000, weights=[250, 500]
        )
        pid = p.id
        await _fill_user_cart(session, user_id=10, product_id=pid, weight_grams=250, qty=2)

        order = await checkout.commit_order(
            session,
            user_id=10,
            first_name="علی",
            last_name="رضایی",
            phone="09121111111",
            postal_code="1111111111",
            address="تهران، خیابان ولیعصر",
        )
        oid = order.id

    async with inventory_db.session() as session:
        # Check Product inventory ledger
        prod = await session.get(Product, pid)
        assert prod is not None
        assert prod.stock_grams == 5000
        assert prod.order_reserved_grams == 500  # 2 * 250g reserved
        assert prod.sold_grams == 0
        assert prod.admin_held_grams == 0
        assert prod.available_grams == 4500
        assert prod.physical_on_hand_grams == 5000

        # Check Order
        ord_obj = await session.get(Order, oid)
        assert ord_obj is not None
        assert ord_obj.status == "new"
        assert ord_obj.allocated_grams == 500
        expected_unit_price = calculate_package_price(1_000_000, 250)  # 250_000
        assert ord_obj.total == 2 * expected_unit_price

        # Check OrderItems
        items = (
            await session.scalars(select(OrderItem).where(OrderItem.order_id == oid))
        ).all()
        assert len(items) == 1
        assert items[0].product_id == pid
        assert items[0].qty == 2
        assert items[0].weight_grams == 250
        assert items[0].unit_price == expected_unit_price
        assert items[0].allocated_grams == 500

        # Check OrderEvent audit
        events = (
            await session.scalars(
                select(OrderEvent).where(OrderEvent.order_id == oid).order_by(OrderEvent.id)
            )
        ).all()
        assert len(events) == 1
        assert events[0].event == "created"
        assert events[0].actor_type == "customer"
        assert events[0].actor_id == 10
        assert events[0].delta_grams == 500

        # Cart cleared
        cart_count = await session.scalar(
            select(func.count(CartItem.id)).where(CartItem.user_id == 10)
        )
        assert cart_count == 0


# 2. Insufficient stock fails atomically & preserves cart
async def test_insufficient_stock_fails_atomically_and_preserves_cart(inventory_db):
    async with inventory_db.session() as session:
        p = await _setup_canonical_product(
            session, stock_grams=600, base_price_per_kg=1_000_000, weights=[250, 500]
        )
        pid = p.id
        # User requests 2 * 500g = 1000g, but only 600g available
        await _fill_user_cart(session, user_id=20, product_id=pid, weight_grams=500, qty=2)

        with pytest.raises(checkout.InsufficientStockError):
            await checkout.commit_order(
                session,
                user_id=20,
                first_name="مریم",
                last_name="احمدی",
                phone="09122222222",
                postal_code="2222222222",
                address="اصفهان، میدان نقش جهان",
            )

    async with inventory_db.session() as session:
        # Product untouched
        prod = await session.get(Product, pid)
        assert prod is not None
        assert prod.order_reserved_grams == 0
        assert prod.available_grams == 600

        # No orders or events
        assert await session.scalar(select(func.count(Order.id))) == 0
        assert await session.scalar(select(func.count(OrderItem.id))) == 0
        assert await session.scalar(select(func.count(OrderEvent.id))) == 0

        # Cart is intact
        cart_items = (
            await session.scalars(select(CartItem).where(CartItem.user_id == 20))
        ).all()
        assert len(cart_items) == 1
        assert cart_items[0].qty == 2


# 3. Available grams formula
async def test_available_grams_formula_respects_admin_held_sold_reserved(inventory_db):
    async with inventory_db.session() as session:
        p = await _setup_canonical_product(
            session,
            stock_grams=10_000,
            admin_held_grams=2_000,
            weights=[250, 500, 1000],
        )
        pid = p.id
        p.sold_grams = 3_000
        p.order_reserved_grams = 1_000
        await session.commit()

        # Available = 10000 - 2000 - 3000 - 1000 = 4000g
        prod = await session.get(Product, pid)
        assert prod.available_grams == 4000

        # Attempt to order 9 x 500g = 4500g -> fails
        await _fill_user_cart(session, user_id=30, product_id=pid, weight_grams=500, qty=9)
        with pytest.raises(checkout.InsufficientStockError):
            await checkout.commit_order(
                session,
                user_id=30,
                first_name="سارا",
                last_name="کاظمی",
                phone="09123333333",
                postal_code="3333333333",
                address="شیراز، خیابان زند",
            )

        # Fix cart to 8 x 500g = 4000g -> succeeds exactly
        item = await session.scalar(select(CartItem).where(CartItem.user_id == 30))
        item.qty = 8
        await session.commit()

        order = await checkout.commit_order(
            session,
            user_id=30,
            first_name="سارا",
            last_name="کاظمی",
            phone="09123333333",
            postal_code="3333333333",
            address="شیراز، خیابان زند",
        )
        assert order.allocated_grams == 4000

    async with inventory_db.session() as session:
        prod = await session.get(Product, pid)
        assert prod.order_reserved_grams == 5000  # 1000 + 4000
        assert prod.available_grams == 0


# 4. Customer cancel releases reservation once (idempotent)
async def test_customer_cancel_in_new_releases_reservation_once(inventory_db):
    async with inventory_db.session() as session:
        p = await _setup_canonical_product(session, stock_grams=2000, weights=[250, 500])
        pid = p.id
        await _fill_user_cart(session, user_id=40, product_id=pid, weight_grams=500, qty=1)
        order = await checkout.commit_order(
            session,
            user_id=40,
            first_name="رضا",
            last_name="نوری",
            phone="09124444444",
            postal_code="4444444444",
            address="تبریز، خیابان امام",
        )
        oid = order.id

    async with inventory_db.session() as session:
        prod = await session.get(Product, pid)
        assert prod.order_reserved_grams == 500
        assert prod.available_grams == 1500

        cancelled = await purchase.cancel_pending_payment(session, oid, actor_id=40)
        assert cancelled.status == "cancelled"
        assert cancelled.allocated_grams == 0

    async with inventory_db.session() as session:
        prod = await session.get(Product, pid)
        assert prod.order_reserved_grams == 0
        assert prod.available_grams == 2000

        # Verify audit event
        events = (
            await session.scalars(
                select(OrderEvent).where(OrderEvent.order_id == oid).order_by(OrderEvent.id)
            )
        ).all()
        assert len(events) == 2
        assert events[1].event == "status:cancelled"
        assert events[1].actor_type == "customer"
        assert events[1].actor_id == 40
        assert events[1].delta_grams == -500

        # Repeated cancel must fail with BadTransition and NOT double-release
        with pytest.raises(purchase.BadTransition):
            await purchase.cancel_pending_payment(session, oid, actor_id=40)

        prod_after = await session.get(Product, pid)
        assert prod_after.order_reserved_grams == 0
        assert prod_after.available_grams == 2000


# 5. Admin reject releases reservation once (idempotent)
async def test_admin_reject_releases_reservation_once(inventory_db):
    async with inventory_db.session() as session:
        p = await _setup_canonical_product(session, stock_grams=2000, weights=[250, 500])
        pid = p.id
        await _fill_user_cart(session, user_id=50, product_id=pid, weight_grams=250, qty=2)
        order = await checkout.commit_order(
            session,
            user_id=50,
            first_name="امید",
            last_name="مرادی",
            phone="09125555555",
            postal_code="5555555555",
            address="مشهد، خیابان راهنمایی",
        )
        oid = order.id

    async with inventory_db.session() as session:
        rejected = await purchase.reject_payment(
            session, oid, "فیش ناخوانا است", admin_id=999
        )
        assert rejected.status == purchase.STATUS_REJECTED
        assert rejected.allocated_grams == 0

    async with inventory_db.session() as session:
        prod = await session.get(Product, pid)
        assert prod.order_reserved_grams == 0
        assert prod.available_grams == 2000

        events = (
            await session.scalars(
                select(OrderEvent).where(OrderEvent.order_id == oid).order_by(OrderEvent.id)
            )
        ).all()
        assert len(events) == 2
        assert events[1].event == "payment_rejected"
        assert events[1].actor_type == "admin"
        assert events[1].actor_id == 999
        assert events[1].delta_grams == -500
        assert events[1].note == "فیش ناخوانا است"

        # Repeated reject must fail and not release again
        with pytest.raises(purchase.BadTransition):
            await purchase.reject_payment(session, oid, "تکرار", admin_id=999)

        prod_after = await session.get(Product, pid)
        assert prod_after.order_reserved_grams == 0
        assert prod_after.available_grams == 2000


# 6. Admin approve (mark_paid) moves reservation to sold_grams
async def test_admin_approve_moves_reservation_to_sold_once(inventory_db):
    async with inventory_db.session() as session:
        p = await _setup_canonical_product(session, stock_grams=3000, weights=[250, 500])
        pid = p.id
        await _fill_user_cart(session, user_id=60, product_id=pid, weight_grams=500, qty=2)
        order = await checkout.commit_order(
            session,
            user_id=60,
            first_name="حسین",
            last_name="کریمی",
            phone="09126666666",
            postal_code="6666666666",
            address="کرج، رجایی شهر",
        )
        oid = order.id

    async with inventory_db.session() as session:
        paid = await purchase.mark_paid(session, oid, admin_id=888)
        assert paid.status == purchase.STATUS_PAID
        assert paid.allocated_grams == 1000  # snapshot maintained for order

    async with inventory_db.session() as session:
        prod = await session.get(Product, pid)
        assert prod.order_reserved_grams == 0
        assert prod.sold_grams == 1000
        assert prod.available_grams == 2000
        assert prod.physical_on_hand_grams == 2000

        events = (
            await session.scalars(
                select(OrderEvent).where(OrderEvent.order_id == oid).order_by(OrderEvent.id)
            )
        ).all()
        assert len(events) == 2
        assert events[1].event == "paid"
        assert events[1].actor_type == "admin"
        assert events[1].actor_id == 888
        assert events[1].delta_grams == 0  # no change to available (hold -> sold)

        # Repeated mark_paid fails
        with pytest.raises(purchase.BadTransition):
            await purchase.mark_paid(session, oid, admin_id=888)

        prod_after = await session.get(Product, pid)
        assert prod_after.sold_grams == 1000
        assert prod_after.order_reserved_grams == 0


# 7. Post-paid transitions (confirmed -> shipped -> done) do not mutate inventory
async def test_subsequent_status_transitions_do_not_mutate_inventory(inventory_db):
    async with inventory_db.session() as session:
        p = await _setup_canonical_product(session, stock_grams=3000, weights=[250, 500])
        pid = p.id
        await _fill_user_cart(session, user_id=70, product_id=pid, weight_grams=250, qty=1)
        order = await checkout.commit_order(
            session,
            user_id=70,
            first_name="مهدی",
            last_name="صادقی",
            phone="09127777777",
            postal_code="7777777777",
            address="قم، بلوار امین",
        )
        oid = order.id
        await purchase.mark_paid(session, oid, admin_id=1)

    for target_status in ("confirmed", "shipped", "done"):
        async with inventory_db.session() as session:
            await purchase.change_status(
                session, oid, target_status, tracking_note="پست پیشتاز", admin_id=1
            )
            prod = await session.get(Product, pid)
            assert prod.sold_grams == 250
            assert prod.order_reserved_grams == 0
            assert prod.available_grams == 2750

    async with inventory_db.session() as session:
        events = (
            await session.scalars(
                select(OrderEvent).where(OrderEvent.order_id == oid).order_by(OrderEvent.id)
            )
        ).all()
        # created, paid, status:confirmed, status:shipped, status:done
        assert len(events) == 5
        for ev in events[2:]:
            assert ev.actor_type == "admin"
            assert ev.delta_grams == 0


# 8. Admin cancellation on new, paid, confirmed, and forbidden on shipped/done
async def test_admin_cancel_on_new_paid_confirmed_and_shipped_boundary(inventory_db):
    # Case A: Admin cancel on 'new'
    async with inventory_db.session() as session:
        p1 = await _setup_canonical_product(session, name="P1", stock_grams=2000)
        p1_id = p1.id
        await _fill_user_cart(session, 81, p1_id, weight_grams=250, qty=2)
        o1 = await checkout.commit_order(
            session,
            user_id=81,
            first_name="A",
            last_name="B",
            phone="09128888881",
            postal_code="8888888881",
            address="آدرس یک",
        )
        o1_id = o1.id
        await purchase.change_status(
            session, o1_id, "cancelled", tracking_note="عدم واریز", admin_id=99
        )

    async with inventory_db.session() as session:
        prod1 = await session.get(Product, p1_id)
        assert prod1.order_reserved_grams == 0
        assert prod1.sold_grams == 0
        assert prod1.available_grams == 2000
        ord1 = await session.get(Order, o1_id)
        assert ord1.status == "cancelled"
        assert ord1.allocated_grams == 0

    # Case B: Admin cancel on 'paid' (returns from sold_grams)
    async with inventory_db.session() as session:
        p2 = await _setup_canonical_product(session, name="P2", stock_grams=2000)
        p2_id = p2.id
        await _fill_user_cart(session, 82, p2_id, weight_grams=500, qty=1)
        o2 = await checkout.commit_order(
            session,
            user_id=82,
            first_name="C",
            last_name="D",
            phone="09128888882",
            postal_code="8888888882",
            address="آدرس دو",
        )
        o2_id = o2.id
        await purchase.mark_paid(session, o2_id, admin_id=99)
        # Cancel paid order
        await purchase.change_status(
            session, o2_id, "cancelled", tracking_note="درخواست انصراف تلفنی", admin_id=99
        )

    async with inventory_db.session() as session:
        prod2 = await session.get(Product, p2_id)
        assert prod2.sold_grams == 0  # returned from sold
        assert prod2.order_reserved_grams == 0
        assert prod2.available_grams == 2000
        ord2 = await session.get(Order, o2_id)
        assert ord2.status == "cancelled"
        assert ord2.allocated_grams == 0

    # Case C: Admin cancel on 'confirmed' (returns from sold_grams)
    async with inventory_db.session() as session:
        p3 = await _setup_canonical_product(session, name="P3", stock_grams=2000)
        p3_id = p3.id
        await _fill_user_cart(session, 83, p3_id, weight_grams=250, qty=1)
        o3 = await checkout.commit_order(
            session,
            user_id=83,
            first_name="E",
            last_name="F",
            phone="09128888883",
            postal_code="8888888883",
            address="آدرس سه",
        )
        o3_id = o3.id
        await purchase.mark_paid(session, o3_id, admin_id=99)
        await purchase.change_status(session, o3_id, "confirmed", admin_id=99)
        await purchase.change_status(
            session, o3_id, "cancelled", tracking_note="لغو قبل ارسال", admin_id=99
        )

    async with inventory_db.session() as session:
        prod3 = await session.get(Product, p3_id)
        assert prod3.sold_grams == 0
        assert prod3.available_grams == 2000

    # Case D: Admin cancel on 'shipped' / 'done' must be rejected (out of scope)
    async with inventory_db.session() as session:
        p4 = await _setup_canonical_product(session, name="P4", stock_grams=2000)
        p4_id = p4.id
        await _fill_user_cart(session, 84, p4_id, weight_grams=250, qty=1)
        o4 = await checkout.commit_order(
            session,
            user_id=84,
            first_name="G",
            last_name="H",
            phone="09128888884",
            postal_code="8888888884",
            address="آدرس چهار",
        )
        o4_id = o4.id
        await purchase.mark_paid(session, o4_id, admin_id=99)
        await purchase.change_status(session, o4_id, "shipped", admin_id=99)

        with pytest.raises(purchase.BadTransition):
            await purchase.change_status(session, o4_id, "cancelled", admin_id=99)

        prod4 = await session.get(Product, p4_id)
        assert prod4.sold_grams == 250
        assert prod4.available_grams == 1750


# 9. Reject -> Resubmit Lifecycle (stock re-reservation and insufficient stock rejection)
async def test_reject_resubmit_lifecycle_re_reserves_stock_or_fails_closed(inventory_db):
    async with inventory_db.session() as session:
        p = await _setup_canonical_product(session, stock_grams=1000, weights=[500])
        pid = p.id
        await _fill_user_cart(session, 90, pid, weight_grams=500, qty=1)
        order = await checkout.commit_order(
            session,
            user_id=90,
            first_name="نوید",
            last_name="بهار",
            phone="09129999990",
            postal_code="9999999990",
            address="تهران",
        )
        oid = order.id

    # Admin rejects payment -> releases 500g
    async with inventory_db.session() as session:
        await purchase.reject_payment(session, oid, "فیش اشتباه", admin_id=1)
        prod = await session.get(Product, pid)
        assert prod.order_reserved_grams == 0
        assert prod.available_grams == 1000

    # User resubmits -> re-reserves 500g
    async with inventory_db.session() as session:
        resubmitted = await purchase.resubmit_receipt(session, oid)
        assert resubmitted is not None
        assert resubmitted.status == "new"
        assert resubmitted.allocated_grams == 500

    async with inventory_db.session() as session:
        prod = await session.get(Product, pid)
        assert prod.order_reserved_grams == 500
        assert prod.available_grams == 500

    # Admin rejects payment again -> releases 500g
    async with inventory_db.session() as session:
        await purchase.reject_payment(session, oid, "فیش مجدداً اشتباه", admin_id=1)
        # Meanwhile, another user buys the remaining 1000g
        prod = await session.get(Product, pid)
        prod.sold_grams = 1000
        await session.commit()

    # User attempts to resubmit, but no available grams left -> must fail closed!
    async with inventory_db.session() as session:
        with pytest.raises(purchase.InsufficientStockError):
            await purchase.resubmit_receipt(session, oid)

        # Order remains rejected, product untouched
        ord_obj = await session.get(Order, oid)
        assert ord_obj.status == purchase.STATUS_REJECTED
        prod = await session.get(Product, pid)
        assert prod.order_reserved_grams == 0
        assert prod.available_grams == 0


# 10. Concurrent checkout for last available package (two independent DB sessions)
async def test_concurrent_checkout_for_last_package_allows_one_winner(inventory_db):
    async with inventory_db.session() as session:
        p = await _setup_canonical_product(session, stock_grams=500, weights=[500])
        pid = p.id
        await _fill_user_cart(session, user_id=101, product_id=pid, weight_grams=500, qty=1)
        await _fill_user_cart(session, user_id=102, product_id=pid, weight_grams=500, qty=1)

    async def _try_checkout(uid: int):
        async with inventory_db.session() as s:
            return await checkout.commit_order(
                s,
                user_id=uid,
                first_name=f"User{uid}",
                last_name="Test",
                phone=f"09120000{uid:03d}",
                postal_code=f"1111111{uid:03d}",
                address="آدرس",
            )

    results = await asyncio.gather(
        _try_checkout(101), _try_checkout(102), return_exceptions=True
    )
    orders = [r for r in results if isinstance(r, Order)]
    exceptions = [r for r in results if isinstance(r, Exception)]

    assert len(orders) == 1, f"Expected exactly 1 success, got: {results}"
    assert len(exceptions) == 1
    assert isinstance(exceptions[0], checkout.InsufficientStockError)

    async with inventory_db.session() as session:
        prod = await session.get(Product, pid)
        assert prod.order_reserved_grams == 500
        assert prod.available_grams == 0

        # Winning user cart drained, losing user cart preserved
        winner_id = orders[0].user_id
        loser_id = 102 if winner_id == 101 else 101
        assert (
            await session.scalar(
                select(func.count(CartItem.id)).where(CartItem.user_id == winner_id)
            )
            == 0
        )
        assert (
            await session.scalar(
                select(func.count(CartItem.id)).where(CartItem.user_id == loser_id)
            )
            == 1
        )


# 11. Rollback on midway failure preserves cart and original product inventory
async def test_rollback_on_midway_failure_preserves_product_and_cart(inventory_db):
    async with inventory_db.session() as session:
        p = await _setup_canonical_product(session, stock_grams=2000, weights=[250, 500])
        pid = p.id
        await _fill_user_cart(session, user_id=110, product_id=pid, weight_grams=250, qty=1)

        # Simulate unexpected failure during update_contact
        with (
            patch(
                "app.services.checkout.update_contact",
                AsyncMock(side_effect=RuntimeError("Simulated contact failure")),
            ),
            pytest.raises(RuntimeError, match="Simulated contact failure"),
        ):
            await checkout.commit_order(
                session,
                user_id=110,
                first_name="تست",
                last_name="خراب",
                phone="09121111110",
                postal_code="1111111110",
                address="آدرس خراب",
            )

    async with inventory_db.session() as session:
        prod = await session.get(Product, pid)
        assert prod.order_reserved_grams == 0
        assert prod.available_grams == 2000

        # No order rows created
        assert await session.scalar(select(func.count(Order.id))) == 0
        assert await session.scalar(select(func.count(OrderItem.id))) == 0
        assert await session.scalar(select(func.count(OrderEvent.id))) == 0

        # Cart still exists
        assert (
            await session.scalar(
                select(func.count(CartItem.id)).where(CartItem.user_id == 110)
            )
            == 1
        )


# 12. Legacy/unconfigured product fails closed
async def test_legacy_unconfigured_product_fails_closed_in_checkout(inventory_db):
    async with inventory_db.session() as session:
        # Legacy unconfigured product with is_canonical=False and stock=0
        p = await _setup_canonical_product(
            session,
            name="Old Legacy Blend",
            stock_grams=0,
            base_price_per_kg=1_000_000,
            is_canonical=False,
        )
        pid = p.id
        await _fill_user_cart(session, user_id=120, product_id=pid, weight_grams=250, qty=1)

        with pytest.raises(checkout.ProductUnavailableError):
            await checkout.commit_order(
                session,
                user_id=120,
                first_name="قدیمی",
                last_name="کاربر",
                phone="09121111120",
                postal_code="1111111120",
                address="آدرس قدیمی",
            )

    async with inventory_db.session() as session:
        assert await session.scalar(select(func.count(Order.id))) == 0
        # Cart preserved
        assert (
            await session.scalar(
                select(func.count(CartItem.id)).where(CartItem.user_id == 120)
            )
            == 1
        )


# 13. Deterministic integer half-up pricing snapshot in checkout
async def test_deterministic_half_up_pricing_snapshot(inventory_db):
    async with inventory_db.session() as session:
        # base price 1,750,000 Rial / 1000g
        p = await _setup_canonical_product(
            session,
            name="Special Blend",
            base_price_per_kg=1_750_000,
            stock_grams=10_000,
            weights=[250, 333, 500],
        )
        pid = p.id
        # 2 x 250g: unit price = (1750000 * 250 + 500) // 1000 = 437500. Subtotal = 875000
        # 1 x 333g: unit price = (1750000 * 333 + 500) // 1000 = 582750. Subtotal = 582750
        await _fill_user_cart(session, user_id=130, product_id=pid, weight_grams=250, qty=2)

        item2 = CartItem(
            user_id=130,
            product_id=pid,
            weight="333",
            weight_grams=333,
            grind="whole",
            qty=1,
        )
        session.add(item2)
        await session.commit()

        order = await checkout.commit_order(
            session,
            user_id=130,
            first_name="دقیق",
            last_name="محاسب",
            phone="09121111130",
            postal_code="1111111130",
            address="آدرس دقیق",
        )
        oid = order.id

    async with inventory_db.session() as session:
        ord_obj = await session.get(Order, oid)
        assert ord_obj.total == 875_000 + 582_750  # 1,457,750 Rial
        assert ord_obj.allocated_grams == 2 * 250 + 333  # 833g

        items = (
            await session.scalars(
                select(OrderItem).where(OrderItem.order_id == oid).order_by(OrderItem.id)
            )
        ).all()
        assert len(items) == 2
        assert items[0].weight_grams == 250
        assert items[0].unit_price == 437_500
        assert items[0].allocated_grams == 500

        assert items[1].weight_grams == 333
        assert items[1].unit_price == 582_750
        assert items[1].allocated_grams == 333
