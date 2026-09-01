"""Tests for Increment 1: App Heartbeat Collector & Internal Health Server."""

from __future__ import annotations

import asyncio
import json
import urllib.request
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.health import (
    DEFAULT_DB_PROBE_MAX_AGE,
    DEFAULT_TELEGRAM_CALL_MAX_AGE,
    HealthServer,
    HeartbeatCollector,
    TelegramCallMiddleware,
    UpdateHeartbeatMiddleware,
    sanitize_error_fingerprint,
)


def test_sanitize_error_fingerprint_scrubs_all_pii() -> None:
    """Ensure error fingerprinting only retains safe class/type names, never messages/PII."""
    exc1 = ValueError("Customer phone 09121234567 placed order #999")
    assert sanitize_error_fingerprint(exc1) == "ValueError"

    class CustomPaymentError(Exception):
        pass

    exc2 = CustomPaymentError("Card 6037-9918-1234-5678 failed")
    assert sanitize_error_fingerprint(exc2) == "CustomPaymentError"

    assert sanitize_error_fingerprint("non-exception-string") == "str"


def test_heartbeat_collector_records_metrics_without_pii() -> None:
    """Ensure collector tracks operational timestamps and error counts with zero PII."""
    fixed_start = datetime(2026, 9, 1, 12, 0, 0, tzinfo=UTC)
    collector = HeartbeatCollector(started_at=fixed_start)

    data = collector.get_heartbeat_data()
    assert data["started_at"] == "2026-09-01T12:00:00+00:00"
    assert data["last_successful_telegram_call_at"] is None
    assert data["last_update_processed_at"] is None
    assert data["handler_error_counters"] == {}
    assert data["last_db_probe_at"] is None
    assert data["db_healthy"] is False
    assert data["healthy"] is False  # No DB probe or calls yet

    # Record telegram call
    t_call = datetime(2026, 9, 1, 12, 2, 30, tzinfo=UTC)
    collector.record_telegram_call(timestamp=t_call)
    # Record update
    t_upd = datetime(2026, 9, 1, 12, 2, 45, tzinfo=UTC)
    collector.record_update(timestamp=t_upd)
    # Record DB probe
    t_db = datetime(2026, 9, 1, 12, 3, 0, tzinfo=UTC)
    collector.record_db_probe(healthy=True, timestamp=t_db)
    # Record error with PII in message
    collector.record_error(RuntimeError("Secret token 123456:ABC-DEF failed"))

    data = collector.get_heartbeat_data(now=t_db)
    assert data["last_successful_telegram_call_at"] == "2026-09-01T12:02:30+00:00"
    assert data["last_update_processed_at"] == "2026-09-01T12:02:45+00:00"
    assert data["last_db_probe_at"] == "2026-09-01T12:03:00+00:00"
    assert data["db_healthy"] is True
    assert data["handler_error_counters"] == {"RuntimeError": 1}
    # Fresh timestamps within tolerance
    now = datetime(2026, 9, 1, 12, 3, 10, tzinfo=UTC)
    assert collector.is_healthy(now=now) is True

    # Assert no secret or PII appears anywhere in the serialized payload
    dumped = json.dumps(data)
    assert "123456" not in dumped
    assert "Secret" not in dumped


def test_heartbeat_collector_freshness_rules() -> None:
    """Test deterministic freshness evaluation for DB probe and Telegram operational calls."""
    start_time = datetime(2026, 9, 1, 10, 0, 0, tzinfo=UTC)
    collector = HeartbeatCollector(started_at=start_time)

    # 1. Fresh startup before any probes/calls: unhealthy (no DB probe yet)
    t0 = start_time + timedelta(seconds=5)
    assert collector.is_healthy(now=t0) is False

    # 2. DB probe healthy and recent, but no Telegram call yet within startup grace period
    t1 = start_time + timedelta(seconds=10)
    collector.record_db_probe(healthy=True, timestamp=t1)
    # Startup grace period (before telegram_call_max_age): DB probe alone is enough for liveness
    assert collector.is_healthy(now=t1) is True

    # 3. Beyond telegram_call_max_age since startup with NO successful Telegram call -> degraded
    t2 = start_time + timedelta(seconds=DEFAULT_TELEGRAM_CALL_MAX_AGE + 5)
    collector.record_db_probe(healthy=True, timestamp=t2)
    assert collector.is_healthy(now=t2) is False

    # 4. Once Telegram call is recorded recently -> healthy
    collector.record_telegram_call(timestamp=t2)
    assert collector.is_healthy(now=t2) is True

    # 5. Stale DB probe (> DEFAULT_DB_PROBE_MAX_AGE) -> degraded (503)
    t3 = t2 + timedelta(seconds=DEFAULT_DB_PROBE_MAX_AGE + 5)
    # DB probe is stale (at t2), Telegram call recorded at t3
    collector.record_telegram_call(timestamp=t3)
    assert collector.is_healthy(now=t3) is False

    # 6. DB probe unhealthy even if recent -> degraded
    collector.record_db_probe(healthy=False, timestamp=t3)
    assert collector.is_healthy(now=t3) is False

    # 7. Stale Telegram call (> DEFAULT_TELEGRAM_CALL_MAX_AGE) with fresh DB probe -> degraded
    collector.record_db_probe(healthy=True, timestamp=t3)
    t4 = t3 + timedelta(seconds=DEFAULT_TELEGRAM_CALL_MAX_AGE + 5)
    collector.record_db_probe(healthy=True, timestamp=t4)
    # last_successful_telegram_call_at is at t3, which is now stale
    assert collector.is_healthy(now=t4) is False

    # 8. If updates never observed, bot remains healthy when DB + telegram are fresh (idle bot)
    collector.record_telegram_call(timestamp=t4)
    assert collector.is_healthy(now=t4) is True

    # 9. Past updates do not require continuous traffic: bot remains healthy during idle periods


@pytest.mark.asyncio
async def test_update_middleware_does_not_advance_on_handler_exception() -> None:
    """Regression test: UpdateHeartbeatMiddleware only records after handler succeeds."""
    collector = HeartbeatCollector()
    upd_mw = UpdateHeartbeatMiddleware(collector)

    mock_event = MagicMock()
    data: dict[str, object] = {}

    # Handler raises exception
    failing_handler = AsyncMock(side_effect=RuntimeError("Handler crashed"))

    with pytest.raises(RuntimeError, match="Handler crashed"):
        await upd_mw(failing_handler, mock_event, data)

    # Crucial assertion: timestamp must NOT be advanced if handler raised
    assert collector.last_update_processed_at is None

    # Handler succeeds
    success_handler = AsyncMock(return_value="ok")
    result = await upd_mw(success_handler, mock_event, data)
    assert result == "ok"
    assert collector.last_update_processed_at is not None


@pytest.mark.asyncio
async def test_middlewares_record_metrics_without_side_effects() -> None:
    """Test aiogram request and update middlewares record timestamps without mutating execution."""
    collector = HeartbeatCollector()

    # Request middleware test
    req_mw = TelegramCallMiddleware(collector)
    mock_make_request = AsyncMock(return_value="response_ok")
    mock_bot = MagicMock()
    mock_method = MagicMock()

    result = await req_mw(mock_make_request, mock_bot, mock_method)
    assert result == "response_ok"
    assert collector.last_successful_telegram_call_at is not None


@pytest.mark.asyncio
async def test_health_server_http_endpoints() -> None:
    """Test stdlib async health server responds to /health (200/503) and /heartbeat (JSON)."""
    collector = HeartbeatCollector(started_at=datetime(2026, 9, 1, 10, 0, 0, tzinfo=UTC))
    server = HealthServer(host="127.0.0.1", port=0, collector=collector)
    await server.start()
    port = server.port
    assert port > 0

    loop = asyncio.get_running_loop()

    def fetch(path: str) -> tuple[int, bytes]:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    try:
        # Initial status is degraded (503)
        code_health, body_health = await loop.run_in_executor(None, fetch, "/health")
        assert code_health == 503
        assert b"Service Degraded" in body_health

        # Heartbeat returns 200 with JSON even when degraded
        code_hb, body_hb = await loop.run_in_executor(None, fetch, "/heartbeat")
        assert code_hb == 200
        payload = json.loads(body_hb.decode())
        assert payload["healthy"] is False
        assert payload["started_at"] == "2026-09-01T10:00:00+00:00"

        # Mark DB probe and Telegram call as fresh
        collector.record_db_probe(healthy=True)
        collector.record_telegram_call()

        code_ok, body_ok = await loop.run_in_executor(None, fetch, "/health")
        assert code_ok == 200
        assert b"OK" in body_ok

        # 404 for unknown path
        code_404, _ = await loop.run_in_executor(None, fetch, "/unknown")
        assert code_404 == 404
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_error_handler_records_fingerprint_in_collector() -> None:
    """Test handle_error records the exception class fingerprint into the injected collector."""
    collector = HeartbeatCollector(started_at=datetime(2026, 9, 1, 10, 0, 0, tzinfo=UTC))
    mock_update = MagicMock()
    mock_update.update_id = 1234
    mock_update.message = None
    mock_update.callback_query = None

    event = MagicMock()
    event.exception = ZeroDivisionError("division by zero in order calculation 999")
    event.update = mock_update
    event.bot = None

    from app.handlers.errors import handle_error

    await handle_error(event, heartbeat_collector=collector)

    data = collector.get_heartbeat_data()
    assert data["handler_error_counters"] == {"ZeroDivisionError": 1}
    assert "999" not in json.dumps(data)
