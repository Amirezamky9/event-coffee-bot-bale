"""Shared pytest fixtures."""

from collections.abc import AsyncGenerator

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import SessionManager


@pytest_asyncio.fixture
async def in_memory_db() -> AsyncGenerator[SessionManager, None]:
    manager = SessionManager("sqlite+aiosqlite:///:memory:")
    await manager.initdb()
    yield manager
    await manager.close()


@pytest_asyncio.fixture
async def db_session(in_memory_db: SessionManager) -> AsyncGenerator[AsyncSession, None]:
    async with in_memory_db.session() as session:
        yield session
