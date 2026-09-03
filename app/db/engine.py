"""SQLAlchemy 2 async core: engine factory and session manager."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


def build_engine(database_url: str) -> AsyncEngine:
    """Async engine. Postgres gets pool tuning; in-memory SQLite needs
    StaticPool so every session shares one connection (and thus one DB)."""
    kwargs: dict[str, object] = {}
    if database_url.startswith("postgresql"):
        kwargs.update(pool_pre_ping=True, pool_size=5, max_overflow=10)
    elif ":memory:" in database_url:
        kwargs.update(poolclass=StaticPool)
    return create_async_engine(database_url, **kwargs)


def validate_user_identity_columns(columns: set[str]) -> None:
    """Reject schemas that cannot safely identify users by platform ID."""
    has_platform = "platform_user_id" in columns
    has_legacy = "tg_id" in columns
    if has_platform and has_legacy:
        raise RuntimeError("ambiguous users identity columns: tg_id and platform_user_id")
    if has_platform:
        return
    if has_legacy:
        raise RuntimeError("legacy users identity column tg_id; expected platform_user_id")
    raise RuntimeError("missing users identity column platform_user_id")


class SessionManager:
    """Owns one engine per database URL; `session()` yields AsyncSessions."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self.engine = build_engine(database_url)
        self._factory = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

    def session(self) -> AbstractAsyncContextManager[AsyncSession]:
        return self._factory()

    async def initdb(self) -> None:
        """Create tables if missing (dev/CI) and apply idempotent migrations.

        ``create_all`` never alters existing tables, so additive migrations
        for live Postgres / existing SQLite DBs run here as guarded raw SQL.
        """
        from app.db import models  # noqa: PLC0415 - registers mapped classes

        assert models is not None
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            if self.database_url.startswith("postgresql"):
                result = await conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'users'"
                    )
                )
                validate_user_identity_columns({row[0] for row in result})
            else:
                result = await conn.execute(text("PRAGMA table_info(users)"))
                validate_user_identity_columns({row[1] for row in result})
            if self.database_url.startswith("postgresql"):
                # C2: receipts are multi-row now — drop the one-receipt-per-order
                # unique constraint on the live DB (fresh DBs get it from the
                # model, which has no unique on order_id). Kept idempotent by
                # checking the constraint name first.
                row = await conn.execute(
                    text(
                        "SELECT 1 FROM pg_constraint WHERE conname = "
                        "'payment_receipts_order_id_key'"
                    )
                )
                if row.scalar() is not None:
                    await conn.execute(
                        text(
                            "ALTER TABLE payment_receipts "
                            "DROP CONSTRAINT payment_receipts_order_id_key"
                        )
                    )

                # Additive non-destructive schema migrations for Postgres
                ddl_statements = [
                    "ALTER TABLE products ADD COLUMN IF NOT EXISTS "
                    "base_price_per_kg INTEGER DEFAULT 1000000",
                    "ALTER TABLE products ADD COLUMN IF NOT EXISTS "
                    "is_canonical BOOLEAN DEFAULT TRUE",
                    "ALTER TABLE products ADD COLUMN IF NOT EXISTS stock_grams INTEGER DEFAULT 0",
                    "ALTER TABLE products ADD COLUMN IF NOT EXISTS "
                    "admin_held_grams INTEGER DEFAULT 0",
                    "ALTER TABLE products ADD COLUMN IF NOT EXISTS "
                    "order_reserved_grams INTEGER DEFAULT 0",
                    "ALTER TABLE products ADD COLUMN IF NOT EXISTS sold_grams INTEGER DEFAULT 0",
                    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS allocated_grams INTEGER DEFAULT 0",
                    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS "
                    "payment_method VARCHAR(24) DEFAULT 'c2c'",
                    (
                        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS "
                        "bale_transaction_id VARCHAR(128)"
                    ),  # noqa: E501
                    (
                        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS "
                        "bale_invoice_payload VARCHAR(128)"
                    ),  # noqa: E501
                    "ALTER TABLE cart_items ADD COLUMN IF NOT EXISTS "
                    "weight_grams INTEGER DEFAULT 250",
                    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS "
                    "weight_grams INTEGER DEFAULT 250",
                    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS unit_price INTEGER DEFAULT 0",
                    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS "
                    "allocated_grams INTEGER DEFAULT 0",
                    "ALTER TABLE order_events ADD COLUMN IF NOT EXISTS "
                    "actor_type VARCHAR(16) DEFAULT 'customer'",
                    "ALTER TABLE order_events ADD COLUMN IF NOT EXISTS actor_id BIGINT DEFAULT 0",
                    "ALTER TABLE order_events ADD COLUMN IF NOT EXISTS "
                    "delta_grams INTEGER DEFAULT 0",
                    "ALTER TABLE admin_receipt_deliveries ADD COLUMN IF NOT EXISTS "
                    "synced_at TIMESTAMP WITH TIME ZONE",
                    "ALTER TABLE admin_receipt_deliveries ADD COLUMN IF NOT EXISTS "
                    "sync_status VARCHAR(24)",
                    "ALTER TABLE admin_receipt_deliveries ADD COLUMN IF NOT EXISTS "
                    "final_actor_id BIGINT",
                    "ALTER TABLE admin_receipt_deliveries ADD COLUMN IF NOT EXISTS "
                    "final_status VARCHAR(24)",
                    "ALTER TABLE products ADD COLUMN IF NOT EXISTS "
                    "package_markups JSON DEFAULT '{}'::json",
                    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS "
                    "markup_percent INTEGER DEFAULT 0",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS first_name VARCHAR(64)",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_name VARCHAR(64)",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS rejection_count INTEGER DEFAULT 0",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_blocked BOOLEAN DEFAULT FALSE",
                    "CREATE INDEX IF NOT EXISTS idx_orders_user_created "
                    "ON orders (user_id, id DESC)",
                    "CREATE INDEX IF NOT EXISTS idx_orders_status_id ON orders (status, id DESC)",
                    "CREATE INDEX IF NOT EXISTS idx_order_items_order_id ON order_items (order_id)",
                    "CREATE INDEX IF NOT EXISTS idx_order_events_order_id "
                    "ON order_events (order_id, id ASC)",
                    "CREATE INDEX IF NOT EXISTS idx_payment_receipts_order_id "
                    "ON payment_receipts (order_id)",
                    "CREATE INDEX IF NOT EXISTS idx_admin_receipt_deliveries_order_id "
                    "ON admin_receipt_deliveries (order_id)",
                    "CREATE INDEX IF NOT EXISTS idx_admin_receipt_deliveries_receipt_id "
                    "ON admin_receipt_deliveries (receipt_id)",
                    "CREATE INDEX IF NOT EXISTS idx_users_phone ON users (phone)",
                    "CREATE INDEX IF NOT EXISTS idx_users_username ON users (username)",
                    "CREATE INDEX IF NOT EXISTS idx_admin_audit_events_admin_id "
                    "ON admin_audit_events (admin_id)",
                    "CREATE INDEX IF NOT EXISTS idx_admin_audit_events_action "
                    "ON admin_audit_events (action)",
                ]
                for stmt in ddl_statements:
                    await conn.execute(text(stmt))

                # Guarded CheckConstraints for existing PostgreSQL databases
                # ponytail: NOT VALID allows safe additive constraint without locking legacy DB
                constraints = [
                    (
                        "ck_products_stock_nonnegative",
                        "ALTER TABLE products ADD CONSTRAINT ck_products_stock_nonnegative "
                        "CHECK (stock_grams >= 0) NOT VALID",
                    ),
                    (
                        "ck_products_admin_held_nonnegative",
                        "ALTER TABLE products ADD CONSTRAINT ck_products_admin_held_nonnegative "
                        "CHECK (admin_held_grams >= 0) NOT VALID",
                    ),
                    (
                        "ck_products_order_reserved_nonnegative",
                        "ALTER TABLE products ADD CONSTRAINT "
                        "ck_products_order_reserved_nonnegative "
                        "CHECK (order_reserved_grams >= 0) NOT VALID",
                    ),
                    (
                        "ck_products_sold_nonnegative",
                        "ALTER TABLE products ADD CONSTRAINT ck_products_sold_nonnegative "
                        "CHECK (sold_grams >= 0) NOT VALID",
                    ),
                    (
                        "ck_products_allocation_le_stock",
                        "ALTER TABLE products ADD CONSTRAINT ck_products_allocation_le_stock "
                        "CHECK (admin_held_grams + sold_grams + order_reserved_grams "
                        "<= stock_grams) NOT VALID",
                    ),
                    (
                        "ck_products_price_positive",
                        "ALTER TABLE products ADD CONSTRAINT ck_products_price_positive "
                        "CHECK (base_price_per_kg > 0) NOT VALID",
                    ),
                ]
                for conname, ddl in constraints:
                    check_row = await conn.execute(
                        text(f"SELECT 1 FROM pg_constraint WHERE conname = '{conname}'")
                    )
                    if check_row.scalar() is None:
                        await conn.execute(text(ddl))
            else:
                # Additive migrations for existing SQLite instances
                # PRAGMA table_info is standard in SQLite for guarded column addition
                table_columns: dict[str, list[tuple[str, str]]] = {
                    "products": [
                        ("base_price_per_kg", "INTEGER DEFAULT 1000000"),
                        ("is_canonical", "BOOLEAN DEFAULT TRUE"),
                        ("stock_grams", "INTEGER DEFAULT 0"),
                        ("admin_held_grams", "INTEGER DEFAULT 0"),
                        ("order_reserved_grams", "INTEGER DEFAULT 0"),
                        ("sold_grams", "INTEGER DEFAULT 0"),
                        ("package_markups", "JSON DEFAULT '{}'"),
                    ],
                    "orders": [
                        ("allocated_grams", "INTEGER DEFAULT 0"),
                        ("payment_method", "VARCHAR(24) DEFAULT 'c2c'"),
                        ("bale_transaction_id", "VARCHAR(128)"),
                        ("bale_invoice_payload", "VARCHAR(128)"),
                    ],
                    "cart_items": [
                        ("weight_grams", "INTEGER DEFAULT 250"),
                    ],
                    "order_items": [
                        ("weight_grams", "INTEGER DEFAULT 250"),
                        ("unit_price", "INTEGER DEFAULT 0"),
                        ("markup_percent", "INTEGER DEFAULT 0"),
                        ("allocated_grams", "INTEGER DEFAULT 0"),
                    ],
                    "order_events": [
                        ("actor_type", "VARCHAR(16) DEFAULT 'customer'"),
                        ("actor_id", "BIGINT DEFAULT 0"),
                        ("delta_grams", "INTEGER DEFAULT 0"),
                    ],
                    "admin_receipt_deliveries": [
                        ("synced_at", "TIMESTAMP"),
                        ("sync_status", "VARCHAR(24)"),
                        ("final_actor_id", "BIGINT"),
                        ("final_status", "VARCHAR(24)"),
                    ],
                    "users": [
                        ("first_name", "VARCHAR(64)"),
                        ("last_name", "VARCHAR(64)"),
                        ("rejection_count", "INTEGER DEFAULT 0"),
                        ("is_blocked", "BOOLEAN DEFAULT FALSE"),
                    ],
                }

                for table_name, cols in table_columns.items():
                    res = await conn.execute(text(f"PRAGMA table_info({table_name})"))
                    existing_cols = {row[1] for row in res.fetchall()}
                    for col_name, col_def in cols:
                        if col_name not in existing_cols:
                            await conn.execute(
                                text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")
                            )

                # Create indexes if missing on SQLite
                indexes = [
                    "CREATE INDEX IF NOT EXISTS idx_orders_user_created "
                    "ON orders (user_id, id DESC)",
                    "CREATE INDEX IF NOT EXISTS idx_orders_status_id ON orders (status, id DESC)",
                    "CREATE INDEX IF NOT EXISTS idx_order_items_order_id ON order_items (order_id)",
                    "CREATE INDEX IF NOT EXISTS idx_order_events_order_id "
                    "ON order_events (order_id, id ASC)",
                    "CREATE INDEX IF NOT EXISTS idx_payment_receipts_order_id "
                    "ON payment_receipts (order_id)",
                    "CREATE INDEX IF NOT EXISTS idx_admin_receipt_deliveries_order_id "
                    "ON admin_receipt_deliveries (order_id)",
                    "CREATE INDEX IF NOT EXISTS idx_admin_receipt_deliveries_receipt_id "
                    "ON admin_receipt_deliveries (receipt_id)",
                    "CREATE INDEX IF NOT EXISTS idx_users_phone ON users (phone)",
                    "CREATE INDEX IF NOT EXISTS idx_users_username ON users (username)",
                    "CREATE INDEX IF NOT EXISTS idx_admin_audit_events_admin_id "
                    "ON admin_audit_events (admin_id)",
                    "CREATE INDEX IF NOT EXISTS idx_admin_audit_events_action "
                    "ON admin_audit_events (action)",
                ]
                for idx_sql in indexes:
                    await conn.execute(text(idx_sql))

    async def close(self) -> None:
        await self.engine.dispose()
