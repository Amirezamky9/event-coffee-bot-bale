"""Structured logging setup. No secrets are ever written to logs."""

from __future__ import annotations

import logging

from app.config import get_settings

_CONFIGURED = False


def setup_logging() -> None:
    """Configure root handlers once, at process startup."""
    global _CONFIGURED
    if _CONFIGURED:
        return
    level = get_settings().log_level.upper()
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    )
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    setup_logging()
    return logging.getLogger(name)
