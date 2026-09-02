"""Unit and integration tests for database engine and session manager."""

import pytest
from sqlalchemy import text
from sqlalchemy.pool import StaticPool

from app.db.engine import (
    SessionManager,
    build_engine,
    validate_user_identity_columns,
)


def test_user_identity_schema_requires_one_platform_column() -> None:
    validate_user_identity_columns({"platform_user_id"})


def test_user_identity_schema_rejects_legacy_or_ambiguous_columns() -> None:
    with pytest.raises(RuntimeError, match="platform_user_id"):
        validate_user_identity_columns({"tg_id"})
    with pytest.raises(RuntimeError, match="ambiguous"):
        validate_user_identity_columns({"tg_id", "platform_user_id"})
    with pytest.raises(RuntimeError, match="missing"):
        validate_user_identity_columns(set())


@pytest.mark.asyncio
async def test_existing_sqlite_schema_with_legacy_identity_fails_closed() -> None:
    manager = SessionManager("sqlite+aiosqlite:///:memory:")
    async with manager.engine.begin() as conn:
        await conn.exec_driver_sql("CREATE TABLE users (tg_id INTEGER PRIMARY KEY)")
    with pytest.raises(RuntimeError, match="platform_user_id"):
        await manager.initdb()
    await manager.close()


@pytest.mark.asyncio
async def test_existing_sqlite_schema_with_platform_identity_is_supported() -> None:
    manager = SessionManager("sqlite+aiosqlite:///:memory:")
    await manager.initdb()
    async with manager.session() as session:
        result = await session.execute(text("PRAGMA table_info(users)"))
        columns = {row[1] for row in result}
    assert "platform_user_id" in columns
    assert "tg_id" not in columns
    await manager.close()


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
