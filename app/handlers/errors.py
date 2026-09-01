"""Global error boundary.

Logs the full traceback; replies one friendly Persian message; never leaks
exception internals to the user. Flood wait / message-not-modified are handled
silently so the dispatcher's transport retry can proceed.
"""

from __future__ import annotations

from aiogram import Router
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import ErrorEvent, Update
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app import texts
from app.health import HeartbeatCollector
from app.logging_setup import get_logger

logger = get_logger("app.errors")

router = Router()

_NOT_MODIFIED = "message is not modified"


@router.errors()
async def handle_error(
    event: ErrorEvent,
    heartbeat_collector: HeartbeatCollector | None = None,
) -> None:
    exc = event.exception

    # Record sanitized error fingerprint in heartbeat collector if available
    if heartbeat_collector is not None:
        heartbeat_collector.record_error(exc)

    # Flood wait: let aiogram's transport sleep + retry; stay quiet.
    if isinstance(exc, TelegramRetryAfter):
        logger.warning("flood wait hit for update %s", event.update.update_id)
        return

    # Identical edits are expected during edit-in-place; swallow, no log spam.
    if isinstance(exc, TelegramBadRequest) and _NOT_MODIFIED in (exc.message or "").lower():
        return

    logger.error("unhandled update error on update %s", event.update.update_id, exc_info=exc)

    user_id = _extract_user_id(event.update)
    if user_id is not None and event.bot is not None:
        b = InlineKeyboardBuilder()
        b.button(text="🏠 منو", callback_data="menu:catalog")
        try:
            await event.bot.send_message(
                chat_id=user_id,
                text=texts.ERROR_GENERIC,
                reply_markup=b.as_markup(),
            )
        except Exception:
            logger.debug("could not deliver error message to user %s", user_id, exc_info=True)


def _extract_user_id(update: Update) -> int | None:
    if update.message:
        return update.message.from_user.id if update.message.from_user else None
    if update.callback_query:
        return update.callback_query.from_user.id if update.callback_query.from_user else None
    return None
