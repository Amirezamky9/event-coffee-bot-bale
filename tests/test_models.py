"""Unit and integration tests for SQLAlchemy data models and ledger math."""

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    AdminAuditEvent,
    AdminReceiptDelivery,
    BalePaymentTransaction,
    CartItem,
    Order,
    OrderEvent,
    OrderItem,
    PaymentReceipt,
    Product,
    User,
)


@pytest.mark.asyncio
async def test_user_model(db_session: AsyncSession) -> None:
    user = User(
        platform_user_id=12345678,
        username="coffeelover",
        first_name="Ali",
        last_name="Reza",
        phone="09121234567",
        postal_code="1234567890",
        address="Tehran, Valiasr St",
    )
    db_session.add(user)
    await db_session.commit()

    saved = await db_session.get(User, 12345678)
    assert saved is not None
    assert saved.username == "coffeelover"
    assert saved.first_name == "Ali"


@pytest.mark.asyncio
async def test_product_ledger_properties_and_markups(db_session: AsyncSession) -> None:
    product = Product(
        name="Ethiopia Yirgacheffe",
        description="Floral & Fruity",
        base_price_per_kg=2_000_000,
        stock_grams=1000,
        admin_held_grams=100,
        order_reserved_grams=250,
        sold_grams=250,
        weight_variants=[250, 500, 1000],
        package_markups={"250": 15, "500": 10},
    )
    db_session.add(product)
    await db_session.commit()

    assert product.available_grams == 400
    assert product.physical_on_hand_grams == 750
    assert product.canonical_weights == [250, 500, 1000]
    assert product.get_markup(250) == 15
    assert product.get_markup(500) == 10
    assert product.get_markup(1000) == 0


@pytest.mark.asyncio
async def test_cart_item_and_unique_constraint(db_session: AsyncSession) -> None:
    product = Product(
        name="Colombia Supremo",
        base_price_per_kg=1_500_000,
        stock_grams=1000,
    )
    db_session.add(product)
    await db_session.commit()

    item1 = CartItem(
        user_id=12345678,
        product_id=product.id,
        weight="250g",
        weight_grams=250,
        grind="espresso",
        qty=2,
    )
    db_session.add(item1)
    await db_session.commit()

    # Duplicate choice for same user/product/weight/grind must violate unique constraint
    item2 = CartItem(
        user_id=12345678,
        product_id=product.id,
        weight="250g",
        weight_grams=250,
        grind="espresso",
        qty=1,
    )
    db_session.add(item2)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_order_and_bale_payment_transaction(db_session: AsyncSession) -> None:
    order = Order(
        user_id=12345678,
        status="new",
        total=4_750_000,
        allocated_grams=500,
        payment_method="bale_pay",
        bale_transaction_id="tx_bale_1001",
        shipping={"name": "Ali Reza", "phone": "09121234567"},
    )
    db_session.add(order)
    await db_session.commit()

    order_item = OrderItem(
        order_id=order.id,
        product_id=1,
        name="Colombia Supremo",
        price=4_750_000,
        unit_price=2_375_000,
        markup_percent=10,
        weight="250g",
        weight_grams=250,
        allocated_grams=500,
        grind="whole",
        qty=2,
    )
    db_session.add(order_item)

    tx1 = BalePaymentTransaction(
        order_id=order.id,
        transaction_id="tx_bale_1001",
        status="paid",
        amount=4_750_000,
        currency="IRR",
        inquiry_status="PAID",
    )
    db_session.add(tx1)
    await db_session.commit()

    # Duplicate transaction_id must fail unique constraint
    tx2 = BalePaymentTransaction(
        order_id=order.id,
        transaction_id="tx_bale_1001",
        status="pending",
        amount=4_750_000,
    )
    db_session.add(tx2)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_order_event_receipt_and_audit(db_session: AsyncSession) -> None:
    order = Order(
        user_id=12345678,
        status="new",
        total=1_000_000,
        allocated_grams=250,
    )
    db_session.add(order)
    await db_session.commit()

    event = OrderEvent(
        order_id=order.id,
        event="order_created",
        actor_type="customer",
        actor_id=12345678,
        delta_grams=250,
        note="Initial checkout",
    )
    receipt = PaymentReceipt(
        order_id=order.id,
        file_id="bale_file_id_xyz",
    )
    db_session.add_all([event, receipt])
    await db_session.commit()

    delivery = AdminReceiptDelivery(
        receipt_id=receipt.id,
        order_id=order.id,
        admin_id=87654321,
        message_id=998877,
    )
    audit = AdminAuditEvent(
        admin_id=87654321,
        action="product_update",
        details={"product_id": 1, "stock_grams": 5000},
    )
    db_session.add_all([delivery, audit])
    await db_session.commit()

    query = select(AdminAuditEvent).where(AdminAuditEvent.admin_id == 87654321)
    res = await db_session.execute(query)
    assert res.scalar_one().action == "product_update"
