"""Admin broadcast — send a text message to every registered user.

Rate-limited at 25 msg/sec. Supports cancellation and per-user error
handling (blocked, failed, rate-limit retry).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from aiogram.exceptions import TelegramAPIError
from sqlalchemy import select

from app.db.models import User
from app.services.bale_client import BaleAPIError, BaleTransportError
from app.services.bale_client import get_client as get_bale_client

logger = logging.getLogger(__name__)

# Telegram hard limit for group messages; we stay under it for DMs too.
_RATE_LIMIT_DELAY = 0.05  # 20 msg/sec effective (safe under 25/sec ceiling)


@dataclass
class BroadcastResult:
    total: int = 0
    sent: int = 0
    failed: int = 0
    blocked: int = 0
    errors: list[str] = field(default_factory=list)


async def broadcast_text(
    session: Any,
    bot: Any,
    text: str,
    admin_id: int,
    parse_mode: str = "HTML",
    cancel_event: asyncio.Event | None = None,
    progress_callback: Callable[[int, int], Awaitable[None]] | None = None,
) -> BroadcastResult:
    """Send *text* to every distinct user in the DB.

    Parameters
    ----------
    session : AsyncSession
        Active database session (caller owns lifecycle).
    bot : aiogram Bot
        Bot instance to send with.
    text : str
        Message body (HTML by default).
    admin_id : int
        Who triggered the broadcast (for logging).
    parse_mode : str
        Telegram parse mode.
    cancel_event : asyncio.Event, optional
        When set, broadcast stops after the current send.
    progress_callback : callable, optional
        ``await progress_callback(index, total)`` — called every 50 users.
    """
    result = BroadcastResult()

    rows = await session.execute(select(User.tg_id).distinct())
    user_ids: list[int] = [row[0] for row in rows.all()]
    result.total = len(user_ids)

    if not user_ids:
        return result

    logger.info("broadcast started by admin %s — %d recipients", admin_id, len(user_ids))

    client = get_bale_client()

    for idx, uid in enumerate(user_ids, start=1):
        if cancel_event and cancel_event.is_set():
            logger.info("broadcast cancelled at %d/%d", idx, result.total)
            break

        try:
            await client.send_message(
                chat_id=uid,
                text=text,
                parse_mode=parse_mode,
            )
            result.sent += 1
        except (TelegramAPIError, BaleAPIError) as exc:
            error_code = getattr(exc, "error_code", 0)
            if error_code == 403:
                result.blocked += 1
            elif error_code == 429:
                retry_after = getattr(exc, "retry_after", None)
                wait = float(retry_after) if retry_after else 2.0
                logger.warning("broadcast rate-limited, sleeping %.1fs", wait)
                await asyncio.sleep(wait)
                # retry this user once
                with contextlib.suppress(Exception):
                    await client.send_message(
                        chat_id=uid,
                        text=text,
                        parse_mode=parse_mode,
                    )
                    result.sent += 1
                    continue
                result.failed += 1
                result.errors.append(f"{uid}:429:{exc}")
            else:
                result.failed += 1
                result.errors.append(f"{uid}:{error_code}:{exc}")
        except BaleTransportError as exc:
            result.failed += 1
            result.errors.append(f"{uid}:transport:{exc}")
        except Exception as exc:
            result.failed += 1
            result.errors.append(f"{uid}:???:{exc}")

        if progress_callback and idx % 50 == 0:
            await progress_callback(idx, result.total)

        await asyncio.sleep(_RATE_LIMIT_DELAY)

    logger.info(
        "broadcast done — sent=%d failed=%d blocked=%d",
        result.sent,
        result.failed,
        result.blocked,
    )
    return result
