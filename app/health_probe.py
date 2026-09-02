"""Minimal stdlib CLI health probe for container HEALTHCHECK and watchdog."""

from __future__ import annotations

import os
import sys
import urllib.error
import urllib.request


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    host = "127.0.0.1"
    port = int(os.environ.get("HEALTH_PORT", "8081"))
    timeout = 3.0

    for arg in args:
        if arg.startswith("--host="):
            host = arg.split("=", 1)[1]
        elif arg.startswith("--port="):
            try:
                port = int(arg.split("=", 1)[1])
            except ValueError:
                return 1
        elif arg.startswith("--timeout="):
            try:
                timeout = float(arg.split("=", 1)[1])
            except ValueError:
                return 1

    url = f"http://{host}:{port}/health"
    req = urllib.request.Request(url, headers={"User-Agent": "evcoffee-health-probe/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            # Only HTTP 200 is healthy
            if resp.status == 200:
                return 0
            return 1
    except Exception:
        return 1


if __name__ == "__main__":
    sys.exit(main())
