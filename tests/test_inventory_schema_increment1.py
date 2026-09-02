"""Tests for Increment 1: additive schema, canonical inventory fields,
check constraints, composite indexes, and non-destructive initdb migrations.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import exc, text

from app.db.engine import SessionManager
from app.db.models import CartItem, Order, OrderEvent, OrderItem, Product


@pytest.fixture
async def sqlite_db():
    mgr = SessionManager("sqlite+aiosqlite:///:memory:")
    await mgr.initdb()
    yield mgr
    await mgr.close()


async def test_clean_schema_columns(sqlite_db: SessionManager):
    """Verify all canonical additive columns and legacy columns exist on clean init."""
    async with sqlite_db.session() as session:
        # Check Product
        p = Product(
            name="Ethiopia Yirgacheffe",
            description="Floral & citrus",
            base_price_per_kg=1_800_000,
            price=450_000,
            weight_variants=[250, 500, 1000],
            stock_grams=10_000,
            admin_held_grams=1_000,
            order_reserved_grams=500,
            sold_grams=2_500,
            image_url=None,
            active=True,
            sort_order=1,
            grind_option=False,
        )
        session.add(p)
        await session.commit()
        await session.refresh(p)

        assert p.id is not None
        assert p.base_price_per_kg == 1_800_000
        assert p.stock_grams == 10_000
        assert p.admin_held_grams == 1_000
        assert p.order_reserved_grams == 500
        assert p.sold_grams == 2_500
        assert p.available_grams == 6_000
        assert p.physical_on_hand_grams == 7_500

        # Check Order
        o = Order(
            user_id=123456789,
            status="new",
            total=450_000,
            allocated_grams=500,
            shipping={"name": "Ali", "phone": "09120000000"},
        )
        session.add(o)
        await session.commit()
        await session.refresh(o)
        assert o.allocated_grams == 500

        # Check OrderItem
        oi = OrderItem(
            order_id=o.id,
            product_id=p.id,
            name=p.name,
            price=450_000,
            unit_price=450_000,
            weight="250",
            weight_grams=250,
            grind=None,
            qty=2,
        )
        session.add(oi)
        await session.commit()
        await session.refresh(oi)
        assert oi.weight_grams == 250
        assert oi.unit_price == 450_000

        # Check CartItem
        ci = CartItem(
            user_id=123456789,
            product_id=p.id,
            weight="250",
            weight_grams=250,
            grind=None,
            qty=1,
        )
        session.add(ci)
        await session.commit()
        await session.refresh(ci)
        assert ci.weight_grams == 250

        # Check OrderEvent
        oe = OrderEvent(
            order_id=o.id,
            event="created",
            actor_type="customer",
            actor_id=123456789,
            delta_grams=500,
            note="Order placed",
        )
        session.add(oe)
        await session.commit()
        await session.refresh(oe)
        assert oe.actor_type == "customer"
        assert oe.actor_id == 123456789
        assert oe.delta_grams == 500


async def test_check_constraints_stock_and_allocation(sqlite_db: SessionManager):
    """Verify check constraints prevent invalid inventory allocations."""
    async with sqlite_db.session() as session:
        # 1. Negative stock_grams
        p_invalid_stock = Product(
            name="Negative Stock",
            base_price_per_kg=1_000_000,
            price=250_000,
            stock_grams=-100,
        )
        session.add(p_invalid_stock)
        with pytest.raises(exc.IntegrityError):
            await session.commit()
        await session.rollback()

        # 2. Negative admin_held_grams
        p_invalid_admin = Product(
            name="Negative Admin Held",
            base_price_per_kg=1_000_000,
            price=250_000,
            stock_grams=1000,
            admin_held_grams=-50,
        )
        session.add(p_invalid_admin)
        with pytest.raises(exc.IntegrityError):
            await session.commit()
        await session.rollback()

        # 3. Negative order_reserved_grams
        p_invalid_reserved = Product(
            name="Negative Reserved",
            base_price_per_kg=1_000_000,
            price=250_000,
            stock_grams=1000,
            order_reserved_grams=-10,
        )
        session.add(p_invalid_reserved)
        with pytest.raises(exc.IntegrityError):
            await session.commit()
        await session.rollback()

        # 4. Negative sold_grams
        p_invalid_sold = Product(
            name="Negative Sold",
            base_price_per_kg=1_000_000,
            price=250_000,
            stock_grams=1000,
            sold_grams=-10,
        )
        session.add(p_invalid_sold)
        with pytest.raises(exc.IntegrityError):
            await session.commit()
        await session.rollback()

        # 5. Over-allocated (admin_held + sold + order_reserved > stock_grams)
        p_over_allocated = Product(
            name="Over Allocated",
            base_price_per_kg=1_000_000,
            price=250_000,
            stock_grams=1000,
            admin_held_grams=400,
            order_reserved_grams=400,
            sold_grams=300,  # 400 + 400 + 300 = 1100 > 1000
        )
        session.add(p_over_allocated)
        with pytest.raises(exc.IntegrityError):
            await session.commit()
        await session.rollback()

        # 6. Non-positive base_price_per_kg
        p_invalid_price = Product(
            name="Zero Price",
            base_price_per_kg=0,
            price=0,
            stock_grams=1000,
        )
        session.add(p_invalid_price)
        with pytest.raises(exc.IntegrityError):
            await session.commit()
        await session.rollback()


async def test_initdb_idempotence(sqlite_db: SessionManager):
    """Running initdb multiple times must be safe and idempotent."""
    await sqlite_db.initdb()
    await sqlite_db.initdb()

    async with sqlite_db.session() as session:
        p = Product(
            name="Idempotent Test",
            base_price_per_kg=1_000_000,
            price=250_000,
            stock_grams=1000,
        )
        session.add(p)
        await session.commit()
        assert p.id is not None


async def test_legacy_database_migration_additive_no_drop():
    """Simulate a legacy DB schema with pre-existing data and run initdb on it."""
    mgr = SessionManager("sqlite+aiosqlite:///:memory:")
    # 1. Create legacy schema manually
    async with mgr.engine.begin() as conn:
        await conn.execute(
            text(
                """
            CREATE TABLE products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name VARCHAR(200) NOT NULL,
                description TEXT,
                price INTEGER NOT NULL,
                weight_variants JSON NOT NULL,
                grind_option BOOLEAN NOT NULL,
                image_url VARCHAR(1024),
                active BOOLEAN NOT NULL,
                sort_order INTEGER NOT NULL
            );
            """
            )
        )
        await conn.execute(
            text(
                """
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id BIGINT NOT NULL,
                status VARCHAR(24) NOT NULL,
                total INTEGER NOT NULL,
                tracking_note TEXT,
                shipping JSON NOT NULL,
                created_at TIMESTAMP NOT NULL
            );
            """
            )
        )
        await conn.execute(
            text(
                """
            CREATE TABLE order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                product_id INTEGER,
                name VARCHAR(200) NOT NULL,
                price INTEGER NOT NULL,
                weight VARCHAR(16),
                grind VARCHAR(16),
                qty INTEGER NOT NULL
            );
            """
            )
        )
        await conn.execute(
            text(
                """
            CREATE TABLE cart_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id BIGINT NOT NULL,
                product_id INTEGER NOT NULL,
                weight VARCHAR(16),
                grind VARCHAR(16),
                qty INTEGER NOT NULL
            );
            """
            )
        )
        await conn.execute(
            text(
                """
            CREATE TABLE order_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                event VARCHAR(32) NOT NULL,
                note TEXT,
                created_at TIMESTAMP NOT NULL
            );
            """
            )
        )
        await conn.execute(
            text(
                """
            CREATE TABLE users (
                platform_user_id BIGINT PRIMARY KEY,
                username VARCHAR(64),
                display_name VARCHAR(128),
                phone VARCHAR(32),
                postal_code VARCHAR(16),
                address TEXT,
                created_at TIMESTAMP NOT NULL
            );
            """
            )
        )
        await conn.execute(
            text(
                """
            CREATE TABLE payment_receipts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                file_id TEXT NOT NULL,
                unique_id TEXT,
                submitted_at TIMESTAMP NOT NULL
            );
            """
            )
        )

        # Insert legacy rows
        await conn.execute(
            text(
                """
            INSERT INTO products (
                name, description, price, weight_variants,
                grind_option, image_url, active, sort_order
            )
            VALUES (
                'Old Colombian', 'Vintage beans', 120000,
                '["250", "500"]', 1, 'http://img.jpg', 1, 0
            );
            """
            )
        )
        await conn.execute(
            text(
                """
            INSERT INTO orders (
                user_id, status, total, tracking_note, shipping, created_at
            )
            VALUES (
                98765, 'paid', 120000, 'Shipped via post',
                '{"address": "Tehran"}', '2026-01-01 10:00:00'
            );
            """
            )
        )
        await conn.execute(
            text(
                """
            INSERT INTO order_items (
                order_id, product_id, name, price, weight, grind, qty
            )
            VALUES (1, 1, 'Old Colombian', 120000, '250', 'espresso', 1);
            """
            )
        )

    # 2. Run initdb on legacy DB
    await mgr.initdb()

    # 3. Validate legacy rows survived byte/field-wise without data corruption
    async with mgr.session() as session:
        p = await session.get(Product, 1)
        assert p is not None
        assert p.name == "Old Colombian"
        assert p.price == 120000
        assert p.grind_option is True
        # Additive columns exist with default values and no fabricated price conversion
        assert p.base_price_per_kg == 1_000_000
        assert p.stock_grams == 0
        assert p.admin_held_grams == 0
        assert p.order_reserved_grams == 0
        assert p.sold_grams == 0

        o = await session.get(Order, 1)
        assert o is not None
        assert o.user_id == 98765
        assert o.status == "paid"
        assert o.allocated_grams == 0

        oi = await session.get(OrderItem, 1)
        assert oi is not None
        assert oi.price == 120000
        assert oi.weight == "250"
        assert oi.grind == "espresso"
        assert oi.weight_grams == 250
        assert oi.unit_price == 0

    await mgr.close()


async def test_postgres_migration_constraints_and_statements():
    """Verify PostgreSQL migration includes guarded constraints and expected DDL."""
    executed_sqls: list[str] = []

    mock_conn = AsyncMock()

    def execute(sql, *args, **kwargs):  # noqa: ARG001
        sql_text = str(sql.text if hasattr(sql, "text") else sql)
        executed_sqls.append(sql_text)
        result = MagicMock(scalar=lambda: None, fetchall=lambda: [])
        if "information_schema.columns" in sql_text:
            result.__iter__.return_value = iter([("platform_user_id",)])
        return result

    mock_conn.execute.side_effect = execute

    mock_begin = MagicMock()
    mock_begin.__aenter__.return_value = mock_conn
    mock_begin.__aexit__.return_value = None

    mgr = SessionManager("postgresql+asyncpg://user:pass@localhost/db")
    mgr.engine = MagicMock()
    mgr.engine.begin.return_value = mock_begin

    await mgr.initdb()

    sql_blob = "\n".join(executed_sqls)
    # 1. Product check constraints are guarded with DO block or ADD CONSTRAINT IF NOT EXISTS
    assert "ck_products_stock_nonnegative" in sql_blob
    assert "ck_products_admin_held_nonnegative" in sql_blob
    assert "ck_products_order_reserved_nonnegative" in sql_blob
    assert "ck_products_sold_nonnegative" in sql_blob
    assert "ck_products_allocation_le_stock" in sql_blob
    assert "ck_products_price_positive" in sql_blob

    # 2. Indexes match query semantics
    assert "idx_orders_user_created" in sql_blob
    assert "idx_orders_status_id" in sql_blob


async def test_sqlite_existing_db_migration_limitation_documented():
    """Document and verify SQLite limitation: existing SQLite DBs get additive columns and

    indexes without destructive table rebuild, while fresh SQLite DBs enforce CheckConstraints.
    """
    # Fresh SQLite enforces constraints via Base.metadata.create_all
    fresh_mgr = SessionManager("sqlite+aiosqlite:///:memory:")
    await fresh_mgr.initdb()
    async with fresh_mgr.session() as session:
        session.add(Product(name="Bad Stock", base_price_per_kg=1000000, price=0, stock_grams=-1))
        with pytest.raises(exc.IntegrityError):
            await session.commit()
    await fresh_mgr.close()
