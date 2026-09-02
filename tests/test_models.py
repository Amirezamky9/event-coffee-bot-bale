"""Unit and integration tests for SQLAlchemy data models and ledger math."""

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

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


def test_user_identity_column_is_platform_user_id() -> None:
    column = User.__table__.c.platform_user_id
    assert column.primary_key
    assert column.name == "platform_user_id"
    assert "tg_id" not in User.__table__.c


@pytest.mark.asyncio
async def test_user_model(db_session: AsyncSession) -> None:
    user = User(
        tg_id=12345678,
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
async def test_user_accepts_platform_user_id_compatibility_alias() -> None:
    user = User(platform_user_id=42, display_name="Compatibility")

    assert user.tg_id == 42
    assert user.platform_user_id == 42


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


@pytest.mark.asyncio
async def test_orm_relationships(db_session: AsyncSession) -> None:
    """Verify typed SQLAlchemy relationship navigations across the model graph."""
    user = User(
        tg_id=98765432,
        username="rel_tester",
    )
    product = Product(
        name="Kenya AA",
        base_price_per_kg=2_500_000,
        stock_grams=2000,
    )
    db_session.add_all([user, product])
    await db_session.commit()

    cart_item = CartItem(
        user_id=user.tg_id,
        product_id=product.id,
        weight="500g",
        weight_grams=500,
        qty=1,
    )
    order = Order(
        user_id=user.tg_id,
        status="new",
        total=1_250_000,
        allocated_grams=500,
    )
    db_session.add_all([cart_item, order])
    await db_session.commit()

    order_item = OrderItem(
        order_id=order.id,
        product_id=product.id,
        name="Kenya AA",
        price=1_250_000,
        qty=1,
    )
    order_event = OrderEvent(
        order_id=order.id,
        event="created",
    )
    receipt = PaymentReceipt(
        order_id=order.id,
        file_id="fid_123",
    )
    tx = BalePaymentTransaction(
        order_id=order.id,
        transaction_id="tx_rel_01",
        amount=1_250_000,
    )
    db_session.add_all([order_item, order_event, receipt, tx])
    await db_session.commit()

    delivery = AdminReceiptDelivery(
        receipt_id=receipt.id,
        order_id=order.id,
        admin_id=11223344,
        message_id=556677,
    )
    db_session.add(delivery)
    await db_session.commit()

    # Clear identity map and query with relationships loaded
    db_session.expunge_all()

    # User -> orders, cart_items
    user_res = await db_session.execute(
        select(User)
        .options(selectinload(User.orders), selectinload(User.cart_items))
        .where(User.tg_id == user.tg_id)
    )
    queried_user = user_res.scalar_one()
    assert len(queried_user.orders) == 1
    assert queried_user.orders[0].id == order.id
    assert len(queried_user.cart_items) == 1
    assert queried_user.cart_items[0].product_id == product.id

    # Product -> cart_items
    prod_res = await db_session.execute(
        select(Product).options(selectinload(Product.cart_items)).where(Product.id == product.id)
    )
    queried_product = prod_res.scalar_one()
    assert len(queried_product.cart_items) == 1
    assert queried_product.cart_items[0].user_id == user.tg_id

    # CartItem -> user, product
    cart_res = await db_session.execute(
        select(CartItem)
        .options(selectinload(CartItem.user), selectinload(CartItem.product))
        .where(CartItem.id == cart_item.id)
    )
    queried_cart = cart_res.scalar_one()
    assert queried_cart.user.tg_id == user.tg_id
    assert queried_cart.product.id == product.id

    # Order -> user, items, events, receipts, admin_deliveries, payment_transactions
    order_res = await db_session.execute(
        select(Order)
        .options(
            selectinload(Order.user),
            selectinload(Order.items).selectinload(OrderItem.order),
            selectinload(Order.events).selectinload(OrderEvent.order),
            selectinload(Order.receipts).selectinload(PaymentReceipt.order),
            selectinload(Order.admin_deliveries).selectinload(AdminReceiptDelivery.order),
            selectinload(Order.payment_transactions).selectinload(BalePaymentTransaction.order),
        )
        .where(Order.id == order.id)
    )
    queried_order = order_res.scalar_one()
    assert queried_order.user.tg_id == user.tg_id
    assert len(queried_order.items) == 1
    assert queried_order.items[0].name == "Kenya AA"
    assert queried_order.items[0].order.id == order.id
    assert len(queried_order.events) == 1
    assert queried_order.events[0].event == "created"
    assert queried_order.events[0].order.id == order.id
    assert len(queried_order.receipts) == 1
    assert queried_order.receipts[0].file_id == "fid_123"
    assert queried_order.receipts[0].order.id == order.id
    assert len(queried_order.admin_deliveries) == 1
    assert queried_order.admin_deliveries[0].admin_id == 11223344
    assert queried_order.admin_deliveries[0].order.id == order.id
    assert len(queried_order.payment_transactions) == 1
    assert queried_order.payment_transactions[0].transaction_id == "tx_rel_01"
    assert queried_order.payment_transactions[0].order.id == order.id

    # PaymentReceipt -> order, admin_deliveries
    receipt_res = await db_session.execute(
        select(PaymentReceipt)
        .options(
            selectinload(PaymentReceipt.order),
            selectinload(PaymentReceipt.admin_deliveries),
        )
        .where(PaymentReceipt.id == receipt.id)
    )
    queried_receipt = receipt_res.scalar_one()
    assert queried_receipt.order.id == order.id
    assert len(queried_receipt.admin_deliveries) == 1
    assert queried_receipt.admin_deliveries[0].id == delivery.id

    # AdminReceiptDelivery -> order, receipt
    delivery_res = await db_session.execute(
        select(AdminReceiptDelivery)
        .options(
            selectinload(AdminReceiptDelivery.order),
            selectinload(AdminReceiptDelivery.receipt),
        )
        .where(AdminReceiptDelivery.id == delivery.id)
    )
    queried_delivery = delivery_res.scalar_one()
    assert queried_delivery.order.id == order.id
    assert queried_delivery.receipt is not None
    assert queried_delivery.receipt.id == receipt.id

    # BalePaymentTransaction -> order
    tx_res = await db_session.execute(
        select(BalePaymentTransaction)
        .options(selectinload(BalePaymentTransaction.order))
        .where(BalePaymentTransaction.id == tx.id)
    )
    queried_tx = tx_res.scalar_one()
    assert queried_tx.order.id == order.id
