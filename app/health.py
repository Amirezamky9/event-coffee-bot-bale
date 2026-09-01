"""Internal health server and heartbeat collector using Python asyncio stdlib."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from aiogram import Bot
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.dispatcher.middlewares.base import BaseMiddleware
from aiogram.methods.base import TelegramMethod, TelegramType
from aiogram.types import TelegramObject

from app.logging_setup import get_logger

logger = get_logger("app.health")

# Default freshness thresholds in seconds
DEFAULT_DB_PROBE_MAX_AGE: float = 60.0
DEFAULT_BALE_CALL_MAX_AGE: float = 120.0
DEFAULT_UPDATE_MAX_AGE: float | None = None  # None: idle bot without updates remains healthy


def _utc_now() -> datetime:
    return datetime.now(UTC)


def sanitize_error_fingerprint(exc: Any) -> str:
    """Return a safe class/type identifier, never exception message or traceback data."""
    if isinstance(exc, Exception):
        return type(exc).__name__
    return type(exc).__name__


class HeartbeatCollector:
    """Thread-safe collector for bot operational metrics with zero PII retention."""

    def __init__(
        self,
        started_at: datetime | None = None,
        db_probe_max_age: float = DEFAULT_DB_PROBE_MAX_AGE,
        telegram_call_max_age: float = DEFAULT_BALE_CALL_MAX_AGE,
    ) -> None:
        self.started_at: datetime = started_at or _utc_now()
        self.last_successful_telegram_call_at: datetime | None = None
        self.last_update_processed_at: datetime | None = None
        self.last_db_probe_at: datetime | None = None
        self.db_healthy: bool = False
        self.handler_error_counters: dict[str, int] = {}
        self.db_probe_max_age = db_probe_max_age
        self.telegram_call_max_age = telegram_call_max_age
        self._lock = asyncio.Lock()

    def record_telegram_call(self, timestamp: datetime | None = None) -> None:
        self.last_successful_telegram_call_at = timestamp or _utc_now()

    def record_update(self, timestamp: datetime | None = None) -> None:
        self.last_update_processed_at = timestamp or _utc_now()

    def record_db_probe(self, healthy: bool, timestamp: datetime | None = None) -> None:
        self.last_db_probe_at = timestamp or _utc_now()
        self.db_healthy = healthy

    def record_error(self, exc: Any) -> None:
        fp = sanitize_error_fingerprint(exc)
        self.handler_error_counters[fp] = self.handler_error_counters.get(fp, 0) + 1

    def is_healthy(self, now: datetime | None = None) -> bool:
        """Deterministic health check based on DB status and operational freshness.

        Rules:
        1. DB probe must have run, be healthy, and be fresh (<= db_probe_max_age).
        2. Bot must have operational Telegram connectivity:
           - If started within telegram_call_max_age (grace period), no call required yet.
           - Otherwise, at least one successful Telegram call must be within telegram_call_max_age.
        3. Updates are traffic-dependent: idle bots without updates remain healthy.
        """
        current_time = now or _utc_now()

        # 1. DB probe check
        if not self.db_healthy or self.last_db_probe_at is None:
            return False
        if (current_time - self.last_db_probe_at).total_seconds() > self.db_probe_max_age:
            return False

        # 2. Telegram connectivity freshness
        if self.last_successful_telegram_call_at is None:
            # During startup grace period
            uptime_seconds = (current_time - self.started_at).total_seconds()
            if uptime_seconds > self.telegram_call_max_age:
                return False
        else:
            time_since_call = (current_time - self.last_successful_telegram_call_at).total_seconds()
            if time_since_call > self.telegram_call_max_age:
                return False

        return True

    def get_heartbeat_data(self, now: datetime | None = None) -> dict[str, Any]:
        """Scrubbed JSON-safe metrics without user IDs, tokens, queries, or PII."""
        return {
            "healthy": self.is_healthy(now=now),
            "started_at": self.started_at.isoformat(),
            "last_successful_telegram_call_at": (
                self.last_successful_telegram_call_at.isoformat()
                if self.last_successful_telegram_call_at
                else None
            ),
            "last_update_processed_at": (
                self.last_update_processed_at.isoformat()
                if self.last_update_processed_at
                else None
            ),
            "last_db_probe_at": (
                self.last_db_probe_at.isoformat()
                if self.last_db_probe_at
                else None
            ),
            "db_healthy": self.db_healthy,
            "handler_error_counters": dict(self.handler_error_counters),
        }


class BaleCallMiddleware(BaseRequestMiddleware):
    """Aiogram request middleware tracking successful Telegram API calls."""

    def __init__(self, collector: HeartbeatCollector) -> None:
        self.collector = collector

    async def __call__(
        self,
        make_request: Callable[[Bot, TelegramMethod[TelegramType]], Awaitable[Any]],
        bot: Bot,
        method: TelegramMethod[TelegramType],
    ) -> Any:
        response = await make_request(bot, method)
        self.collector.record_telegram_call()
        return response


class UpdateHeartbeatMiddleware(BaseMiddleware):
    """Aiogram outer middleware tracking successfully processed update timestamp."""

    def __init__(self, collector: HeartbeatCollector) -> None:
        self.collector = collector

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        result = await handler(event, data)
        self.collector.record_update()
        return result


class HealthServer:
    """Minimal stdlib HTTP server for /health and /heartbeat endpoints."""

    def __init__(self, host: str, port: int, collector: HeartbeatCollector) -> None:
        self.host = host
        self.port = port
        self.collector = collector
        self._server: asyncio.Server | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle_client, self.host, self.port)
        # Update actual port if bound to ephemeral port 0
        if self._server.sockets:
            sockname = self._server.sockets[0].getsockname()
            self.port = sockname[1]
        logger.info("Health server started on %s:%s", self.host, self.port)

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
            logger.info("Health server stopped")

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            line = await reader.readline()
            if not line:
                return

            # Drain any additional header lines until blank line
            while True:
                header_line = await reader.readline()
                if not header_line or header_line == b"\r\n" or header_line == b"\n":
                    break

            request_line = line.decode("utf-8", errors="replace").strip()
            parts = request_line.split()
            if len(parts) < 2 or parts[0] != "GET":
                response = b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\n\r\n"
                writer.write(response)
                await writer.drain()
                writer.close()
                await writer.wait_closed()
                return

            path = parts[1].split("?")[0]
            if path == "/health":
                if self.collector.is_healthy():
                    body = b"OK\n"
                    status_line = "HTTP/1.1 200 OK\r\n"
                else:
                    body = b"Service Degraded\n"
                    status_line = "HTTP/1.1 503 Service Unavailable\r\n"
                headers = (
                    f"{status_line}"
                    f"Content-Type: text/plain; charset=utf-8\r\n"
                    f"Content-Length: {len(body)}\r\n"
                    f"Connection: close\r\n\r\n"
                ).encode()
                writer.write(headers + body)
            elif path == "/heartbeat":
                payload = json.dumps(self.collector.get_heartbeat_data()).encode()
                headers = (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: application/json; charset=utf-8\r\n"
                    f"Content-Length: {len(payload)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode()
                writer.write(headers + payload)
            else:
                body = b"Not Found\n"
                headers = (
                    "HTTP/1.1 404 Not Found\r\n"
                    "Content-Type: text/plain; charset=utf-8\r\n"
                    f"Content-Length: {len(body)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode()
                writer.write(headers + body)

            await writer.drain()
        except Exception:
            logger.debug("Error handling healthcheck client request", exc_info=True)
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
