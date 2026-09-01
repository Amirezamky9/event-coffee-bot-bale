"""Tests for app.health_probe and Dockerfile / docker-run.sh configuration."""

from __future__ import annotations

import http.server
import inspect
import socketserver
import threading

import pytest


class _MockHandler(http.server.BaseHTTPRequestHandler):
    status_code = 200

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self.send_response(self.status_code)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"OK" if self.status_code == 200 else b"DEGRADED")
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def mock_health_server():
    server = socketserver.TCPServer(("127.0.0.1", 0), _MockHandler)
    host, port = server.server_address
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, host, port
    server.shutdown()
    server.server_close()


def test_health_probe_success_exit_0(mock_health_server):
    _, host, port = mock_health_server
    _MockHandler.status_code = 200
    from app import health_probe

    code = health_probe.main([f"--host={host}", f"--port={port}"])
    assert code == 0


def test_health_probe_degraded_exit_1(mock_health_server):
    _, host, port = mock_health_server
    _MockHandler.status_code = 503
    from app import health_probe

    code = health_probe.main([f"--host={host}", f"--port={port}"])
    assert code == 1


def test_health_probe_unreachable_exit_1():
    from app import health_probe

    # Non-listening port
    code = health_probe.main(["--host=127.0.0.1", "--port=59999", "--timeout=0.5"])
    assert code == 1


def test_health_probe_no_telegram_imports():
    from app import health_probe

    source = inspect.getsource(health_probe)
    assert "getUpdates" not in source
    assert "telegram" not in source.lower()
    assert "aiogram" not in source
