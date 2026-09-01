"""Unit and integration tests for database engine and session manager."""

import pytest
from sqlalchemy import text
from sqlalchemy.pool import StaticPool

from app.db.engine import SessionManager, build_engine


def test_build_engine_sqlite_memory() -> None:
    engine = build_engine("sqlite+aiosqlite:///:memory:")
    assert engine.pool.__class__ is StaticPool


def test_build_engine_postgres() -> None:
    engine = build_engine("postgresql+asyncpg://postgres:postgres@localhost/db")
    assert engine.url.drivername == "postgresql+asyncpg"


@pytest.mark.asyncio
async def test_session_manager_initdb_and_session() -> None:
    manager = SessionManager("sqlite+aiosqlite:///:memory:")
    await manager.initdb()

    async with manager.session() as session:
        result = await session.execute(text("SELECT 1"))
        assert result.scalar() == 1

    # Verify idempotent initdb call
    await manager.initdb()
    await manager.close()
