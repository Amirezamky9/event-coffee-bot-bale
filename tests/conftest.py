"""Shared async fixtures: an in-memory SQLite SessionManager + a seeded shop."""

from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import SessionManager
from app.services import products


@pytest_asyncio.fixture
async def db_session(db: SessionManager) -> AsyncSession:
    """Open a session for model-level tests."""
    async with db.session() as session:
        yield session


@pytest_asyncio.fixture
async def in_memory_db() -> SessionManager:
    """Compatibility alias for the original baseline fixture."""
    manager = SessionManager("sqlite+aiosqlite:///:memory:")
    await manager.initdb()
    yield manager
    await manager.close()


@pytest.fixture
async def db():
    """Fresh in-memory SQLite manager with the schema created."""
    mgr = SessionManager("sqlite+aiosqlite:///:memory:")
    await mgr.initdb()
    yield mgr
    await mgr.close()


@pytest.fixture
async def seeded(db):
    """db + two active products and one inactive product."""
    async with db.session() as session:
        await products.create(
            session,
            name="Espresso",
            description="ترکیب اسپرسو",
            base_price_per_kg=600_000,
            price=150_000,
            stock_grams=10_000,
            weights=[250, 500],
            grind=True,
            image_url=None,
        )
        await products.create(
            session,
            name="Arabica",
            description="عربیکا",
            base_price_per_kg=220_000,
            price=220_000,
            stock_grams=10_000,
            weights=[1000],
            grind=False,
            image_url="AgACphoto-fileid",
        )
        hidden = await products.create(
            session,
            name="Decaf",
            description="بدون کافئین",
            base_price_per_kg=720_000,
            price=180_000,
            stock_grams=10_000,
            weights=[250],
            grind=True,
            image_url=None,
        )
        await products.set_active(session, hidden.id, False)
    return db
