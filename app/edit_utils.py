"""Edit-in-place helpers.

Rule: every button-driven screen edits the same message. We fall back to a
new message only when Telegram refuses the edit (media↔text transitions or
"message is not modified" is swallowed as a no-op).
"""

from __future__ import annotations

import contextlib
import logging
from typing import Any, cast

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

logger = logging.getLogger(__name__)

_NOT_MODIFIED = "message is not modified"
PROMPT_KEY = "active_prompt_id"


def _editable(call: CallbackQuery) -> Message | None:
    """The callback's message when we can still edit/answer it.

    ``call.message`` is typed ``Message | InaccessibleMessage | None``; an
    inaccessible (deleted/edited-away) message can't be touched, and None
    means the callback came from an inline query with no chat to reply to.
    """
    msg = call.message
    return msg if isinstance(msg, Message) else None


def _chat_id(source: Any) -> int | None:
    msg = getattr(source, "message", None)
    if msg is not None:
        chat = getattr(msg, "chat", None)
        if chat is not None and getattr(chat, "id", None) is not None:
            return cast(int, chat.id)
    chat = getattr(source, "chat", None)
    if chat is not None and getattr(chat, "id", None) is not None:
        return cast(int, chat.id)
    from_user = getattr(source, "from_user", None)
    if from_user is not None and getattr(from_user, "id", None) is not None:
        return cast(int, from_user.id)
    user_id = getattr(source, "user_id", None)
    if user_id is not None:
        return cast(int, user_id)
    return None


async def safe_answer(call: CallbackQuery) -> None:
    """Answer the callback so the client stops its button spinner.

    Errors are swallowed: handlers that already answered with a custom toast
    run this again as a harmless no-op.
    """
    with contextlib.suppress(Exception):
        await call.answer()


async def _edit_text(
    call: CallbackQuery,
    text: str,
    kb: InlineKeyboardMarkup | None = None,
    *,
    answer: bool,
    **kwargs: Any,
) -> None:
    msg = _editable(call)
    if msg is None:
        if answer:
            await safe_answer(call)
        return
    try:
        await msg.edit_text(text, reply_markup=kb, **kwargs)
    except TelegramBadRequest as exc:
        if _NOT_MODIFIED in (exc.message or "").lower():
            if answer:
                await safe_answer(call)
            return
        await msg.answer(text, reply_markup=kb, **kwargs)
    except Exception:
        await msg.answer(text, reply_markup=kb, **kwargs)
    if answer:
        await safe_answer(call)


async def edit_text(
    call: CallbackQuery,
    text: str,
    kb: InlineKeyboardMarkup | None = None,
    **kwargs: Any,
) -> None:
    await _edit_text(call, text, kb, answer=True, **kwargs)


async def edit_text_without_answer(
    call: CallbackQuery,
    text: str,
    kb: InlineKeyboardMarkup | None = None,
    **kwargs: Any,
) -> None:
    await _edit_text(call, text, kb, answer=False, **kwargs)


async def edit_caption(
    call: CallbackQuery,
    caption: str,
    kb: InlineKeyboardMarkup | None = None,
    **kwargs: Any,
) -> None:
    msg = _editable(call)
    if msg is None:
        await safe_answer(call)
        return
    try:
        await msg.edit_caption(caption=caption, reply_markup=kb, **kwargs)
    except TelegramBadRequest as exc:
        if _NOT_MODIFIED in (exc.message or "").lower():
            await safe_answer(call)
            return
        await msg.answer(caption, reply_markup=kb, **kwargs)
    except Exception:
        await msg.answer(caption, reply_markup=kb, **kwargs)
    await safe_answer(call)


async def edit_markup(call: CallbackQuery, kb: InlineKeyboardMarkup | None = None) -> None:
    msg = _editable(call)
    if msg is None:
        await safe_answer(call)
        return
    try:
        await msg.edit_reply_markup(reply_markup=kb)
    except TelegramBadRequest as exc:
        if _NOT_MODIFIED in (exc.message or "").lower():
            await safe_answer(call)
            return
    except Exception:
        await safe_answer(call)
        return
    await safe_answer(call)


async def cleanup_prompt(
    source_or_bot: Any,
    chat_id: int | None = None,
    state: Any = None,
    *,
    key: str = PROMPT_KEY,
) -> None:
    """Best-effort delete prior bot prompt tracked in FSM data.

    ponytail: deletes only recorded bot message ID; skips when missing or rejected.
    """
    # Allow cleanup_prompt(message_or_call, state) OR cleanup_prompt(bot, chat_id, state)
    if state is None and chat_id is not None:
        state = chat_id
        bot = getattr(source_or_bot, "bot", None) or source_or_bot
        cid = _chat_id(source_or_bot)
    else:
        bot = getattr(source_or_bot, "bot", None) or source_or_bot
        cid = chat_id if chat_id is not None else _chat_id(source_or_bot)

    if bot is None or cid is None or state is None:
        return
    with contextlib.suppress(Exception):
        data = await state.get_data()
        msg_id = data.get(key)
        if msg_id:
            await bot.delete_message(chat_id=cid, message_id=msg_id)
            await state.update_data({key: None})


async def track_prompt(
    call: Any,
    state: Any,
    *,
    key: str = PROMPT_KEY,
) -> None:
    """Track callback query message ID as active prompt in FSM data."""
    if state is None or call is None:
        return
    msg = getattr(call, "message", None)
    if msg is not None and getattr(msg, "message_id", None) is not None:
        with contextlib.suppress(Exception):
            await state.update_data({key: msg.message_id})


async def send_prompt(
    message: Message,
    state: Any,
    text: str,
    kb: InlineKeyboardMarkup | None = None,
    *,
    key: str = PROMPT_KEY,
    clean_prior: bool = True,
    **kwargs: Any,
) -> Any:
    """Send bot text prompt and track its message ID in FSM state data."""
    chat_id = _chat_id(message)
    bot = getattr(message, "bot", None)
    if clean_prior:
        await cleanup_prompt(bot, chat_id, state, key=key)
    try:
        sent = await message.answer(text, reply_markup=kb, **kwargs)
    except Exception:
        logger.exception("send_prompt failed for chat_id=%s", chat_id)
        return None
    if sent is not None and getattr(sent, "message_id", None) is not None and state is not None:
        with contextlib.suppress(Exception):
            await state.update_data({key: sent.message_id})
    return sent
