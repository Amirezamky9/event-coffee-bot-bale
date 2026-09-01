"""Bot entry point: build Dispatcher, wire routers + storage, start polling & health."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy import text

from app.config import Settings, get_settings
from app.db.engine import SessionManager
from app.handlers import customer, errors, manager
from app.health import (
    HealthServer,
    HeartbeatCollector,
    TelegramCallMiddleware,
    UpdateHeartbeatMiddleware,
)
from app.logging_setup import setup_logging

logger = logging.getLogger("app.bot")

BALE_API_SERVER = TelegramAPIServer.from_base("https://tapi.bale.ai")


def build_bot(token: str) -> Bot:
    """Construct an aiogram Bot configured to talk to the Bale Bot API endpoint."""
    session = AiohttpSession(api=BALE_API_SERVER)
    return Bot(
        token=token,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def build_dispatcher(
    db: SessionManager,
    heartbeat_collector: HeartbeatCollector | None = None,
) -> Dispatcher:
    """Construct the dispatcher with all routers and DB/collector in workflow_data.

    Passing ``db`` and ``heartbeat_collector`` as keywords registers them in
    ``Dispatcher.workflow_data``, which aiogram injects into handler signatures.
    """
    dp = Dispatcher(storage=MemoryStorage())
    dp["db"] = db
    if heartbeat_collector is not None:
        dp["heartbeat_collector"] = heartbeat_collector
        dp.update.outer_middleware(UpdateHeartbeatMiddleware(heartbeat_collector))

    dp.include_router(customer.router)
    dp.include_router(manager.router)
    dp.include_router(errors.router)
    return dp


async def _run_db_probe_loop(
    db: SessionManager,
    collector: HeartbeatCollector,
    interval_seconds: float = 15.0,
) -> None:
    """Background periodic probe for DB readiness without interfering with transactions."""
    while True:
        try:
            async with db.session() as session:
                await session.execute(text("SELECT 1"))
            collector.record_db_probe(healthy=True)
        except asyncio.CancelledError:
            break
        except Exception:
            logger.warning("DB health probe failed", exc_info=True)
            collector.record_db_probe(healthy=False)

        try:
            await asyncio.sleep(interval_seconds)
        except asyncio.CancelledError:
            break


async def _start_bot_and_health(settings: Settings) -> None:
    collector = HeartbeatCollector()

    bot = build_bot(settings.bale_bot_token)
    bot.session.middleware(TelegramCallMiddleware(collector))

    db = SessionManager(settings.database_url)
    await db.initdb()
    # Initial immediate DB probe
    try:
        async with db.session() as session:
            await session.execute(text("SELECT 1"))
        collector.record_db_probe(healthy=True)
    except Exception:
        collector.record_db_probe(healthy=False)

    dp = build_dispatcher(db, heartbeat_collector=collector)

    health_server: HealthServer | None = None
    probe_task: asyncio.Task[None] | None = None

    if settings.health_probe_enabled:
        health_server = HealthServer(
            host=settings.health_host,
            port=settings.health_port,
            collector=collector,
        )
        await health_server.start()
        probe_task = asyncio.create_task(_run_db_probe_loop(db, collector))

    logger.info("Starting Bale Bot polling...")
    try:
        await dp.start_polling(bot)
    finally:
        if probe_task:
            probe_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await probe_task
        if health_server:
            await health_server.stop()
        await db.close()
        await bot.session.close()


async def _start_polling() -> None:
    settings = get_settings()
    setup_logging()
    if not settings.bale_bot_token:
        raise SystemExit("BALE_BOT_TOKEN is not set")
    await _start_bot_and_health(settings)


def main() -> None:
    asyncio.run(_start_polling())


if __name__ == "__main__":
    main()
