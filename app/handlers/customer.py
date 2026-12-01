"""Customer-facing flows: onboarding, catalog, cart, checkout, payment.

FSM-driven checkout collects fields without writing anything; the order is
committed only on the "confirm" button. Payment waits for a photo in a
dedicated state and notifies admins.
"""

from __future__ import annotations

import contextlib
import secrets
from datetime import datetime
from html import escape
from typing import Any

from aiogram import F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    Message,
    PreCheckoutQuery,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app import keyboards as kb
from app import texts
from app.config import get_settings
from app.db.engine import SessionManager
from app.db.models import Order, PaymentReceipt, Product, User
from app.edit_utils import (
    cleanup_prompt,
    edit_text,
    edit_text_without_answer,
    send_prompt,
    track_prompt,
)
from app.keyboards import product_detail
from app.services import accounts, bale_payment, cart, catalog, checkout, purchase
from app.states import Checkout, Payment
from app.validation import (
    calculate_package_price,
    validate_address,
    validate_name,
    validate_phone,
    validate_postal_code,
)

router = Router()

# Pending product selection lives in callback data as:
#   pd:<pid>:<weight>:<qty>


async def _check_blocked(session: AsyncSession, user_id: int) -> bool:
    """Return True if user is blocked."""
    user = await accounts.get_user(session, user_id)
    return bool(user and user.is_blocked)


def _cb_data(call: CallbackQuery) -> list[str]:
    """Split callback payload; the routing filter already matched it non-empty."""
    return (call.data or "").split(":")


# ---------------------------------------------------------------- onboarding
@router.message(CommandStart())
async def on_start(message: Message, state: FSMContext, db: SessionManager) -> None:
    await state.clear()
    if message.from_user:
        async with db.session() as session:
            await accounts.upsert_user(
                session,
                tg_id=message.from_user.id,
                username=message.from_user.username,
                display_name=message.from_user.full_name,
            )
            if await _check_blocked(session, message.from_user.id):
                await message.answer(texts.BLOCKED_USER_ORDER)
                return
    await message.answer(texts.WELCOME, reply_markup=kb.pad_start())


@router.message(Command("help"))
async def on_help(message: Message, state: FSMContext) -> None:
    await state.clear()
    contact = get_settings().admin_contact_label
    support = texts.SUPPORT_LINE.format(contact=contact) if contact else ""
    body = f"{texts.HELP_TEXT}\n\n{support}" if support else texts.HELP_TEXT
    await message.answer(body, reply_markup=kb.help_keyboard())


# /cancel is registered first so it ALWAYS wins over state-scoped handlers,
# no matter which FSM the user is mid-way through.
@router.message(Command("cancel"))
async def on_cancel(message: Message, state: FSMContext) -> None:
    await cleanup_prompt(message, state=state)
    await state.clear()
    await message.answer(texts.FLOW_CANCELLED, reply_markup=kb.pad_start())


# --- generic FSM cancellation by typed text ---------------------------------
# Message-based checkout / admin-edit steps: a plain «بازگشت»/«انصراف» cancels
# without needing /cancel. Also covers the payment photo state.
@router.message(
    StateFilter(Checkout, Payment),
    F.text.in_({"بازگشت", "انصراف", "/cancel"}),
)
async def cancel_by_text(message: Message, state: FSMContext) -> None:
    await cleanup_prompt(message, state=state)
    await state.clear()
    await message.answer(texts.FLOW_CANCELLED, reply_markup=kb.pad_start())


def _product_dict(p: Product) -> dict[str, Any]:
    return {"id": p.id, "name": p.name, "active": p.active}


# -------------------------------------------------------------------- catalog
@router.callback_query(F.data == kb.MENU_CATALOG)
async def show_catalog(call: CallbackQuery, db: SessionManager) -> None:
    async with db.session() as session:
        products, page, total_pages = await catalog.public_page(session, 1)
    if not products:
        await edit_text(call, texts.EMPTY_CATALOG, kb.catalog_page([], 1, 1))
        return
    lines = [f"☕ {escape(p.name)}" for p in products]
    body = texts.CATALOG_TITLE + "\n\n" + "\n".join(lines)
    data = [_product_dict(p) for p in products]
    await edit_text(call, body, kb.catalog_page(data, page, total_pages))


@router.callback_query(F.data.startswith("catalog:page:"))
async def catalog_page(call: CallbackQuery, db: SessionManager) -> None:
    if call.data is None:
        return
    page = int(call.data.split(":")[2])
    async with db.session() as session:
        products, page, total_pages = await catalog.public_page(session, page)
    body = texts.CATALOG_TITLE + "\n\n" + "\n".join(f"☕ {escape(p.name)}" for p in products)
    data = [_product_dict(p) for p in products]
    await edit_text(call, body, kb.catalog_page(data, page, total_pages))


@router.callback_query(F.data == "catalog:noop")
async def catalog_noop(call: CallbackQuery) -> None:
    await call.answer()


# ------------------------------------------------------------- product detail
@router.callback_query(F.data.startswith("product:view:"))
async def product_view(call: CallbackQuery, db: SessionManager, state: FSMContext) -> None:
    if call.data is None:
        return
    pid = int(call.data.split(":")[2])
    async with db.session() as session:
        product = await catalog.public_product(session, pid)
    if product is None:
        await edit_text(call, texts.PRODUCT_NOT_FOUND, kb.catalog_page([], 1, 1))
        return
    weights = product.weight_variants or []
    weight = str(weights[0]) if weights else ""
    qty = 1
    caption = _product_caption(product, weight, qty)
    mark = product_detail(pid, weights, weight, qty)
    if product.image_url:
        await _send_photo_or_text(call, state, product.image_url, caption, mark)
    else:
        await edit_text(call, caption, mark)
    await call.answer()


def _product_caption(product: Product, weight: str, qty: int) -> str:
    try:
        w_grams = int(weight) if weight and weight.strip().isdigit() else 250
    except Exception:
        w_grams = 250

    if product.base_price_per_kg > 0:
        markup = product.get_markup(w_grams)
        price_val = calculate_package_price(
            product.base_price_per_kg, w_grams, markup_percent=markup
        )
    else:
        price_val = product.price

    return (
        f"☕ <b>{escape(product.name)}</b>\n\n"
        f"{escape(product.description or '')}\n\n"
        f"قیمت: {price_val:,} ریال\n"
        f"وزن انتخابی: {escape(weight)}g\n"
        f"تعداد: {qty}"
    )


@router.callback_query(F.data.startswith("pd:"))
async def product_select(call: CallbackQuery, db: SessionManager) -> None:
    """Re-render the same product card (edit-in-place) from the state encoded
    in the callback payload."""
    if call.data is None:
        return
    parts = call.data.split(":")
    if parts[1] == "noop":
        await call.answer()
        return
    pid = int(parts[1])
    weight = parts[2]
    # Backward compatible with legacy 5-part callbacks (pd:<pid>:<w>:<gkey>:<qty>)
    qty = int(parts[4]) if len(parts) >= 5 else int(parts[3])
    async with db.session() as session:
        product = await catalog.public_product(session, pid)
    if product is None:
        await call.answer(texts.TOAST_PRODUCT_GONE, show_alert=True)
        return
    caption = _product_caption(product, weight, qty)
    mark = product_detail(pid, product.weight_variants or [], weight, qty)
    # The product card's text rides on a plain text message (Bale cannot edit a
    # photo message's caption), so call.message is always editable text.
    await edit_text(call, caption, mark)
    await call.answer()


async def _send_photo_or_text(
    call: CallbackQuery,
    state: FSMContext,
    url: str,
    caption: str,
    mark: InlineKeyboardMarkup,
) -> None:
    """Split a product card into photo message + editable text message.

    Bale cannot edit a photo message's caption, so the caption/buttons ride on
    a separate text message; the photo's message_id is tracked in FSM state so
    navigation can delete it later.
    """
    msg = call.message
    if not isinstance(msg, Message):
        return
    chat_id = msg.chat.id
    try:
        from app.services.bale_client import get_client

        result = await get_client().send_photo(chat_id, url)
        photo_msg_id = result.get("message_id")
        if photo_msg_id:
            await state.update_data(_product_photo_msg_id=photo_msg_id)
    except Exception:
        # Photo failed — fall back to text only.
        await edit_text(call, caption, mark)
        return
    try:
        await msg.answer(caption, reply_markup=mark)
    except Exception:
        await edit_text(call, caption, mark)
    else:
        with contextlib.suppress(Exception):
            await msg.delete()


async def _cleanup_photo_msg(state: FSMContext, call: CallbackQuery) -> None:
    """Delete the tracked product photo message if present.

    The photo is a separate message (its caption isn't editable on Bale), so it
    must be dropped when leaving the product card.
    """
    data = await state.get_data()
    photo_msg_id = data.pop("_product_photo_msg_id", None)
    if photo_msg_id and isinstance(call.message, Message):
        msg = call.message
        bot = msg.bot
        if bot:
            with contextlib.suppress(Exception):
                await bot.delete_message(msg.chat.id, photo_msg_id)
    await state.update_data(_product_photo_msg_id=None)


# ------------------------------------------------------------------------ nav
@router.callback_query(F.data == kb.BACK_CATALOG)
async def nav_back_catalog(call: CallbackQuery, db: SessionManager, state: FSMContext) -> None:
    await _cleanup_photo_msg(state, call)
    await show_catalog(call, db)


@router.callback_query(F.data == kb.BACK_HOME)
async def nav_back_home(call: CallbackQuery, state: FSMContext) -> None:
    await _cleanup_photo_msg(state, call)
    await state.clear()
    await edit_text(call, texts.WELCOME, kb.pad_start())


# ------------------------------------------------------------------------ cart
@router.callback_query(F.data.startswith("cart:add:"))
async def cart_add(call: CallbackQuery, db: SessionManager, state: FSMContext) -> None:
    parts = _cb_data(call)
    # cart:add:<pid>:<weight>:<qty> OR legacy cart:add:<pid>:<weight>:<gkey>:<qty>
    pid = int(parts[2])
    weight = parts[3] or None
    qty = max(1, int(parts[5])) if len(parts) >= 6 else max(1, int(parts[4]))
    try:
        async with db.session() as session:
            await cart.add_or_bump(
                session,
                user_id=call.from_user.id,
                product_id=pid,
                weight=weight,
                qty=qty,
            )
    except checkout.InsufficientStockError:
        await call.answer(texts.TOAST_STOCK_UNAVAILABLE, show_alert=True)
        return
    await _cleanup_photo_msg(state, call)
    await call.answer(texts.TOAST_ADDED)
    await _render_cart(call, db)


@router.callback_query(F.data == kb.MENU_CART)
async def show_cart(call: CallbackQuery, db: SessionManager) -> None:
    await _render_cart(call, db)


@router.callback_query(F.data == kb.MENU_HELP)
async def show_help(call: CallbackQuery) -> None:
    contact = get_settings().admin_contact_label
    support = texts.SUPPORT_LINE.format(contact=contact) if contact else ""
    body = f"{texts.HELP_TEXT}\n\n{support}" if support else texts.HELP_TEXT
    await edit_text(call, body, kb.help_keyboard())


@router.callback_query(F.data.startswith("cart:inc:"))
async def cart_inc(call: CallbackQuery, db: SessionManager) -> None:
    item_id = int(_cb_data(call)[2])
    try:
        async with db.session() as session:
            await cart.inc(session, item_id, call.from_user.id)
    except checkout.InsufficientStockError as exc:
        maximum = getattr(exc, "available_packages", None)
        message = texts.TOAST_STOCK_UNAVAILABLE
        if isinstance(maximum, int):
            message = texts.TOAST_STOCK_SHORTAGE.format(maximum=maximum)
        await call.answer(message, show_alert=True)
        return
    await _render_cart(call, db)


@router.callback_query(F.data.startswith("cart:dec:"))
async def cart_dec(call: CallbackQuery, db: SessionManager) -> None:
    item_id = int(_cb_data(call)[2])
    async with db.session() as session:
        await cart.dec(session, item_id, call.from_user.id)
    await _render_cart(call, db)


@router.callback_query(F.data.startswith("cart:rem:"))
async def cart_rem(call: CallbackQuery, db: SessionManager) -> None:
    item_id = int(_cb_data(call)[2])
    async with db.session() as session:
        items_before, _ = await cart.list_items(session, call.from_user.id)
        if not any(item["id"] == item_id for item in items_before):
            await call.answer(texts.ERROR_GENERIC, show_alert=True)
            await _render_cart(call, db, answer=False)
            return
        await cart.remove(session, item_id, call.from_user.id)
    await call.answer(texts.TOAST_REMOVED)
    await _render_cart(call, db, answer=False)


@router.callback_query(F.data.startswith("cart:noop"))
async def cart_noop(call: CallbackQuery) -> None:
    # exact "cart:noop" (total label) and "cart:noop:<id>" (per-item count
    # label between ➖/➕) — both are inert buttons, just dismiss the spinner.
    await call.answer()


@router.callback_query(F.data.startswith("cart:item:"))
async def cart_item_label(call: CallbackQuery) -> None:
    # Inert item header button in cart view: alert the user to use the row controls.
    await call.answer(texts.CART_ITEM_HINT, show_alert=False)


def _cart_line(it: dict[str, Any]) -> str:
    weight = it.get("weight") or "—"
    if it.get("grind_key") or it.get("grind"):
        gkey = it.get("grind_key")
        grind = (
            texts.PRODUCT_GRIND_WHOLE
            if gkey == "w" or it.get("grind") == "whole"
            else texts.PRODUCT_GRIND_GROUND
        )
        item_spec = f"{escape(weight)}g — {grind}"
    else:
        item_spec = f"{escape(weight)}g"
    return (
        f"{escape(it['name'])} — {item_spec}\n"
        f"{it['qty']} × {it['price']:,} ریال = {it['line_total']:,} ریال"
    )


async def _render_cart(call: CallbackQuery, db: SessionManager, *, answer: bool = True) -> None:
    async with db.session() as session:
        items, total = await cart.list_items(session, call.from_user.id)
    if not items:
        if answer:
            await call.answer(texts.TOAST_EMPTY_CART)
        render = edit_text if answer else edit_text_without_answer
        await render(call, texts.EMPTY_CART, kb.cart_view([], 0, empty=True))
        return
    lines = [_cart_line(it) for it in items]
    total_text = texts.CART_TOTAL.format(total=f"{total:,}")
    body = texts.CART_TITLE + "\n\n" + "\n".join(lines) + f"\n\n{total_text}"
    render = edit_text if answer else edit_text_without_answer
    await render(call, body, kb.cart_view(items, total, empty=False))


# -------------------------------------------------------------------- checkout
# Callback-field name → key stored in FSM data. The state handlers write those
# keys; an edit re-uses the very same handler, then returns to the summary.
_EDIT_FIELD_DATA = {
    "first_name": "first_name",
    "last_name": "last_name",
    "phone": "phone",
    "postal": "postal_code",
    "address": "address",
}

_FIELD_SEQUENCE = (
    ("first_name", Checkout.first_name, texts.NAME_PROMPT, validate_name),
    ("last_name", Checkout.last_name, texts.LAST_NAME_PROMPT, validate_name),
    ("phone", Checkout.phone, texts.PHONE_PROMPT, validate_phone),
    ("postal_code", Checkout.postal_code, texts.POSTAL_PROMPT, validate_postal_code),
    ("address", Checkout.address, texts.ADDRESS_PROMPT, validate_address),
)


def _is_editing(data: dict[str, Any]) -> bool:
    """True while the user is editing ONE field and must return to the summary."""
    return data.get("editing_field") is not None


async def _advance_checkout(
    message: Message,
    state: FSMContext,
    db: SessionManager,
    data: dict[str, Any],
) -> None:
    """Advance to the next missing field in the sequence, or review if all present."""
    for field_name, step_state, prompt_text, _ in _FIELD_SEQUENCE:
        if not data.get(field_name):
            await state.set_state(step_state)
            await send_prompt(message, state, prompt_text, kb=kb.checkout_step_keyboard())
            return
    await state.set_state(Checkout.review)
    await _show_review(message, state, db)


@router.callback_query(F.data == "cart:checkout")
async def checkout_start(call: CallbackQuery, state: FSMContext, db: SessionManager) -> None:
    if call.from_user is None:
        return
    async with db.session() as session:
        if await _check_blocked(session, call.from_user.id):
            await call.answer(texts.BLOCKED_USER_ORDER, show_alert=True)
            return
        items, total = await cart.list_items(session, call.from_user.id)
        user = await accounts.get_user(session, call.from_user.id)
    if not items:
        await call.answer(texts.EMPTY_CART, show_alert=True)
        return

    # Extract & validate existing profile data safely (fail-closed on invalid values)
    profile_data: dict[str, Any] = {}
    if user is not None:
        for field_name, _, _, validator in _FIELD_SEQUENCE:
            val = getattr(user, field_name, None)
            if val:
                with contextlib.suppress(ValueError):
                    profile_data[field_name] = validator(str(val))

    await state.update_data(profile_data)
    data = await state.get_data()

    # If all 5 fields exist, jump straight to review
    if all(data.get(fn) for fn, _, _, _ in _FIELD_SEQUENCE):
        await state.set_state(Checkout.review)
        body = (
            f"{texts.CHECKOUT_REVIEW_TITLE}\n\n"
            f"نام: {escape(data['first_name'])}\n"
            f"نام خانوادگی: {escape(data['last_name'])}\n"
            f"شماره تماس: {escape(data['phone'])}\n"
            f"کد پستی: {escape(data['postal_code'])}\n"
            f"آدرس: {escape(data['address'])}\n\n"
            f"مبلغ قابل پرداخت: {total:,} ریال"
        )
        await edit_text(call, body, kb.checkout_summary_keyboard())
        await cleanup_prompt(call, state=state)
        return

    # Find the first missing field
    for field_name, step_state, prompt_text, _ in _FIELD_SEQUENCE:
        if not data.get(field_name):
            await state.set_state(step_state)
            await track_prompt(call, state)
            prompt = (
                texts.CHECKOUT_START + "\n\n" + prompt_text
                if field_name == "first_name"
                else prompt_text
            )
            await edit_text(call, prompt, kb.checkout_step_keyboard())
            return


@router.message(Checkout.first_name)
async def checkout_first_name(message: Message, state: FSMContext, db: SessionManager) -> None:
    try:
        name = validate_name(message.text or "")
    except ValueError as exc:
        await send_prompt(message, state, f"❌ <b>خطا</b>\n{exc}")
        return
    await state.update_data(first_name=name)
    data = await state.get_data()
    if _is_editing(data):
        await _finish_edit(message, state, db)
        return
    await _advance_checkout(message, state, db, data)


@router.message(Checkout.last_name)
async def checkout_last_name(message: Message, state: FSMContext, db: SessionManager) -> None:
    try:
        last = validate_name(message.text or "")
    except ValueError as exc:
        await send_prompt(message, state, f"❌ <b>خطا</b>\n{exc}")
        return
    await state.update_data(last_name=last)
    data = await state.get_data()
    if _is_editing(data):
        await _finish_edit(message, state, db)
        return
    await _advance_checkout(message, state, db, data)


@router.message(Checkout.phone)
async def checkout_phone(message: Message, state: FSMContext, db: SessionManager) -> None:
    try:
        phone = validate_phone(message.text or "")
    except ValueError as exc:
        await send_prompt(message, state, f"❌ <b>خطا</b>\n{exc}")
        return
    await state.update_data(phone=phone)
    data = await state.get_data()
    if _is_editing(data):
        await _finish_edit(message, state, db)
        return
    await _advance_checkout(message, state, db, data)


@router.message(Checkout.postal_code)
async def checkout_postal(message: Message, state: FSMContext, db: SessionManager) -> None:
    try:
        postal = validate_postal_code(message.text or "")
    except ValueError as exc:
        await send_prompt(message, state, f"❌ <b>خطا</b>\n{exc}")
        return
    await state.update_data(postal_code=postal)
    data = await state.get_data()
    if _is_editing(data):
        await _finish_edit(message, state, db)
        return
    await _advance_checkout(message, state, db, data)


@router.message(Checkout.address)
async def checkout_address(message: Message, state: FSMContext, db: SessionManager) -> None:
    try:
        address = validate_address(message.text or "")
    except ValueError as exc:
        await send_prompt(message, state, f"❌ <b>خطا</b>\n{exc}")
        return
    await state.update_data(address=address)
    data = await state.get_data()
    if _is_editing(data):
        await _finish_edit(message, state, db)
        return
    await _advance_checkout(message, state, db, data)


@router.callback_query(F.data == kb.BACK_CART)
async def checkout_back(call: CallbackQuery, state: FSMContext, db: SessionManager) -> None:
    """«بازگشت به سبد» from any checkout/editing/payment step."""
    await cleanup_prompt(call, state=state)
    await state.clear()
    await _render_cart(call, db)


async def _show_review(message: Message, state: FSMContext, db: SessionManager) -> None:
    await cleanup_prompt(message, state=state)
    data = await state.get_data()
    user_id = message.from_user.id if message.from_user else 0
    async with db.session() as session:
        items, total = await cart.list_items(session, user_id)
    body = (
        f"{texts.CHECKOUT_REVIEW_TITLE}\n\n"
        f"نام: {escape(data['first_name'])}\n"
        f"نام خانوادگی: {escape(data['last_name'])}\n"
        f"شماره تماس: {escape(data['phone'])}\n"
        f"کد پستی: {escape(data['postal_code'])}\n"
        f"آدرس: {escape(data['address'])}\n\n"
        f"مبلغ قابل پرداخت: {total:,} ریال"
    )
    await message.answer(body, reply_markup=kb.checkout_summary_keyboard())


async def _finish_edit(message: Message, state: FSMContext, db: SessionManager) -> None:
    """End of a single-field edit: drop the editing flag and return DIRECTLY
    to the summary — never to the next field in the original sequence."""
    await state.update_data(editing_field=None)
    await state.set_state(Checkout.review)
    await _show_review(message, state, db)


@router.callback_query(F.data == "checkout:confirm")
async def checkout_confirm(call: CallbackQuery, state: FSMContext, db: SessionManager) -> None:
    if call.from_user is None:
        return
    data = await state.get_data()
    async with db.session() as session:
        try:
            order = await checkout.commit_order(
                session,
                user_id=call.from_user.id,
                first_name=data["first_name"],
                last_name=data["last_name"],
                phone=data["phone"],
                postal_code=data["postal_code"],
                address=data["address"],
            )
        except checkout.CartEmptyError:
            await call.answer(texts.TOAST_EMPTY_CART, show_alert=True)
            await state.clear()
            return
        except checkout.ProductUnavailableError:
            await call.answer(texts.TOAST_PRODUCT_GONE, show_alert=True)
            await state.clear()
            await _render_cart(call, db)
            return
        except checkout.InsufficientStockError as exc:
            maximum = getattr(exc, "available_packages", None)
            message = texts.TOAST_STOCK_UNAVAILABLE
            if isinstance(maximum, int):
                message = texts.TOAST_STOCK_SHORTAGE.format(maximum=maximum)
            await call.answer(message, show_alert=True)
            return
    await state.clear()
    pay_text = (
        f"{texts.ORDER_SAVED}\n{texts.ORDER_TOTAL_LINE.format(total=order.total)}\n\n"
        "روش پرداخت را انتخاب کنید:"
    )
    await edit_text(call, pay_text, kb.payment_choice_keyboard(order.id))
    await state.set_state(Payment.awaiting_receipt)
    await state.update_data(order_id=order.id)


@router.callback_query(F.data.startswith("payment:c2c:"))
async def payment_c2c(call: CallbackQuery, state: FSMContext, db: SessionManager) -> None:
    if call.from_user is None:
        return
    try:
        order_id = int(_cb_data(call)[2])
    except (IndexError, TypeError, ValueError):
        await call.answer(texts.ERROR_GENERIC, show_alert=True)
        return
    async with db.session() as session:
        order = await session.get(Order, order_id)
        if order is not None and order.user_id == call.from_user.id and order.status == "new":
            # Switching back to C2C invalidates any previously issued native invoice.
            order.payment_method = "c2c"
            order.bale_invoice_payload = None
            await session.commit()
    if order is None or order.user_id != call.from_user.id or order.status != "new":
        await call.answer(texts.ERROR_GENERIC, show_alert=True)
        return
    settings = get_settings()
    await edit_text(
        call,
        f"{texts.ORDER_SAVED}\n{texts.ORDER_TOTAL_LINE.format(total=order.total)}\n\n{_payment_prompt()}",
        kb.payment_prompt_keyboard(card=settings.card_number),
    )
    await state.set_state(Payment.awaiting_receipt)
    await state.update_data(order_id=order_id, payment_method="c2c")
    await call.answer()


@router.callback_query(F.data.startswith("payment:native:"))
async def payment_native(
    call: CallbackQuery,
    state: FSMContext,
    db: SessionManager,
) -> None:
    settings = get_settings()
    if call.from_user is None or call.bot is None:
        await call.answer(texts.ERROR_GENERIC, show_alert=True)
        return
    try:
        order_id = int(_cb_data(call)[2])
    except (IndexError, TypeError, ValueError):
        await call.answer(texts.ERROR_GENERIC, show_alert=True)
        return
    async with db.session() as session:
        order = await session.get(Order, order_id)
        if order is None or order.user_id != call.from_user.id or order.status != "new":
            await call.answer(texts.ERROR_GENERIC, show_alert=True)
            return
        request = bale_payment.build_invoice_request(
            order,
            chat_id=call.from_user.id,
            user_id=call.from_user.id,
            nonce=secrets.token_urlsafe(12),
            sandbox=settings.bale_payment_sandbox,
        )
        order.payment_method = "bale_pay"
        order.bale_invoice_payload = request.payload
        await session.commit()
    from app.services.bale_client import get_client

    client = get_client()
    await client.send_invoice(
        chat_id=request.chat_id,
        title=request.title,
        description=request.description,
        payload=request.payload,
        provider_token=settings.bale_provider_token,
        prices=[{"label": "Order total", "amount": request.amount}],
    )
    await state.update_data(order_id=order_id, payment_method="bale_pay")
    await call.answer()


@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery, db: SessionManager) -> None:
    try:
        async with db.session() as session:
            await bale_payment.validate_pre_checkout(
                session,
                bale_payment.BalePreCheckout(
                    user_id=query.from_user.id,
                    currency=query.currency,
                    total_amount=query.total_amount,
                    invoice_payload=query.invoice_payload,
                ),
            )
    except Exception:
        try:
            from app.services.bale_client import get_client

            await get_client().answer_pre_checkout_query(
                str(query.id), ok=False, error_message="اطلاعات پرداخت معتبر نیست."
            )
        except Exception:
            pass
        await query.answer(ok=False, error_message="اطلاعات پرداخت معتبر نیست.")
    else:
        try:
            from app.services.bale_client import get_client

            await get_client().answer_pre_checkout_query(str(query.id), ok=True)
        except Exception:
            pass
        await query.answer(ok=True)


@router.message(F.successful_payment)
async def successful_payment(
    message: Message,
    db: SessionManager,
    state: FSMContext | None = None,
) -> None:
    payment = message.successful_payment
    if payment is None or message.from_user is None:
        return
    if (
        payment.currency != bale_payment.CURRENCY_IRR
        or not isinstance(payment.total_amount, int)
        or isinstance(payment.total_amount, bool)
    ):
        return
    try:
        async with db.session() as session:
            await bale_payment.validate_pre_checkout(
                session,
                bale_payment.BalePreCheckout(
                    user_id=message.from_user.id,
                    currency=payment.currency,
                    total_amount=payment.total_amount,
                    invoice_payload=payment.invoice_payload,
                ),
            )
            paid_order = await bale_payment.settle_payment(
                session,
                invoice_payload=payment.invoice_payload,
                transaction_id=payment.telegram_payment_charge_id,
            )
    except Exception:
        return
    if getattr(message, "bot", None) is not None:
        await message.answer(texts.NATIVE_PAYMENT_CONFIRMED)
        await _notify_native_payment_admin(message.bot, db, paid_order.id)
    if state is not None:
        await state.clear()


async def _notify_native_payment_admin(bot: Any, db: SessionManager, order_id: int) -> None:
    """Notify admin 66881162 after verified native payment settlement."""
    ADMIN_NATIVE_TARGET = 66881162
    try:
        async with db.session() as session:
            order = await session.get(Order, order_id)
            if order is None:
                return
            items_raw = await purchase.get_order_items(session, order_id)
            ship = order.shipping or {}
        item_lines = "\n".join(f"• {escape(it.name)} ×{it.qty}" for it in items_raw)
        body = texts.NATIVE_PAYMENT_ADMIN_NOTIFY.format(
            order_id=order_id,
            total=f"{order.total:,}",
            items=item_lines or "—",
            first_name=escape(ship.get("first_name", "")),
            last_name=escape(ship.get("last_name", "")),
            phone=escape(ship.get("phone", "")),
            postal_code=escape(ship.get("postal_code", "")),
            address=escape(ship.get("address", "")),
        )
        await bot.send_message(chat_id=ADMIN_NATIVE_TARGET, text=body)
    except Exception:
        pass  # notification failure must not undo committed payment


@router.callback_query(F.data == "checkout:edit")
async def checkout_edit(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Checkout.editing)
    await edit_text(call, texts.EDIT_FIELD_PROMPT, kb.edit_field_picker_keyboard())


@router.callback_query(Checkout.editing, F.data.startswith("edit:"))
async def checkout_edit_field(call: CallbackQuery, state: FSMContext) -> None:
    """User picked which field to change. Route to that field's handler but
    flag the edit so the handler returns to the summary instead of advancing
    to the NEXT field."""
    field = _cb_data(call)[1]
    if field not in _EDIT_FIELD_DATA:
        await call.answer()
        return
    prompts = {
        "first_name": texts.NAME_PROMPT,
        "last_name": texts.LAST_NAME_PROMPT,
        "phone": texts.PHONE_PROMPT,
        "postal": texts.POSTAL_PROMPT,
        "address": texts.ADDRESS_PROMPT,
    }
    target = {
        "first_name": Checkout.first_name,
        "last_name": Checkout.last_name,
        "phone": Checkout.phone,
        "postal": Checkout.postal_code,
        "address": Checkout.address,
    }[field]
    await state.update_data(editing_field=field)  # flag → self-contained loop
    await state.set_state(target)
    await track_prompt(call, state)
    await edit_text(call, prompts[field], kb.checkout_step_keyboard())


# ------------------------------------------------------------------- payment
@router.message(Payment.awaiting_receipt, F.photo)
async def payment_photo(message: Message, state: FSMContext, db: SessionManager) -> None:
    data = await state.get_data()
    order_id = data.get("order_id")
    if not order_id:
        await state.clear()
        await message.answer(texts.ERROR_GENERIC, reply_markup=kb.pad_start())
        return
    if not message.photo:
        return
    photo = message.photo[-1]
    async with db.session() as session:
        order = await purchase.order_awaiting_payment(session, order_id)
        if order is None or message.from_user is None or order.user_id != message.from_user.id:
            await state.clear()
            await message.answer(texts.ERROR_GENERIC, reply_markup=kb.pad_start())
            return
        if order.payment_method != "c2c":
            await message.answer(texts.PAYMENT_PHOTO_REJECTED)
            return
        # enforce the 2-attempt limit up front (count = rows in payment_receipts)
        remaining = await purchase.receipt_attempts_remaining(session, order_id)
        if remaining <= 0:
            note = texts.RECEIPT_LIMIT_REACHED
            contact = get_settings().admin_contact_label
            if contact:
                note += ": " + escape(contact)
            await state.clear()
            await message.answer(note, reply_markup=kb.pad_start())
            return
        await purchase.save_receipt(
            session,
            order_id=order_id,
            file_id=photo.file_id,
            unique_id=photo.file_unique_id,
        )
    msg = texts.RECEIPT_SUBMITTED
    if remaining > 0:
        msg += "\n" + texts.RECEIPT_ATTEMPTS_LEFT.format(remaining=max(0, remaining - 1))
    await message.answer(msg)
    await _notify_admins(message=message, db=db, order_id=order_id)


@router.message(Payment.awaiting_receipt)
async def payment_not_photo(message: Message, state: FSMContext) -> None:
    await message.answer(texts.PAYMENT_PHOTO_REJECTED)


@router.callback_query(F.data.startswith("payment:resubmit:"))
async def payment_resubmit(call: CallbackQuery, state: FSMContext, db: SessionManager) -> None:
    """Customer re-submits a receipt for a rejected order → back to photo state.

    Ownership and status guards run BEFORE any mutation or notification.
    """
    if call.data is None or call.from_user is None:
        return
    try:
        order_id = int(_cb_data(call)[2])
    except (IndexError, TypeError, ValueError):
        await call.answer(texts.RESUBMIT_UNAVAILABLE, show_alert=True)
        return
    async with db.session() as session:
        order = await session.get(Order, order_id)
        if (
            order is None
            or order.user_id != call.from_user.id
            or order.status != purchase.STATUS_REJECTED
            or order.payment_method != "c2c"
        ):
            await call.answer(texts.RESUBMIT_UNAVAILABLE, show_alert=True)
            return

        # already at the 2-photo limit: refuse to re-enter the photo state
        if await purchase.receipt_attempts_remaining(session, order_id) <= 0:
            await call.answer(texts.RESUBMIT_UNAVAILABLE, show_alert=True)
            return
        resubmitted = await purchase.resubmit_receipt(session, order_id)
        if resubmitted is None:
            await call.answer(texts.RESUBMIT_UNAVAILABLE, show_alert=True)
            return
    settings = get_settings()
    await state.set_state(Payment.awaiting_receipt)
    await state.update_data(order_id=order_id)
    await call.answer()
    await _notify_admins_resubmit(call, db, order_id)
    await edit_text(
        call,
        _payment_prompt(),
        kb.payment_prompt_keyboard(card=settings.card_number),
    )


@router.callback_query(F.data == kb.PAYMENT_CANCEL)
async def payment_cancel(call: CallbackQuery, state: FSMContext, db: SessionManager) -> None:
    """«انصراف» on the payment screen: cancel the pending order, clear the FSM,
    and return home. The cart was already drained at checkout; an order left in
    'new' is simply never paid."""
    data = await state.get_data()
    order_id = data.get("order_id")
    if order_id and call.from_user is not None:
        async with db.session() as session:
            order = await session.get(Order, order_id)
            if order is not None and order.user_id == call.from_user.id:
                with contextlib.suppress(purchase.BadTransition):
                    await purchase.cancel_pending_payment(session, order_id)

    await state.clear()
    await call.answer()
    await edit_text(call, texts.FLOW_CANCELLED, kb.pad_start())


def _payment_prompt() -> str:
    """Payment instructions + a support line pointing at the admin, so the
    customer can reach a human directly if the transfer stalls."""
    settings = get_settings()
    instructions = texts.PAYMENT_INSTRUCTIONS.format(
        card=settings.card_number, holder=settings.card_holder
    )
    contact = settings.admin_contact_label
    support = texts.SUPPORT_LINE.format(contact=contact) if contact else ""
    return f"{instructions}\n\n{support}" if support else instructions


async def _notify_admins_resubmit(call: CallbackQuery, db: SessionManager, order_id: int) -> None:
    """Tell every admin the customer is re-submitting a receipt for an order."""
    bot = call.bot
    if bot is None:
        return
    settings = get_settings()
    async with db.session() as session:
        order = await session.get(Order, order_id)
        if order is None:
            return
        user = await session.get(User, order.user_id)
    display = (user.display_name if user else None) or f"tg:{order.user_id}"
    body = texts.ADMIN_RESUBMIT_NOTIFY.format(
        order_id=order.id, total=order.total, user=escape(display)
    )
    for admin_id in settings.admin_ids:
        with contextlib.suppress(Exception):
            await bot.send_message(chat_id=admin_id, text=body)


async def _notify_admins(message: Message, db: SessionManager, order_id: int) -> None:
    """Notify every admin about a newly submitted receipt (with the photo)."""
    bot = message.bot
    if bot is None:
        return
    settings = get_settings()
    async with db.session() as session:
        order = await session.get(Order, order_id)
        if order is None:
            return
        user = await session.get(User, order.user_id)
        items = await purchase.get_order_items(session, order_id)
    ship = order.shipping or {}
    display = (user.display_name if user else None) or f"tg:{order.user_id}"
    item_rows: list[str] = []
    for it in items:
        spec = f"{escape(it.weight or '—')}g"
        if it.grind:
            grind_label = (
                texts.PRODUCT_GRIND_WHOLE if it.grind == "whole" else texts.PRODUCT_GRIND_GROUND
            )
            spec += f", {grind_label}"
        item_rows.append(f"• {escape(it.name)} ×{it.qty} ({spec})")
    item_lines = "\n".join(item_rows)
    body = (
        f"{texts.ADMIN_PAYMENT_NOTIFY.format(order_id=order.id, total=order.total)}\n"
        f"کاربر: {escape(display)}\n"
        f"نام: {escape(ship.get('first_name', ''))} {escape(ship.get('last_name', ''))}\n"
        f"موبایل: {escape(ship.get('phone', ''))}\n"
        f"کد پستی: {escape(ship.get('postal_code', ''))}\n"
        f"آدرس: {escape(ship.get('address', ''))}\n\n"
        f"اقلام:\n{item_lines}"
    )
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    b = InlineKeyboardBuilder()
    b.button(text=texts.ADMIN_APPROVE, callback_data=f"admin:pay:app:{order_id}")
    b.button(text=texts.ADMIN_REJECT, callback_data=f"admin:pay:rej:{order_id}")
    receipt_row = await _last_receipt_row(db, order_id)
    receipt_file_id = receipt_row.file_id if receipt_row else None
    for admin_id in sorted(settings.admin_ids):
        try:
            if receipt_file_id:
                sent = await bot.send_photo(
                    chat_id=admin_id,
                    photo=receipt_file_id,
                    caption=body,
                    reply_markup=b.as_markup(),
                )
            else:
                sent = await bot.send_message(
                    chat_id=admin_id,
                    text=body,
                    reply_markup=b.as_markup(),
                )
            if sent and getattr(sent, "message_id", None):
                async with db.session() as session:
                    await purchase.record_receipt_delivery(
                        session,
                        order_id=order_id,
                        admin_id=admin_id,
                        message_id=sent.message_id,
                        receipt_id=receipt_row.id if receipt_row else None,
                    )
        except Exception:
            # Receipt already saved; a failed notify shouldn't crash the handler.
            pass


async def _last_receipt_row(db: SessionManager, order_id: int) -> PaymentReceipt | None:
    from sqlalchemy import select

    async with db.session() as session:
        res = await session.scalar(
            select(PaymentReceipt)
            .where(PaymentReceipt.order_id == order_id)
            .order_by(PaymentReceipt.id.desc())
            .limit(1)
        )
        return res if isinstance(res, PaymentReceipt) else None


async def _last_receipt(db: SessionManager, order_id: int) -> str | None:
    row = await _last_receipt_row(db, order_id)
    return row.file_id if row else None


# ------------------------------------------------------------ order tracking
def _status_label(status: str) -> str:
    return texts.STATUS_LABELS.get(status, status)


@router.callback_query(F.data == kb.MENU_ORDERS)
@router.callback_query(F.data == "my:orders")
async def my_orders(call: CallbackQuery, db: SessionManager) -> None:
    """«📋 سفارش‌های من» — list the caller's orders with a جزئیات entry."""
    async with db.session() as session:
        orders = await purchase.list_user_orders(session, call.from_user.id)
    if not orders:
        await edit_text(call, texts.ORDERS_LIST_EMPTY, kb.pad_start())
        return
    rows = [{"id": o.id, "status": o.status, "total": o.total} for o in orders]
    lines = [f"#{o.id} — <b>{_status_label(o.status)}</b> — {o.total:,} ریال" for o in orders]
    body = texts.ORDERS_LIST_TITLE + "\n\n" + "\n".join(lines)
    await edit_text(call, body, kb.customer_orders_keyboard(rows))


@router.callback_query(F.data.startswith("my:detail:"))
async def my_order_detail(call: CallbackQuery, db: SessionManager) -> None:
    """Order detail with items, shipping snapshot, payment status, and the
    full timeline from order_events, plus the latest tracking note."""
    if call.data is None:
        return
    order_id = int(call.data.split(":")[2])
    async with db.session() as session:
        order = await session.get(Order, order_id)
        if order is None or order.user_id != call.from_user.id:
            await call.answer(texts.NOT_FOUND, show_alert=True)
            return
        items = await purchase.get_order_items(session, order_id)
        events = await purchase.get_order_events(session, order_id)
        receipts = await purchase.receipt_count(session, order_id)
    ship = order.shipping or {}
    created = order.created_at
    date_str = created.strftime("%Y-%m-%d %H:%M") if created else texts.ORDERS_EMPTY_LINE
    item_rows: list[str] = []
    for it in items:
        spec = f"{escape(it.weight or '—')}g"
        if it.grind:
            grind_label = (
                texts.PRODUCT_GRIND_WHOLE if it.grind == "whole" else texts.PRODUCT_GRIND_GROUND
            )
            spec += f", {grind_label}"
        item_rows.append(f"• {escape(it.name)} ×{it.qty} ({spec}) — {it.price:,} ریال")
    item_lines = "\n".join(item_rows) or texts.ORDERS_EMPTY_LINE

    # status line: never overwrite the admin's paid/confirmed/done labels into
    # unset areas. The status label may be "paid" (payment approved) which is
    # not in ORDER_STATUSES — show it via STATUS_LABELS, not as a transition.
    status = _status_label(order.status)
    note = order.tracking_note
    status_line = texts.TRACKING_NOTE_LINE.format(status=status, note=note) if note else status

    timeline = "\n".join(_timeline_line(e.event, e.note, e.created_at) for e in events)
    body = (
        f"{texts.ORDERS_DETAIL_TITLE.format(order_id=order.id)}\n"
        f"وضعیت: <b>{escape(status_line)}</b>\n"
        f"{texts.ORDERS_DATE_LINE.format(date=date_str)}\n\n"
        f"{texts.ORDERS_ITEMS_TITLE}\n{item_lines}\n\n"
        f"{texts.ORDERS_SHIPPING_TITLE}\n"
        f"{escape(ship.get('first_name', ''))} {escape(ship.get('last_name', ''))}\n"
        f"{escape(ship.get('phone', ''))}\n"
        f"{escape(ship.get('postal_code', ''))}\n"
        f"{escape(ship.get('address', ''))}\n\n"
        f"{texts.TIMELINE_TITLE}\n{timeline}"
    )
    # receipts: tie to limit display
    past_limit = receipts >= 2
    await edit_text(call, body, kb.order_detail_keyboard(order.id, past_limit=past_limit))


def _timeline_line(event: str, note: str | None, created: datetime) -> str:
    """One human-readable timeline row with a Persian label + note."""
    label = _timeline_label(event)
    when = created.strftime("%m-%d %H:%M") if created else ""
    if note:
        return f"• {label} — {escape(note)} ({when})"
    return f"• {label} ({when})"


def _timeline_label(event: str) -> str:
    if event in texts.EVENT_LABELS:
        return texts.EVENT_LABELS[event]
    if event.startswith("status:"):
        return _status_label(event.split(":", 1)[1])
    return event
