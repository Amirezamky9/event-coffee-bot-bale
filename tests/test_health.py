"""Unit and integration tests for health monitoring server and probe."""

import asyncio
from datetime import UTC, datetime, timedelta

import aiohttp
import pytest

from app.health import HealthServer, HeartbeatCollector
from app.health_probe import main as probe_main


def test_heartbeat_collector_health_logic() -> None:
    now = datetime.now(UTC)
    collector = HeartbeatCollector(started_at=now)

    # Initially false because DB probe hasn't run
    assert collector.is_healthy(now=now) is False

    # DB probe passes -> healthy within grace period
    collector.record_db_probe(healthy=True, timestamp=now)
    assert collector.is_healthy(now=now) is True

    # Stale DB probe (> 60s) -> unhealthy
    assert collector.is_healthy(now=now + timedelta(seconds=65)) is False

    # Fresh DB probe, but past telegram call grace period (> 120s) without call -> unhealthy
    collector.record_db_probe(healthy=True, timestamp=now + timedelta(seconds=130))
    assert collector.is_healthy(now=now + timedelta(seconds=130)) is False

    # With fresh Bale call -> healthy
    collector.record_telegram_call(timestamp=now + timedelta(seconds=130))
    assert collector.is_healthy(now=now + timedelta(seconds=130)) is True


def test_heartbeat_data_sanitization() -> None:
    collector = HeartbeatCollector()
    collector.record_error(ValueError("Sensitive DB query string"))
    data = collector.get_heartbeat_data()

    assert "ValueError" in data["handler_error_counters"]
    assert "Sensitive DB query string" not in str(data)


@pytest.mark.asyncio
async def test_health_server_endpoints() -> None:
    now = datetime.now(UTC)
    collector = HeartbeatCollector(started_at=now)
    collector.record_db_probe(healthy=True, timestamp=now)
    collector.record_telegram_call(timestamp=now)

    server = HealthServer("127.0.0.1", 0, collector)
    await server.start()
    port = server.port

    async with aiohttp.ClientSession() as session:
        # 1. /health 200 OK
        async with session.get(f"http://127.0.0.1:{port}/health") as resp:
            assert resp.status == 200
            text = await resp.text()
            assert text.strip() == "OK"

        # 2. /heartbeat 200 JSON
        async with session.get(f"http://127.0.0.1:{port}/heartbeat") as resp:
            assert resp.status == 200
            data = await resp.json()
            assert data["healthy"] is True
            assert data["db_healthy"] is True

        # 3. Degraded /health 503
        collector.record_db_probe(healthy=False, timestamp=now)
        async with session.get(f"http://127.0.0.1:{port}/health") as resp:
            assert resp.status == 503

        # 4. Unknown route 404
        async with session.get(f"http://127.0.0.1:{port}/unknown") as resp:
            assert resp.status == 404

    await server.stop()


@pytest.mark.asyncio
async def test_health_probe_cli() -> None:
    now = datetime.now(UTC)
    collector = HeartbeatCollector(started_at=now)
    collector.record_db_probe(healthy=True, timestamp=now)
    collector.record_telegram_call(timestamp=now)

    server = HealthServer("127.0.0.1", 0, collector)
    await server.start()
    port = server.port

    loop = asyncio.get_running_loop()

    # Healthy server returns exit code 0
    code = await loop.run_in_executor(
        None, probe_main, ["--host=127.0.0.1", f"--port={port}", "--timeout=1.0"]
    )
    assert code == 0

    # Unhealthy server returns exit code 1
    collector.record_db_probe(healthy=False, timestamp=now)
    code = await loop.run_in_executor(
        None, probe_main, ["--host=127.0.0.1", f"--port={port}", "--timeout=1.0"]
    )
    assert code == 1

    # Stopped / unreachable server returns exit code 1
    await server.stop()
    code = await loop.run_in_executor(
        None, probe_main, ["--host=127.0.0.1", f"--port={port}", "--timeout=1.0"]
    )
    assert code == 1
