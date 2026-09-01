"""Unit and integration tests for Bot factory and dispatcher construction."""

from aiogram import Bot, Dispatcher
from aiogram.enums import ParseMode

from app.bot import build_bot, build_dispatcher
from app.db.engine import SessionManager
from app.health import HeartbeatCollector


def test_build_bot_configuration() -> None:
    bot = build_bot("1275588422:AA_test_token_secret")
    assert isinstance(bot, Bot)
    assert bot.token == "1275588422:AA_test_token_secret"
    assert bot.default is not None
    assert bot.default.parse_mode == ParseMode.HTML

    # Check custom Bale API server endpoint
    session = bot.session
    api_server = getattr(session, "api", None)
    assert api_server is not None
    assert "https://tapi.bale.ai" in api_server.base


def test_build_dispatcher() -> None:
    db = SessionManager("sqlite+aiosqlite:///:memory:")
    collector = HeartbeatCollector()
    dp = build_dispatcher(db, heartbeat_collector=collector)

    assert isinstance(dp, Dispatcher)
    assert dp["db"] is db
    assert dp["heartbeat_collector"] is collector
    # Check that customer, manager, and errors routers are mounted
    router_names = [r.name for r in dp.sub_routers]
    assert "customer_router" in router_names
    assert "manager_router" in router_names
    assert "errors_router" in router_names
