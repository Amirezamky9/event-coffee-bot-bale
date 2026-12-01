"""Admin-only flows: product CRUD, customers, orders, payment approval.

Access control is a hard allowlist from env (``TELEGRAM_ADMIN_IDS``). A
dedicated router-level filter rejects non-admins; every sensitive handler
asserts the allowlist as well.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import tempfile
from collections.abc import Sequence
from html import escape
from pathlib import Path
from typing import Any

from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import select

from app import keyboards as kb
from app import texts
from app.config import get_settings
from app.db.engine import SessionManager
from app.db.models import Order, Product, User
from app.edit_utils import cleanup_prompt, edit_caption, edit_text, send_prompt, track_prompt
from app.services import accounts, bale_client, broadcast, products, purchase
from app.states import (
    BroadcastState,
    CustomerSearch,
    ProductAdd,
    ProductEdit,
    RejectReason,
    TrackingNote,
)
from app.validation import (
    calculate_package_availability,
    calculate_package_price,
    parse_package_markups,
    parse_package_weights,
    parse_price_per_kg,
    parse_reserve_grams,
    parse_weight_grams,
    validate_reject_reason,
)

logger = logging.getLogger(__name__)

router = Router()
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")

_SEARCH_CANCEL_WORDS = {"بازگشت", "انصراف", "/cancel"}
_SEARCH_PAGE_SIZE = 5


def _is_search_cancel(value: str) -> bool:
    return value.strip().lower() in _SEARCH_CANCEL_WORDS


def _customer_search_body(rows: Sequence[dict[str, Any]], query: str) -> str:
    title = texts.ADMIN_CUSTOMER_SEARCH_RESULT_TITLE.format(query=escape(query))
    lines = "\n".join(
        texts.ADMIN_CUSTOMER_SEARCH_RESULT_LINE.format(
            display_name=escape(row.get("display_name") or f"tg:{row['tg_id']}"),
            phone=escape(row.get("phone") or "—"),
            order_count=row["order_count"],
        )
        for row in rows
    )
    return f"{title}\n\n{lines}"


async def _send_customer_search_cancel(
    message: Message, state: FSMContext, db: SessionManager
) -> None:
    await cleanup_prompt(message, state=state)
    await state.clear()
    body, markup = await _admin_customers_content(db)
    await message.answer(f"{texts.FLOW_CANCELLED}\n\n{body}", reply_markup=markup)


def _admin_customers_body(rows: Sequence[dict[str, Any]]) -> str:
    if not rows:
        return texts.CUSTOMERS_EMPTY
    return "👥 مشتریان\n\n" + "\n".join(
        texts.CUSTOMER_LINE.format(
            display_name=escape(c.get("display_name") or f"tg:{c['tg_id']}"),
            phone=escape(c.get("phone") or "—"),
            order_count=c["order_count"],
        )
        for c in rows
    )


async def _admin_customers_content(
    db: SessionManager, page: int = 1
) -> tuple[str, InlineKeyboardMarkup]:
    async with db.session() as session:
        rows, page, total_pages = await accounts.list_customers_paged(
            session, page, page_size=accounts.CUSTOMERS_PAGE_SIZE
        )
    return _admin_customers_body(rows), kb.admin_customers_keyboard(rows, page, total_pages)


async def _show_admin_customer_search(
    call: CallbackQuery, db: SessionManager, query: str, page: int = 1
) -> None:
    async with db.session() as session:
        rows, page, total_pages = await accounts.search_customers_paged(
            session, query, page, page_size=_SEARCH_PAGE_SIZE
        )
    if not rows:
        await edit_text(
            call,
            texts.ADMIN_CUSTOMER_SEARCH_NO_RESULTS,
            kb.admin_customer_search_empty_keyboard(),
        )
        return
    await edit_text(
        call,
        _customer_search_body(rows, query),
        kb.admin_customer_search_keyboard(rows, query, page, total_pages),
    )


@router.callback_query(F.data == "admin:customer_search")
async def admin_customer_search_start(call: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    await state.set_state(CustomerSearch.awaiting_query)
    await track_prompt(call, state)
    await edit_text(call, texts.ADMIN_CUSTOMER_SEARCH_PROMPT)


@router.message(StateFilter(CustomerSearch.awaiting_query), F.text.in_(_SEARCH_CANCEL_WORDS))
async def admin_customer_search_cancel(
    message: Message, state: FSMContext, db: SessionManager
) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        await cleanup_prompt(message, state=state)
        await state.clear()
        await message.answer(texts.ERROR_NOT_ADMIN)
        return
    await _send_customer_search_cancel(message, state, db)


@router.message(StateFilter(CustomerSearch.awaiting_query))
async def admin_customer_search_query(
    message: Message, state: FSMContext, db: SessionManager
) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        await cleanup_prompt(message, state=state)
        await state.clear()
        await message.answer(texts.ERROR_NOT_ADMIN)
        return
    query = _text_of(message)
    if not query:
        await send_prompt(message, state, texts.ADMIN_CUSTOMER_SEARCH_INVALID)
        return
    await cleanup_prompt(message, state=state)
    await state.update_data(customer_search_query=query)
    async with db.session() as session:
        rows, page, total_pages = await accounts.search_customers_paged(
            session, query, 1, page_size=_SEARCH_PAGE_SIZE
        )
    if not rows:
        await message.answer(
            texts.ADMIN_CUSTOMER_SEARCH_NO_RESULTS,
            reply_markup=kb.admin_customer_search_empty_keyboard(),
        )
        return
    await message.answer(
        _customer_search_body(rows, query),
        reply_markup=kb.admin_customer_search_keyboard(rows, query, page, total_pages),
    )


@router.callback_query(F.data == "admin:csearch:noop")
async def admin_customer_search_noop(call: CallbackQuery) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    await call.answer()


@router.callback_query(F.data.startswith("admin:csearch:page:"))
async def admin_customer_search_page(
    call: CallbackQuery, db: SessionManager, state: FSMContext
) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    parts = _cb_data(call)
    if len(parts) != 4 or not parts[3].isdigit():
        await call.answer(texts.NOT_FOUND, show_alert=True)
        return
    data = await state.get_data()
    query = data.get("customer_search_query")
    if not isinstance(query, str) or not query.strip():
        await call.answer(texts.NOT_FOUND, show_alert=True)
        return
    await _show_admin_customer_search(call, db, query, int(parts[3]))


# --- access control ---------------------------------------------------------
def _is_admin(user_id: int | None) -> bool:
    if user_id is None:
        return False
    return get_settings().is_admin(user_id)


def _text_of(message: Message) -> str:
    return (message.text or "").strip()


def _cb_data(call: CallbackQuery) -> list[str]:
    return (call.data or "").split(":")


async def _deny(call: CallbackQuery) -> None:
    await call.answer(texts.ERROR_NOT_ADMIN, show_alert=True)


async def _edit_payment_confirmation(
    call: CallbackQuery, text: str, markup: InlineKeyboardMarkup | None
) -> None:
    if getattr(getattr(call, "message", None), "photo", None):
        await edit_caption(call, text, markup)
    else:
        await edit_text(call, text, markup)


@router.message(Command("admin"))
async def admin_entry(message: Message) -> None:
    """Reachable entry to the admin panel (discoverable via /admin)."""
    if message.from_user is None or not _is_admin(message.from_user.id):
        await message.answer(texts.ERROR_NOT_ADMIN)
        return
    await message.answer(texts.ADMIN_MENU, reply_markup=kb.admin_menu())


def _product_detail_body(product: Product) -> str:
    avail = product.available_grams
    c_weights = product.canonical_weights
    pkg_lines: list[str] = []
    for w in c_weights:
        markup = product.get_markup(w)
        price = calculate_package_price(product.base_price_per_kg, w, markup_percent=markup)
        count, rem = calculate_package_availability(avail, w)
        rem_txt = f" (+{rem}g باقی‌مانده)" if rem > 0 else ""
        markup_txt = f" (مارک‌آپ: {markup}٪)" if markup > 0 else ""
        pkg_lines.append(f"  • {w}g: {price:,} ریال{markup_txt} — قابل فروش: {count} بسته{rem_txt}")

    pkg_section = "\n".join(pkg_lines) if pkg_lines else "  • تعریف نشده"

    return (
        f"📦 <b>{escape(product.name)}</b>\n\n"
        f"{escape(product.description or '')}\n\n"
        f"💰 قیمت پایه هر کیلوگرم: {product.base_price_per_kg:,} ریال\n"
        f"⚖️ موجودی کل فیزیکی: {product.stock_grams:,} گرم\n"
        f"🔒 رزرو دستی مدیر: {product.admin_held_grams:,} گرم\n"
        f"🛒 در انتظار پرداخت (سفارش‌ها): {product.order_reserved_grams:,} گرم\n"
        f"✅ فروخته‌شده قطعی: {product.sold_grams:,} گرم\n"
        f"🟢 ظرفیت آزاد قابل فروش: {avail:,} گرم\n\n"
        f"📦 بسته‌بندی‌ها و موجودی قابل سفارش:\n"
        f"{pkg_section}\n\n"
        f"وضعیت: {'🟢 فعال' if product.active else '⚪ غیرفعال'}"
    )


def _order_detail_body(
    order: Order,
    items: Sequence[Any],
    events: Sequence[Any],
    user: User | None,
    receipt_count: int = 0,
) -> str:
    ship = order.shipping or {}
    item_rows: list[str] = []
    for it in items:
        spec = f"{escape(it.weight or '—')}g"
        if it.grind:
            grind_label = (
                texts.PRODUCT_GRIND_WHOLE if it.grind == "whole" else texts.PRODUCT_GRIND_GROUND
            )
            spec += f", {grind_label}"
        price_val = getattr(it, "unit_price", None) or it.price
        item_rows.append(f"• {escape(it.name)} ×{it.qty} ({spec}) {price_val:,} ریال")
    item_lines = "\n".join(item_rows)
    ev_lines = "\n".join(
        f"• {_admin_event_label(e.event)}" + (f" — {escape(e.note)}" if e.note else "")
        for e in events
    )
    note_line = ""
    if order.tracking_note:
        note_line = (
            f"📦 وضعیت: {escape(_order_status_key(order.status))} — {escape(order.tracking_note)}\n"
        )
    created = order.created_at
    date_str = created.strftime("%Y-%m-%d %H:%M") if created else texts.ORDERS_EMPTY_LINE
    receipt_line = f"🧾 فیش پرداخت: {receipt_count} عدد ثبت شده\n" if receipt_count > 0 else ""
    return (
        f"🧾 سفارش #{order.id}\n"
        f"وضعیت: {escape(_order_status_key(order.status))}\n"
        f"{texts.ORDERS_DATE_LINE.format(date=date_str)}\n"
        f"مبلغ: {order.total:,} ریال\n"
        f"{receipt_line}\n"
        f"{note_line}"
        f"مشتری: {escape((user.display_name if user else None) or str(order.user_id))}\n"
        f"نام: {escape(ship.get('first_name', ''))} {escape(ship.get('last_name', ''))}\n"
        f"موبایل: {escape(ship.get('phone', ''))}\n"
        f"آدرس: {escape(ship.get('address', ''))}\n\n"
        f"اقلام:\n{item_lines}\n\n"
        f"رویدادها:\n{ev_lines or '—'}"
    )


# Message-based admin edit/add/status steps: a plain «بازگشت»/«انصراف» cancels
# the FSM back to the exact admin context (product detail / order detail / menu).
@router.message(
    StateFilter(ProductAdd, ProductEdit, RejectReason, TrackingNote, BroadcastState),
    F.text.in_({"بازگشت", "انصراف", "/cancel"}),
)
async def admin_cancel_by_text(
    message: Message, state: FSMContext, db: SessionManager | None = None
) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        await cleanup_prompt(message, state=state)
        await state.clear()
        await message.answer(texts.ERROR_NOT_ADMIN)
        return
    data = await state.get_data()
    pid = data.get("edit_product_id") or data.get("product_id")
    oid = data.get("pending_reject_order_id") or data.get("status_order_id") or data.get("order_id")
    await cleanup_prompt(message, state=state)
    await state.clear()

    if pid and db:
        async with db.session() as session:
            product = await products.get(session, pid)
            if product is not None:
                body = f"{texts.FLOW_CANCELLED}\n\n{_product_detail_body(product)}"
                markup = kb.admin_product_detail_keyboard(pid, product.active)
                await message.answer(body, reply_markup=markup)
                return

    if oid and db:
        async with db.session() as session:
            order = await session.get(Order, oid)
            if order is not None:
                items = await purchase.get_order_items(session, oid)
                events = await purchase.get_order_events(session, oid)
                receipts = await purchase.receipt_count(session, oid)
                user = await session.get(User, order.user_id)
                body = (
                    f"{texts.FLOW_CANCELLED}\n\n"
                    f"{_order_detail_body(order, items, events, user, receipt_count=receipts)}"
                )
                markup = kb.admin_order_detail_keyboard(oid)
                await message.answer(body, reply_markup=markup)
                return

    await message.answer(texts.FLOW_CANCELLED, reply_markup=kb.admin_menu())


@router.callback_query(F.data == "admin:menu")
async def admin_menu(call: CallbackQuery) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    await edit_text(call, texts.ADMIN_MENU, kb.admin_menu())


# --- products list ----------------------------------------------------------
def _admin_products_markup(
    objs: Sequence[Product], page: int, total_pages: int
) -> InlineKeyboardMarkup:
    data = [{"id": p.id, "name": p.name, "active": p.active} for p in objs]
    return kb.admin_products_keyboard(data, page=page, total_pages=total_pages)


async def _show_admin_products(call: CallbackQuery, db: SessionManager, page: int = 1) -> None:
    async with db.session() as session:
        objs, page, total_pages = await products.list_paged(session, page)
    if not objs:
        await edit_text(call, texts.PRODUCT_LIST_EMPTY, kb.admin_products_keyboard([], 1, 1))
        return
    body = "📦 محصولات\n\n" + "\n".join(
        ("🟢" if p.active else "⚪") + " " + escape(str(p.name)) for p in objs
    )
    await edit_text(call, body, _admin_products_markup(objs, page, total_pages))


@router.callback_query(F.data == "admin:products")
async def admin_products_list(call: CallbackQuery, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    await _show_admin_products(call, db, 1)


@router.callback_query(F.data.startswith("admin:plist:page:"))
async def admin_products_page(call: CallbackQuery, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    page = int(_cb_data(call)[3])
    await _show_admin_products(call, db, page)


@router.callback_query(F.data == "admin:plist:noop")
async def admin_products_noop(call: CallbackQuery) -> None:
    await call.answer()


# --- product detail / edit / toggle / delete --------------------------------
@router.callback_query(F.data.startswith("admin:prod:"))
async def admin_product_detail(call: CallbackQuery, state: FSMContext, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    parts = _cb_data(call)
    pid = int(parts[2])
    action = parts[3] if len(parts) > 3 else "view"
    async with db.session() as session:
        product = await products.get(session, pid)
        if product is None:
            await edit_text(call, texts.NOT_FOUND, kb.admin_menu())
            return
        if action == "toggle":
            await products.set_active(session, pid, not product.active)
        elif action == "delete":
            confirm_body = texts.ADMIN_CONFIRM_DELETE_PRODUCT.format(name=escape(product.name))
            await edit_text(call, confirm_body, kb.admin_product_confirm_delete_keyboard(pid))
            await call.answer()
            return
        elif action == "delete_confirm":
            await products.delete(session, pid)
        product = await products.get(session, pid)
        if product is not None:
            body = _product_detail_body(product)
            await edit_text(call, body, kb.admin_product_detail_keyboard(pid, product.active))
    await call.answer()


@router.callback_query(F.data.startswith("admin:edit:"))
async def admin_product_edit_start(call: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    parts = _cb_data(call)
    pid, field = int(parts[2]), parts[3]
    await state.update_data(edit_product_id=pid, edit_field=field)
    await state.set_state(ProductEdit.value)
    prompt = {
        "name": "نام جدید:",
        "description": "توضیحات جدید:",
        "stock": "موجودی کل جدید انبار (مثلاً ۱۰ کیلوگرم یا 10000):",
        "price": "قیمت پایه هر ۱۰۰۰ گرم (ریال):",
        "admin_held": "بافر رزرو دستی جدید مدیر (گرم یا /skip):",
        "weights": "وزن‌های جدید بسته‌بندی (با کاما مثلاً 250, 500, 1000):",
        "markups": "درصد مارک‌آپ بسته‌ها (مثلاً ۱۵ یا برای هر بسته جداگانه ۱۵، ۱۰، ۰ یا /skip):",
    }.get(field, "مقدار جدید:")
    prompt += texts.ADMIN_CANCEL_HINT
    await track_prompt(call, state)
    await edit_text(call, prompt, kb=None)


@router.message(StateFilter(ProductEdit.value))
async def admin_product_edit_value(message: Message, state: FSMContext, db: SessionManager) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        return
    data = await state.get_data()
    pid = data.get("edit_product_id")
    field = data.get("edit_field")
    if pid is None or field is None:
        await cleanup_prompt(message, state=state)
        await state.clear()
        return
    raw = _text_of(message)
    async with db.session() as session:
        product = await products.get(session, pid)
        if product is None:
            await cleanup_prompt(message, state=state)
            await message.answer(texts.NOT_FOUND)
            await state.clear()
            return
        if field == "name":
            if not raw:
                await send_prompt(message, state, texts.NAME_EMPTY)
                return
            product.name = raw
        elif field == "description":
            product.description = None if raw.lower() == "/skip" else raw
        elif field == "price":
            try:
                base_price = parse_price_per_kg(raw)
            except ValueError:
                await send_prompt(message, state, texts.PRICE_INVALID)
                return
            product.base_price_per_kg = base_price
            product.is_canonical = True
        elif field == "stock":
            try:
                stock = parse_weight_grams(raw, allow_zero=True)
                allocated = (
                    product.admin_held_grams + product.sold_grams + product.order_reserved_grams
                )
                if stock < allocated:
                    raise ValueError("Stock cannot be less than current allocations")
            except ValueError:
                await send_prompt(message, state, texts.STOCK_INVALID)
                return
            product.stock_grams = stock
            product.is_canonical = True
        elif field == "admin_held":
            try:
                held = parse_reserve_grams(raw, max_stock_grams=product.stock_grams)
                allocated_non_held = product.sold_grams + product.order_reserved_grams
                if held + allocated_non_held > product.stock_grams:
                    raise ValueError("Admin held exceeds available unallocated stock")
            except ValueError:
                await send_prompt(message, state, texts.RESERVE_INVALID)
                return
            product.admin_held_grams = held
            product.is_canonical = True
        elif field == "weights":
            try:
                parsed_weights = parse_package_weights(raw, max_stock_grams=product.stock_grams)
            except ValueError:
                await send_prompt(message, state, texts.WEIGHTS_INVALID)
                return
            product.weight_variants = list(parsed_weights)
            product.is_canonical = True
        elif field == "markups":
            try:
                weights = product.canonical_weights
                parsed_markups = parse_package_markups(raw, weights)
            except ValueError:
                await send_prompt(message, state, texts.MARKUPS_INVALID)
                return
            product.package_markups = {str(k): v for k, v in parsed_markups.items()}
            product.is_canonical = True
        await session.commit()
    await cleanup_prompt(message, state=state)
    await state.clear()
    await message.answer(texts.PRODUCT_UPDATED, reply_markup=kb.admin_menu())


# --- add product (FSM) ------------------------------------------------------
@router.callback_query(F.data == "admin:add_product")
async def add_product_start(call: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    await state.set_state(ProductAdd.name)
    await track_prompt(call, state)
    await edit_text(call, texts.PRODUCT_NAME_PROMPT + texts.ADMIN_CANCEL_HINT, kb=None)


@router.message(StateFilter(ProductAdd.name))
async def add_product_name(message: Message, state: FSMContext) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        return
    name = _text_of(message)
    if not name:
        await send_prompt(message, state, texts.NAME_EMPTY)
        return
    await state.update_data(name=name)
    await state.set_state(ProductAdd.stock)
    await send_prompt(message, state, texts.PRODUCT_STOCK_PROMPT)


@router.message(StateFilter(ProductAdd.stock))
async def add_product_stock(message: Message, state: FSMContext) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        return
    raw = _text_of(message)
    try:
        stock_grams = parse_weight_grams(raw, allow_zero=False)
    except ValueError:
        await send_prompt(message, state, texts.STOCK_INVALID)
        return
    await state.update_data(stock_grams=stock_grams)
    await state.set_state(ProductAdd.price)
    await send_prompt(message, state, texts.PRODUCT_PRICE_PROMPT)


@router.message(StateFilter(ProductAdd.price))
async def add_product_price(message: Message, state: FSMContext) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        return
    raw = _text_of(message)
    try:
        price_per_kg = parse_price_per_kg(raw)
    except ValueError:
        await send_prompt(message, state, texts.PRICE_INVALID)
        return
    await state.update_data(base_price_per_kg=price_per_kg)
    await state.set_state(ProductAdd.weights)
    await send_prompt(message, state, texts.PRODUCT_WEIGHTS_PROMPT)


@router.message(StateFilter(ProductAdd.weights))
async def add_product_weights(message: Message, state: FSMContext) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        return
    raw = _text_of(message)
    data = await state.get_data()
    stock_grams = data.get("stock_grams")
    try:
        parsed_weights = parse_package_weights(raw, max_stock_grams=stock_grams)
    except ValueError:
        await send_prompt(message, state, texts.WEIGHTS_INVALID)
        return
    await state.update_data(weights=parsed_weights)
    await state.set_state(ProductAdd.markups)
    await send_prompt(message, state, texts.PRODUCT_MARKUPS_PROMPT)


@router.message(StateFilter(ProductAdd.markups))
async def add_product_markups(message: Message, state: FSMContext) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        return
    raw = _text_of(message)
    data = await state.get_data()
    weights = data.get("weights") or []
    try:
        parsed_markups = parse_package_markups(raw, weights)
    except ValueError:
        await send_prompt(message, state, texts.MARKUPS_INVALID)
        return
    await state.update_data(package_markups=parsed_markups)
    await state.set_state(ProductAdd.admin_held)
    await send_prompt(message, state, texts.PRODUCT_ADMIN_HELD_PROMPT)


@router.message(StateFilter(ProductAdd.admin_held))
async def add_product_admin_held(message: Message, state: FSMContext) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        return
    raw = _text_of(message)
    data = await state.get_data()
    stock_grams = data.get("stock_grams", 10_000_000)
    try:
        held_grams = parse_reserve_grams(raw, max_stock_grams=stock_grams)
    except ValueError:
        await send_prompt(message, state, texts.RESERVE_INVALID)
        return
    await state.update_data(admin_held_grams=held_grams)
    await state.set_state(ProductAdd.image)
    await send_prompt(message, state, texts.PRODUCT_IMAGE_PROMPT)


@router.message(StateFilter(ProductAdd.image), F.text == "/skip")
async def add_product_image_skip(message: Message, state: FSMContext, db: SessionManager) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        return
    await _finish_add_product(message, state, db, image_url=None)


@router.message(StateFilter(ProductAdd.image), F.photo)
async def add_product_image_photo(message: Message, state: FSMContext, db: SessionManager) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        return
    if message.photo is None:
        return
    photo = message.photo[-1]
    await _finish_add_product(message, state, db, image_url=photo.file_id)


@router.message(StateFilter(ProductAdd.image))
async def add_product_image_other(message: Message, state: FSMContext) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        return
    await send_prompt(message, state, texts.IMAGE_REQUIRED)


async def _finish_add_product(
    message: Message,
    state: FSMContext,
    db: SessionManager,
    image_url: str | None,
) -> None:
    await cleanup_prompt(message, state=state)
    data = await state.get_data()
    async with db.session() as session:
        await products.create(
            session,
            name=data["name"],
            description=data.get("description"),
            base_price_per_kg=data.get("base_price_per_kg", 1_000_000),
            stock_grams=data.get("stock_grams", 0),
            admin_held_grams=data.get("admin_held_grams", 0),
            weights=data.get("weights") or [],
            package_markups=data.get("package_markups") or {},
            grind=False,
            image_url=image_url,
        )
    await state.clear()
    await message.answer(
        texts.PRODUCT_CREATED.format(name=data["name"]), reply_markup=kb.admin_menu()
    )


# --- customers --------------------------------------------------------------
@router.callback_query(F.data.startswith("admin:user:"))
async def admin_customer_detail(call: CallbackQuery, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    parts = _cb_data(call)
    if len(parts) < 3 or not parts[2].isdigit():
        await call.answer(texts.NOT_FOUND, show_alert=True)
        return
    tg_id = int(parts[2])
    async with db.session() as session:
        user = await session.get(User, tg_id)
        if user is None:
            await edit_text(call, texts.NOT_FOUND, kb.admin_menu())
            return
    status_line = ""
    if user.is_blocked:
        status_line = "\n" + texts.USER_BLOCKED_STATUS.format(
            rejection_count=user.rejection_count or 0
        )
    body = (
        f"👤 مشتری\n"
        f"ID: {user.tg_id}\n"
        f"نام: {escape(user.display_name or '—')}\n"
        f"@username: {escape(user.username or '—')}\n"
        f"موبایل: {escape(user.phone or '—')}\n"
        f"کد پستی: {escape(user.postal_code or '—')}\n"
        f"آدرس: {escape(user.address or '—')}{status_line}"
    )
    await edit_text(
        call, body, kb.admin_customer_detail_keyboard(tg_id, is_blocked=bool(user.is_blocked))
    )


@router.callback_query(F.data.startswith("admin:unblock:"))
async def admin_unblock_user(call: CallbackQuery, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    parts = _cb_data(call)
    if len(parts) < 3 or not parts[2].isdigit():
        await call.answer(texts.NOT_FOUND, show_alert=True)
        return
    tg_id = int(parts[2])
    async with db.session() as session:
        await accounts.reset_rejection(session, tg_id)
        await accounts.set_blocked(session, tg_id, False)
        user = await session.get(User, tg_id)
    if user is None:
        await edit_text(call, texts.NOT_FOUND, kb.admin_menu())
        return
    status_line = ""
    body = (
        f"👤 مشتری\n"
        f"ID: {user.tg_id}\n"
        f"نام: {escape(user.display_name or '—')}\n"
        f"@username: {escape(user.username or '—')}\n"
        f"موبایل: {escape(user.phone or '—')}\n"
        f"کد پستی: {escape(user.postal_code or '—')}\n"
        f"آدرس: {escape(user.address or '—')}{status_line}"
    )
    await edit_text(
        call,
        texts.USER_UNBLOCKED + "\n\n" + body,
        kb.admin_customer_detail_keyboard(tg_id, is_blocked=False),
    )
    await call.answer()


@router.callback_query(F.data.startswith("admin:block:"))
async def admin_block_user(call: CallbackQuery, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    parts = _cb_data(call)
    if len(parts) < 3 or not parts[2].isdigit():
        await call.answer(texts.NOT_FOUND, show_alert=True)
        return
    tg_id = int(parts[2])
    async with db.session() as session:
        await accounts.set_blocked(session, tg_id, True)
        user = await session.get(User, tg_id)
    if user is None:
        await edit_text(call, texts.NOT_FOUND, kb.admin_menu())
        return
    status_line = "\n" + texts.USER_BLOCKED_STATUS.format(rejection_count=user.rejection_count or 0)
    body = (
        f"👤 مشتری\n"
        f"ID: {user.tg_id}\n"
        f"نام: {escape(user.display_name or '—')}\n"
        f"@username: {escape(user.username or '—')}\n"
        f"موبایل: {escape(user.phone or '—')}\n"
        f"کد پستی: {escape(user.postal_code or '—')}\n"
        f"آدرس: {escape(user.address or '—')}{status_line}"
    )
    await edit_text(
        call,
        texts.USER_BLOCKED + "\n\n" + body,
        kb.admin_customer_detail_keyboard(tg_id, is_blocked=True),
    )
    await call.answer()


@router.callback_query(F.data.startswith("admin:uorders:"))
async def admin_customer_orders_router(call: CallbackQuery, db: SessionManager) -> None:
    """Handle customer orders list, page navigation, and noop callbacks."""
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    parts = _cb_data(call)
    # Formats:
    # admin:uorders:<tg_id>
    # admin:uorders:<tg_id>:noop
    # admin:uorders:<tg_id>:page:<page>
    if len(parts) < 3 or not parts[2].isdigit():
        await call.answer(texts.NOT_FOUND, show_alert=True)
        return
    tg_id = int(parts[2])
    if len(parts) > 3 and parts[3] == "noop":
        await call.answer()
        return
    page = 1
    if len(parts) > 4 and parts[3] == "page" and parts[4].isdigit():
        page = int(parts[4])
    await _show_admin_customer_orders(call, db, tg_id=tg_id, page=page)


async def admin_customer_orders(call: CallbackQuery, db: SessionManager) -> None:
    """Direct callable handler for first page of customer orders."""
    await admin_customer_orders_router(call, db)


async def admin_customer_orders_page(call: CallbackQuery, db: SessionManager) -> None:
    """Direct callable handler for paged customer orders."""
    await admin_customer_orders_router(call, db)


async def admin_customer_orders_noop(call: CallbackQuery) -> None:
    """Direct callable handler for noop callback on customer orders."""
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    await call.answer()


async def _show_admin_customer_orders(
    call: CallbackQuery, db: SessionManager, tg_id: int, page: int = 1
) -> None:
    async with db.session() as session:
        user = await session.get(User, tg_id)
        if user is None:
            await edit_text(call, texts.NOT_FOUND, kb.admin_menu())
            return
        orders, page, total_pages = await purchase.list_orders_paged(
            session, page=page, user_id=tg_id
        )
    user_label = user.display_name or f"tg:{user.tg_id}"
    if not orders:
        body = f"📦 سفارش‌های مشتری {escape(user_label)}\n\n{texts.ORDERS_EMPTY}"
        markup = kb.admin_customer_orders_keyboard(tg_id, [], page=1, total_pages=1)
        await edit_text(call, body, markup)
        return

    data = []
    lines = []
    for o in orders:
        st = _order_status_key(o.status)
        date_str = o.created_at.strftime("%Y-%m-%d %H:%M") if o.created_at else ""
        data.append({"id": o.id, "status": o.status, "total": o.total, "date": date_str})
        lines.append(f"• #{o.id} — <b>{st}</b> — {o.total:,} ریال ({date_str})")

    body = f"📦 سفارش‌های مشتری {escape(user_label)}\n\n" + "\n".join(lines)
    markup = kb.admin_customer_orders_keyboard(tg_id, data, page, total_pages)
    await edit_text(call, body, markup)


@router.callback_query(F.data == "admin:customers")
async def admin_customers(call: CallbackQuery, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    await _show_admin_customers(call, db, 1)


@router.callback_query(F.data == "admin:customers:export")
async def admin_customers_export(call: CallbackQuery, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    await call.answer()
    tmp_path: Path | None = None
    try:
        async with db.session() as session:
            xlsx_bytes = await accounts.export_customers_xlsx(
                session, admin_tg_id=call.from_user.id
            )
        with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp:
            tmp.write(xlsx_bytes)
            tmp_path = Path(tmp.name)
        await bale_client.get_client().send_document(
            chat_id=call.from_user.id,
            document=tmp_path,
            filename="event_coffee_customers.xlsx",
            caption=texts.ADMIN_CUSTOMERS_EXPORT_SUCCESS,
        )
    except Exception:
        logger.exception("Admin customer export failed")
        if call.message:
            await call.message.answer(texts.ERROR_GENERIC)
        elif call.bot:
            await call.bot.send_message(chat_id=call.from_user.id, text=texts.ERROR_GENERIC)
    finally:
        if tmp_path and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


@router.callback_query(F.data == "admin:clist:noop")
async def admin_customers_noop(call: CallbackQuery) -> None:
    await call.answer()


@router.callback_query(F.data.startswith("admin:clist:page:"))
async def admin_customers_page(call: CallbackQuery, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    page = int(_cb_data(call)[3])
    await _show_admin_customers(call, db, page)


async def _show_admin_customers(call: CallbackQuery, db: SessionManager, page: int = 1) -> None:
    async with db.session() as session:
        rows, page, total_pages = await accounts.list_customers_paged(session, page)
    if not rows:
        await edit_text(call, texts.CUSTOMERS_EMPTY, kb.admin_menu())
        return
    body = "👥 مشتریان\n\n" + "\n".join(
        texts.CUSTOMER_LINE.format(
            display_name=escape(c.get("display_name") or f"tg:{c['tg_id']}"),
            phone=escape(c.get("phone") or "—"),
            order_count=c["order_count"],
        )
        for c in rows
    )
    await edit_text(call, body, kb.admin_customers_keyboard(rows, page, total_pages))


# --- orders ----------------------------------------------------------------------------
def _order_status_key(status: str) -> str:
    return texts.STATUS_LABELS.get(status, status)


def _admin_event_label(event: str) -> str:
    if event in texts.EVENT_LABELS:
        return texts.EVENT_LABELS[event]
    if event.startswith("status:"):
        return _order_status_key(event.split(":", 1)[1])
    return event


async def _show_admin_orders(
    call: CallbackQuery, db: SessionManager, page: int = 1, status: str | None = None
) -> None:
    async with db.session() as session:
        orders, page, total_pages = await purchase.list_orders_paged(session, page, status=status)
    data = [{"id": o.id, "status": _order_status_key(o.status)} for o in orders]
    if not data:
        # filtered empty vs truly empty — both fine to show the empty message
        await edit_text(call, texts.ORDERS_EMPTY, kb.admin_menu())
        return
    body = "📋 سفارش‌ها\n\n" + "\n".join(f"#{o.id} — {_order_status_key(o.status)}" for o in orders)
    await edit_text(call, body, kb.admin_orders_keyboard(data, page, total_pages, status))


@router.callback_query(F.data == "admin:orders")
async def admin_orders(call: CallbackQuery, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    await _show_admin_orders(call, db, 1)


@router.callback_query(F.data.startswith("admin:olist:page:"))
async def admin_orders_page(call: CallbackQuery, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    parts = _cb_data(call)
    page = int(parts[3])
    status = parts[4] if len(parts) > 4 else None
    await _show_admin_orders(call, db, page, status)


@router.callback_query(F.data == "admin:olist:noop")
async def admin_orders_noop(call: CallbackQuery) -> None:
    await call.answer()


@router.callback_query(F.data == "admin:ofilter")
async def admin_orders_filter_all(call: CallbackQuery, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    await _show_admin_orders(call, db, 1, None)


@router.callback_query(F.data.startswith("admin:ofilter:"))
async def admin_orders_filter(call: CallbackQuery, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    status = _cb_data(call)[2]
    await _show_admin_orders(call, db, 1, status)


@router.callback_query(F.data.startswith("admin:order:"))
async def admin_order_detail(call: CallbackQuery, state: FSMContext, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    parts = _cb_data(call)
    if parts[2] == "back":
        await edit_text(call, texts.ADMIN_MENU, kb.admin_menu())
        return
    oid = int(parts[2])
    await state.update_data(status_order_id=oid)
    async with db.session() as session:
        order = await session.get(Order, oid)
        if order is None:
            await edit_text(call, texts.NOT_FOUND, kb.admin_menu())
            return
        items = await purchase.get_order_items(session, oid)
        events = await purchase.get_order_events(session, oid)
        receipts = await purchase.receipt_count(session, oid)
        user = await session.get(User, order.user_id)
    body = _order_detail_body(order, items, events, user, receipt_count=receipts)
    await edit_text(call, body, kb.admin_order_detail_keyboard(oid))


# --- order status -----------------------------------------------------------------------
@router.callback_query(F.data.startswith("admin:ostatus"))
async def admin_status_menu(call: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    parts = _cb_data(call)
    if len(parts) < 3 or not parts[2].isdigit():
        return
    order_id = int(parts[2])
    await state.update_data(status_order_id=order_id)
    await edit_text(call, "تغییر وضعیت سفارش #" + str(order_id) + ":", kb.admin_status_keyboard())


@router.callback_query(F.data.startswith("admin:setstatus:"))
async def admin_set_status(call: CallbackQuery, state: FSMContext, db: SessionManager) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    data = await state.get_data()
    order_id = data.get("status_order_id")
    if order_id is None:
        await call.answer("ابتدا از جزئیات سفارش اقدام کنید", show_alert=True)
        return
    status = _cb_data(call)[2]
    async with db.session() as session:
        try:
            result = await purchase.change_status(session, order_id, status)
        except ValueError:
            await call.answer(texts.STATUS_CHANGED.format(status=status), show_alert=False)
            return
    if result is None:
        await call.answer(texts.NOT_FOUND, show_alert=True)
        return
    await call.answer()
    label = _order_status_key(status)
    await edit_text(call, texts.STATUS_CHANGED.format(status=label), kb.admin_menu())
    await _notify_customer_status(call, result)


# --- tracking note (O2) ------------------------------------------------------
@router.callback_query(F.data.startswith("admin:note:"))
async def admin_tracking_note_start(call: CallbackQuery, state: FSMContext) -> None:
    """«✏️ ثبت توضیح وضعیت» — prompt the admin for a free-text delivery note."""
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    oid = int(_cb_data(call)[2])
    await state.update_data(status_order_id=oid, pending_tracking_note=True)
    await state.set_state(TrackingNote.awaiting_note)
    await track_prompt(call, state)
    await edit_text(call, texts.ADMIN_TRACKING_NOTE_PROMPT + texts.ADMIN_CANCEL_HINT, kb=None)


@router.message(StateFilter(TrackingNote.awaiting_note))
async def admin_tracking_note_text(message: Message, state: FSMContext, db: SessionManager) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        return
    data = await state.get_data()
    order_id = data.get("status_order_id")
    if order_id is None:
        await cleanup_prompt(message, state=state)
        await state.clear()
        await message.answer(texts.ERROR_GENERIC, reply_markup=kb.admin_menu())
        return
    raw = _text_of(message)
    # «رد کردن» = save the status without a note
    if raw.lower() in ("رد کردن", "/skip"):
        raw = ""

    async with db.session() as session:
        result = await purchase.set_tracking_note(session, order_id, raw or None)
        if result is None:
            await cleanup_prompt(message, state=state)
            await state.clear()
            await message.answer(texts.NOT_FOUND, reply_markup=kb.admin_menu())
            return
    await cleanup_prompt(message, state=state)
    await state.clear()
    await message.answer(
        texts.STATUS_CHANGED.format(status="توضیح ثبت شد"), reply_markup=kb.admin_menu()
    )
    if raw:
        await _notify_customer_tracking(message, result, raw)


@router.callback_query(F.data.startswith("admin:pay:"))
async def admin_pay(call: CallbackQuery, state: FSMContext, db: SessionManager) -> None:
    """Two-stage approval: confirm prompt -> final decision (or cancel)."""
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    parts = _cb_data(call)
    # admin:pay:app|rej:<order_id>  OR  admin:pay:final:<app|rej>:<order_id>
    # OR admin:pay:cancel:<order_id>
    action = parts[2]
    if action == "app":
        confirm = kb.admin_confirm_keyboard("app", int(parts[3]))
        await _edit_payment_confirmation(call, texts.ADMIN_CONFIRM_APPROVE, confirm)
    elif action == "rej":
        confirm = kb.admin_confirm_keyboard("rej", int(parts[3]))
        await _edit_payment_confirmation(call, texts.ADMIN_CONFIRM_REJECT, confirm)
    elif action == "cancel":
        await edit_text(call, texts.ADMIN_MENU, kb.admin_menu())
    elif action == "final":
        decision = parts[3]
        oid = int(parts[4])
        if decision == "app":
            admin_id = call.from_user.id if call.from_user else 0
            admin_name = (
                (call.from_user.full_name or call.from_user.username or str(admin_id))
                if call.from_user
                else str(admin_id)
            )
            async with db.session() as session:
                try:
                    order = await purchase.mark_paid(session, oid, admin_id=admin_id)
                except (purchase.BadTransition, ValueError):
                    await call.answer(texts.PAYMENT_ALREADY_HANDLED, show_alert=True)
                    await edit_text(call, texts.ADMIN_MENU, kb.admin_menu())
                    return
            await _notify_customer(call, db, order, approved=True)
            await _sync_admin_receipt_messages(
                call.bot,
                db,
                order,
                approved=True,
                actor_id=admin_id,
                actor_name=admin_name,
            )
        elif decision == "rej":
            await state.set_state(RejectReason.awaiting_reason)
            await state.update_data(pending_reject_order_id=oid)
            body = texts.PAYMENT_REJECT_REASON_PROMPT + texts.ADMIN_CANCEL_HINT
            await track_prompt(call, state)
            await _edit_payment_confirmation(call, body, None)
    await call.answer()


@router.message(StateFilter(RejectReason.awaiting_reason))
async def reject_reason(message: Message, state: FSMContext, db: SessionManager) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        return
    data = await state.get_data()
    order_id = data.get("pending_reject_order_id")
    if order_id is None:
        await cleanup_prompt(message, state=state)
        await state.clear()
        await message.answer(texts.ERROR_GENERIC, reply_markup=kb.admin_menu())
        return
    reason_raw = _text_of(message)
    try:
        reason = validate_reject_reason(reason_raw)
    except ValueError:
        await send_prompt(message, state, texts.REJECT_REASON_INVALID)
        return
    admin_id = message.from_user.id if message.from_user else 0
    admin_name = (
        (message.from_user.full_name or message.from_user.username or str(admin_id))
        if message.from_user
        else str(admin_id)
    )
    async with db.session() as session:
        try:
            order = await purchase.reject_payment(session, order_id, reason, admin_id=admin_id)
        except (purchase.BadTransition, ValueError):
            await cleanup_prompt(message, state=state)
            await state.clear()
            await message.answer(texts.PAYMENT_ALREADY_HANDLED, reply_markup=kb.admin_menu())
            return
        await accounts.increment_rejection(session, order.user_id)
    await cleanup_prompt(message, state=state)
    await state.clear()
    await message.answer(texts.REJECT_RECORDED, reply_markup=kb.admin_menu())
    await _notify_customer(message, db, order, approved=False, reason=reason)
    await _sync_admin_receipt_messages(
        message.bot,
        db,
        order,
        approved=False,
        actor_id=admin_id,
        actor_name=admin_name,
        reason=reason,
    )


def _render_receipt_sync_body(
    order: Order,
    *,
    approved: bool,
    actor_id: int,
    actor_name: str,
    timestamp_str: str,
    reason: str = "",
) -> str:
    status_str = "تأیید شد" if approved else "رد شد"
    sync_body = (
        f"سفارش #{order.id}\n"
        f"وضعیت: {status_str}\n"
        f"مدیر: {escape(actor_name)} ({actor_id})\n"
        f"زمان: {timestamp_str}"
    )
    if not approved and reason:
        sync_body += f"\nعلت رد: {escape(reason)}"
    return sync_body


async def _sync_admin_receipt_messages(
    bot: Any,
    db: SessionManager,
    order: Order,
    *,
    approved: bool,
    actor_id: int,
    actor_name: str,
    reason: str = "",
) -> None:
    """Disable buttons and update caption/text on all delivered admin receipt messages."""
    if bot is None:
        return
    async with db.session() as session:
        deliveries = await purchase.get_receipt_deliveries(session, order_id=order.id)
    if not deliveries:
        return

    now_utc = purchase._utcnow()
    timestamp_str = now_utc.strftime("%Y-%m-%d %H:%M UTC")
    sync_body = _render_receipt_sync_body(
        order,
        approved=approved,
        actor_id=actor_id,
        actor_name=actor_name,
        timestamp_str=timestamp_str,
        reason=reason,
    )

    for delivery in deliveries:
        try:
            if delivery.receipt_id:
                await bot.edit_message_caption(
                    chat_id=delivery.admin_id,
                    message_id=delivery.message_id,
                    caption=sync_body,
                    reply_markup=None,
                )
            else:
                await bot.edit_message_text(
                    chat_id=delivery.admin_id,
                    message_id=delivery.message_id,
                    text=sync_body,
                    reply_markup=None,
                )
            async with db.session() as session:
                await purchase.mark_delivery_synced(
                    session,
                    delivery.id,
                    actor_id=actor_id,
                    status=order.status,
                )
        except Exception:
            async with db.session() as session:
                await purchase.mark_delivery_failed(
                    session,
                    delivery.id,
                    actor_id=actor_id,
                    status=order.status,
                )


async def recover_unsynced_receipt_deliveries(
    bot: Any,
    db: SessionManager,
    *,
    order_id: int | None = None,
) -> int:
    """Retry syncing unsynced receipt deliveries by editing existing messages ONLY.

    Never calls send_message or send_photo. Returns count of successfully recovered deliveries.
    """
    if bot is None:
        return 0
    async with db.session() as session:
        unsynced = await purchase.get_unsynced_receipt_deliveries(session, order_id=order_id)
    if not unsynced:
        return 0

    now_utc = purchase._utcnow()
    timestamp_str = now_utc.strftime("%Y-%m-%d %H:%M UTC")
    recovered = 0

    for delivery, order in unsynced:
        approved = order.status in (purchase.STATUS_PAID, "confirmed", "shipped", "done")
        actor_id = delivery.final_actor_id or 0
        actor_name = str(actor_id) if actor_id else "مدیر"
        sync_body = _render_receipt_sync_body(
            order,
            approved=approved,
            actor_id=actor_id,
            actor_name=actor_name,
            timestamp_str=timestamp_str,
        )
        try:
            if delivery.receipt_id:
                await bot.edit_message_caption(
                    chat_id=delivery.admin_id,
                    message_id=delivery.message_id,
                    caption=sync_body,
                    reply_markup=None,
                )
            else:
                await bot.edit_message_text(
                    chat_id=delivery.admin_id,
                    message_id=delivery.message_id,
                    text=sync_body,
                    reply_markup=None,
                )
            async with db.session() as session:
                await purchase.mark_delivery_synced(
                    session,
                    delivery.id,
                    actor_id=actor_id,
                    status=order.status,
                )
            recovered += 1
        except Exception:
            async with db.session() as session:
                await purchase.mark_delivery_failed(
                    session,
                    delivery.id,
                    actor_id=actor_id,
                    status=order.status,
                )

    return recovered


async def _notify_customer_status(
    source: CallbackQuery | Message,
    order: Order,
) -> None:
    """Tell the customer their order status was updated."""
    bot = source.bot
    if bot is None:
        return
    label = _order_status_key(order.status)
    text = texts.ORDER_STATUS_NOTIFICATION.format(order_id=order.id, status=label)
    with contextlib.suppress(Exception):
        await bot.send_message(chat_id=order.user_id, text=text)


async def _notify_customer_tracking(
    source: CallbackQuery | Message,
    order: Order,
    note: str,
) -> None:
    """Tell the customer a new tracking note / code was attached."""
    bot = source.bot
    if bot is None or not note:
        return
    text = texts.ORDER_TRACKING_NOTIFICATION.format(order_id=order.id, note=escape(note))
    with contextlib.suppress(Exception):
        await bot.send_message(chat_id=order.user_id, text=text)


async def _notify_customer(
    source: CallbackQuery | Message,
    db: SessionManager,
    order: Order,
    *,
    approved: bool,
    reason: str = "",
) -> None:
    """Tell the customer the payment was approved or rejected."""
    bot = source.bot
    reply_markup = None
    if approved:
        text = texts.PAYMENT_APPROVED
    else:
        contact = get_settings().admin_contact_label
        contact_line = texts.SUPPORT_LINE.format(contact=contact) if contact else ""
        text = texts.PAYMENT_REJECTED.format(
            reason=escape(reason or "—"), contact_line=contact_line
        )
        resubmit = InlineKeyboardBuilder()
        resubmit.button(text=texts.RESUBMIT_RECEIPT, callback_data=f"payment:resubmit:{order.id}")
        reply_markup = resubmit.as_markup()
    with contextlib.suppress(Exception):
        # Customer may have blocked the bot; notify must not crash the admin flow.
        if bot is not None:
            await bot.send_message(chat_id=order.user_id, text=text, reply_markup=reply_markup)


# ── admin broadcast ─────────────────────────────────────────────────────────


@router.callback_query(F.data == "admin:broadcast")
async def admin_broadcast_start(call: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    await state.set_state(BroadcastState.waiting_for_message)
    await track_prompt(call, state)
    await edit_text(call, texts.ADMIN_BROADCAST_PROMPT, kb=None)


@router.message(StateFilter(BroadcastState.waiting_for_message))
async def admin_broadcast_receive(message: Message, state: FSMContext, db: SessionManager) -> None:
    if message.from_user is None or not _is_admin(message.from_user.id):
        return
    text = _text_of(message)
    if not text:
        await send_prompt(message, state, texts.NAME_EMPTY)
        return
    await state.update_data(broadcast_text=text)
    await state.set_state(BroadcastState.confirming)
    async with db.session() as session:
        rows = await session.execute(select(User.tg_id).distinct())
        count = len(rows.all())
    await send_prompt(
        message,
        state,
        texts.ADMIN_BROADCAST_CONFIRM.format(count=count, text=escape(text[:200])),
        kb.admin_broadcast_confirm_keyboard(),
    )


@router.callback_query(F.data == "admin:broadcast:confirm")
async def admin_broadcast_confirm(
    call: CallbackQuery, state: FSMContext, db: SessionManager
) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    data = await state.get_data()
    text = data.get("broadcast_text")
    if not text:
        await edit_text(call, texts.ERROR_GENERIC, kb.admin_menu())
        await state.clear()
        return
    await state.clear()

    async with db.session() as session:
        rows = await session.execute(select(User.tg_id).distinct())
        user_ids = [row[0] for row in rows.all()]

    if not user_ids:
        await edit_text(call, texts.ADMIN_BROADCAST_EMPTY, kb.admin_menu())
        return

    await edit_text(call, texts.ADMIN_BROADCAST_START.format(count=len(user_ids)))

    cancel_event = asyncio.Event()
    sent_count = 0

    async def _progress(idx: int, total: int) -> None:
        nonlocal sent_count
        sent_count = idx
        bot = call.bot
        if bot is None:
            return
        try:
            await bot.send_message(
                chat_id=call.from_user.id,
                text=texts.ADMIN_BROADCAST_PROGRESS.format(sent=idx, total=total),
            )
        except Exception:
            logger.exception("broadcast progress update failed for admin %s", call.from_user.id)

    async with db.session() as session:
        result = await broadcast.broadcast_text(
            session,
            call.bot,
            text,
            admin_id=call.from_user.id,
            cancel_event=cancel_event,
            progress_callback=_progress,
        )

    body = texts.ADMIN_BROADCAST_DONE.format(
        sent=result.sent,
        failed=result.failed,
        blocked=result.blocked,
    )
    if call.message:
        try:
            await call.message.answer(body, reply_markup=kb.admin_menu())
        except Exception:
            logger.exception("broadcast result message failed for admin %s", call.from_user.id)
    else:
        bot = call.bot
        if bot is not None:
            try:
                await bot.send_message(
                    chat_id=call.from_user.id,
                    text=body,
                    reply_markup=kb.admin_menu(),
                )
            except Exception:
                logger.exception("broadcast result message failed for admin %s", call.from_user.id)


@router.callback_query(F.data == "admin:broadcast:cancel")
async def admin_broadcast_cancel(call: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(call.from_user.id):
        await _deny(call)
        return
    await state.clear()
    await edit_text(call, texts.FLOW_CANCELLED, kb.admin_menu())
