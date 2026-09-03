"""Inline keyboard builders.

Callback-data policy (ASCII + short so every payload is well under the 64-byte
limit): ``prefix:action:id``. No Persian text in callback payloads.

Product-detail selection embeds the pending selection in callback data so the
keyboard stays stateless and re-renders the SAME message on every tap
(edit-in-place). Format:

    pd:<product_id>:<weight>:<grind_key>:<qty>

grind_key is ``w`` (whole bean) or ``g`` (ground). weight is the chosen variant
string (e.g. ``250``). qty is an int.
"""

from __future__ import annotations

from typing import Any

from aiogram.types import CopyTextButton, InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app import texts
from app.config import get_settings

# --- main (customer) menu ---
MENU_CATALOG = "menu:catalog"
MENU_CART = "menu:cart"
MENU_ORDERS = "menu:orders"
MENU_HELP = "menu:help"

# bottom-row navigation (customer)
BACK_CATALOG = "nav:back:catalog"  # product detail → catalog
BACK_CART = "cart:back"  # checkout steps → cancel FSM, re-render cart
BACK_HOME = "nav:home"
PAYMENT_CANCEL = "payment:cancel"  # payment step → cancel pending order, home

# bottom-row navigation (admin)
ADMIN_BACK_MENU = "admin:menu"

PAGE_SIZE = 5


def pad_start() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="☕ مشاهده محصولات", callback_data=MENU_CATALOG)
    kb.button(text="🛒 سبد خرید", callback_data=MENU_CART)
    kb.button(text="📋 سفارش‌های من", callback_data=MENU_ORDERS)
    kb.button(text="❓ راهنما", callback_data=MENU_HELP)
    kb.adjust(2)
    btn = kb.as_markup()
    return btn


def help_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="☕ مشاهده محصولات", callback_data=MENU_CATALOG)
    kb.button(text=texts.CUSTOMER_MENU, callback_data=BACK_HOME)
    kb.adjust(1)
    return kb.as_markup()


def catalog_page(
    products: list[dict[str, Any]], page: int, total_pages: int
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for p in products:
        name = p["name"]
        if len(name) > 22:
            name = name[:21] + "…"
        kb.button(text=f"☕ {name}", callback_data=f"product:view:{p['id']}")
    kb.adjust(1)
    if total_pages > 1:
        nav = InlineKeyboardBuilder()
        if page > 1:
            nav.button(text="‹ قبلی", callback_data=f"catalog:page:{page - 1}")
        nav.button(text=f"{page}/{total_pages}", callback_data="catalog:noop")
        if page < total_pages:
            nav.button(text="بعدی ›", callback_data=f"catalog:page:{page + 1}")
        nav.adjust(3)
        kb.attach(nav)
    kb.row(InlineKeyboardButton(text=texts.BACK_TO_MENU, callback_data=BACK_HOME))
    return kb.as_markup()


def product_detail(
    pid: int,
    weights: list[Any],
    weight: str,
    qty: int,
    max_qty: int = 20,
) -> InlineKeyboardMarkup:
    """Explicit-rows keyboard (no cumulative ``adjust``).

    Rows:
      weights — 3 per row; qty — [➖][n][➕];
      add-to-cart — full width; back — full width.
    """
    kb = InlineKeyboardBuilder()
    # weight rows — up to 3 per row, one explicit row per chunk
    width = 3
    for i in range(0, len(weights), width):
        kb.row(*[_weight_button(pid, w, weight, qty) for w in weights[i : i + width]])

    # qty row — minus, number, plus (EXACTLY this order)
    kb.row(
        InlineKeyboardButton(text="−", callback_data=f"pd:{pid}:{weight}:{max(1, qty - 1)}"),
        InlineKeyboardButton(text=f"{qty}", callback_data="pd:noop"),
        InlineKeyboardButton(text="+", callback_data=f"pd:{pid}:{weight}:{min(max_qty, qty + 1)}"),
    )

    # action rows — each full width on its own row
    kb.row(
        InlineKeyboardButton(
            text="🛒 " + texts.ADD_TO_CART, callback_data=f"cart:add:{pid}:{weight}:{qty}"
        )
    )
    kb.row(InlineKeyboardButton(text=texts.BACK_TO_CATALOG, callback_data=BACK_CATALOG))
    return kb.as_markup()


def _weight_button(pid: int, w: Any, weight: str, qty: int) -> InlineKeyboardButton:
    mark = "☑" if str(w) == weight else ""
    return InlineKeyboardButton(text=f"{mark} {w}g", callback_data=f"pd:{pid}:{w}:{qty}")


def _item_cb(prefix: str, cart_item_id: int) -> str:
    return f"{prefix}:{cart_item_id}"


def cart_view(items: list[dict[str, Any]], total: int, empty: bool) -> InlineKeyboardMarkup:
    """Cart — THREE rows per item: label, quantity controls, and delete."""
    kb = InlineKeyboardBuilder()
    if empty:
        kb.row(InlineKeyboardButton(text="🏠 مشاهده محصولات", callback_data=MENU_CATALOG))
        return kb.as_markup()
    for item in items:
        if item.get("grind_key") or item.get("grind"):
            gkey = item.get("grind_key")
            grind = (
                texts.PRODUCT_GRIND_WHOLE
                if gkey == "w" or item.get("grind") == "whole"
                else texts.PRODUCT_GRIND_GROUND
            )
            label = f"{item['qty']} × {item['name']} ({item['weight']}g, {grind})"
        else:
            label = f"{item['qty']} × {item['name']} ({item['weight']}g)"
        if len(label) > 30:
            label = label[:29] + "…"
        # Row A — full-width label (tap is a noop)
        kb.row(InlineKeyboardButton(text=label, callback_data=f"cart:item:{item['id']}"))
        # Quantity controls stay in visual order: [−][تعداد][+].
        kb.row(
            InlineKeyboardButton(text="−", callback_data=_back_cb("dec", item["id"])),
            InlineKeyboardButton(text=str(item["qty"]), callback_data=f"cart:noop:{item['id']}"),
            InlineKeyboardButton(text="+", callback_data=_back_cb("inc", item["id"])),
        )
        kb.row(InlineKeyboardButton(text="🗑 حذف", callback_data=_back_cb("rem", item["id"])))
    kb.row(
        InlineKeyboardButton(
            text=texts.CART_TOTAL.format(total=f"{total:,}"), callback_data="cart:noop"
        )
    )
    kb.row(InlineKeyboardButton(text=f"✅ {texts.CHECKOUT}", callback_data="cart:checkout"))
    kb.row(InlineKeyboardButton(text=texts.BACK_TO_CATALOG, callback_data=BACK_CATALOG))
    return kb.as_markup()


def _back_cb(action: str, cart_item_id: int) -> str:
    return f"cart:{action}:{cart_item_id}"


# --- customer order tracking (O1) ------------------------------------------
def customer_orders_keyboard(orders: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for o in orders:
        status = texts.STATUS_LABELS.get(o["status"], o["status"])
        label = f"#{o['id']} — {status}"
        if len(label) > 40:
            label = label[:39] + "…"
        kb.row(InlineKeyboardButton(text=label, callback_data=f"my:detail:{o['id']}"))
    kb.row(InlineKeyboardButton(text=texts.ORDERS_LIST_REFRESH, callback_data="my:orders"))
    kb.row(InlineKeyboardButton(text=texts.BACK_TO_MENU, callback_data=BACK_HOME))
    return kb.as_markup()


def order_detail_keyboard(
    order_id: int,
    past_limit: bool = False,
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text=texts.ORDERS_LIST_REFRESH, callback_data=f"my:detail:{order_id}")
    )
    kb.row(InlineKeyboardButton(text=texts.BACK_TO_MY_ORDERS, callback_data=MENU_ORDERS))
    kb.row(InlineKeyboardButton(text=texts.BACK_TO_MENU, callback_data=BACK_HOME))
    return kb.as_markup()


def checkout_step_keyboard() -> InlineKeyboardMarkup:
    """Inline back button on each message-based checkout field prompt."""
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text=texts.BACK_TO_CART, callback_data=BACK_CART))
    return kb.as_markup()


def checkout_summary_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.CONFIRM_ORDER, callback_data="checkout:confirm")
    kb.button(text=texts.EDIT_ORDER, callback_data="checkout:edit")
    kb.button(text=texts.BACK_TO_CART, callback_data=BACK_CART)
    kb.adjust(1)
    return kb.as_markup()


def edit_field_picker_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.REVIEW_FIELD_NAME, callback_data="edit:first_name")
    kb.button(text=texts.REVIEW_FIELD_LAST, callback_data="edit:last_name")
    kb.button(text=texts.REVIEW_FIELD_PHONE, callback_data="edit:phone")
    kb.button(text=texts.REVIEW_FIELD_POSTAL, callback_data="edit:postal")
    kb.button(text=texts.REVIEW_FIELD_ADDRESS, callback_data="edit:address")
    kb.adjust(2)
    kb.row(InlineKeyboardButton(text=texts.BACK_TO_CART, callback_data=BACK_CART))
    return kb.as_markup()


def payment_prompt_keyboard(card: str | None = None) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if card:
        # copy_text buttons don't fire callbacks — one-tap copy of the card.
        kb.button(text="📋 کپی شماره کارت", copy_text=CopyTextButton(text=card))
    kb.row(InlineKeyboardButton(text=texts.CANCEL_ACTION, callback_data=PAYMENT_CANCEL))
    return kb.as_markup()


def payment_choice_keyboard(order_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🏦 کارت به کارت", callback_data=f"payment:c2c:{order_id}")
    settings = get_settings()
    token = settings.bale_provider_token
    has_test_token = token and token.startswith("TEST:")
    if settings.bale_payment_sandbox or has_test_token:
        kb.button(text="🏦 پرداخت با کیف پول بله", callback_data=f"payment:native:{order_id}")
    kb.button(text=texts.CANCEL_ACTION, callback_data=PAYMENT_CANCEL)
    kb.adjust(1)
    return kb.as_markup()


def native_payment_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text=texts.CANCEL_ACTION, callback_data=PAYMENT_CANCEL))
    return kb.as_markup()


# --- admin keyboard primitives ---
ADMIN_PRODUCTS = "admin:products"
ADMIN_ADD_PRODUCT = "admin:add_product"
ADMIN_CUSTOMERS = "admin:customers"
ADMIN_CUSTOMERS_EXPORT = "admin:customers:export"
ADMIN_ORDERS = "admin:orders"
ADMIN_BROADCAST = "admin:broadcast"


def admin_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.ADMIN_PRODUCTS, callback_data=ADMIN_PRODUCTS)
    kb.button(text=texts.ADMIN_ADD_PRODUCT, callback_data=ADMIN_ADD_PRODUCT)
    kb.button(text=texts.ADMIN_CUSTOMERS, callback_data=ADMIN_CUSTOMERS)
    kb.button(text=texts.ADMIN_ORDERS, callback_data=ADMIN_ORDERS)
    kb.button(text=texts.ADMIN_BROADCAST, callback_data=ADMIN_BROADCAST)
    kb.adjust(1)
    return kb.as_markup()


def admin_broadcast_confirm_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ تأیید و ارسال", callback_data="admin:broadcast:confirm")
    kb.button(text=texts.ADMIN_CANCEL, callback_data="admin:broadcast:cancel")
    kb.adjust(2)
    return kb.as_markup()


def admin_broadcast_cancel_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.ADMIN_CANCEL, callback_data="admin:broadcast:cancel")
    return kb.as_markup()


def admin_products_keyboard(
    products: list[dict[str, Any]], page: int = 1, total_pages: int = 1
) -> InlineKeyboardMarkup:
    """Admin product list — one product per row, prev/next nav when it grows
    past one page, then the fixed action rows (never merged into a product
    row)."""
    kb = InlineKeyboardBuilder()
    for p in products:
        tag = "🟢" if p["active"] else "⚪"
        kb.row(
            InlineKeyboardButton(
                text=f"{tag} {p['name']}",
                callback_data=f"admin:prod:{p['id']}:view",
            )
        )
    if total_pages > 1:
        nav = InlineKeyboardBuilder()
        if page > 1:
            nav.button(text="‹ قبلی", callback_data=f"admin:plist:page:{page - 1}")
        nav.button(text=f"{page}/{total_pages}", callback_data="admin:plist:noop")
        if page < total_pages:
            nav.button(text="بعدی ›", callback_data=f"admin:plist:page:{page + 1}")
        nav.adjust(3)
        kb.attach(nav)
    kb.row(InlineKeyboardButton(text="➕ افزودن محصول", callback_data=ADMIN_ADD_PRODUCT))
    kb.row(InlineKeyboardButton(text=texts.BACK_ADMIN, callback_data=ADMIN_BACK_MENU))
    return kb.as_markup()


def admin_product_detail_keyboard(pid: int, active: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="✏️ ویرایش نام", callback_data=f"admin:edit:{pid}:name"))
    kb.row(
        InlineKeyboardButton(
            text="✏️ ویرایش توضیحات",
            callback_data=f"admin:edit:{pid}:description",
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="✏️ ویرایش موجودی کل",
            callback_data=f"admin:edit:{pid}:stock",
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="✏️ ویرایش قیمت هر کیلو",
            callback_data=f"admin:edit:{pid}:price",
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="✏️ ویرایش رزرو ادمین",
            callback_data=f"admin:edit:{pid}:admin_held",
        )
    )
    kb.row(InlineKeyboardButton(text="✏️ ویرایش وزن‌ها", callback_data=f"admin:edit:{pid}:weights"))
    kb.row(
        InlineKeyboardButton(
            text="✏️ ویرایش مارک‌آپ بسته‌ها",
            callback_data=f"admin:edit:{pid}:markups",
        )
    )
    kb.row(
        InlineKeyboardButton(
            text=("⏸ غیرفعال کن" if active else "▶️ فعال کن"),
            callback_data=f"admin:prod:{pid}:toggle",
        )
    )
    kb.row(InlineKeyboardButton(text="🗑 حذف (نرم)", callback_data=f"admin:prod:{pid}:delete"))
    kb.row(InlineKeyboardButton(text="‹ بازگشت به لیست محصولات", callback_data=ADMIN_PRODUCTS))
    kb.row(InlineKeyboardButton(text=texts.BACK_ADMIN, callback_data=ADMIN_BACK_MENU))
    return kb.as_markup()


def admin_product_confirm_delete_keyboard(pid: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text="🗑 بله، حذف شود",
            callback_data=f"admin:prod:{pid}:delete_confirm",
        ),
        InlineKeyboardButton(
            text=texts.ADMIN_CANCEL,
            callback_data=f"admin:prod:{pid}:view",
        ),
    )
    kb.row(InlineKeyboardButton(text="‹ بازگشت به لیست محصولات", callback_data=ADMIN_PRODUCTS))
    return kb.as_markup()


def admin_customer_detail_keyboard(tg_id: int, is_blocked: bool = False) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text="📦 سفارش‌های این مشتری",
            callback_data=f"admin:uorders:{tg_id}",
        )
    )
    if is_blocked:
        kb.row(
            InlineKeyboardButton(
                text=texts.USER_UNBLOCK,
                callback_data=f"admin:unblock:{tg_id}",
            )
        )
    else:
        kb.row(
            InlineKeyboardButton(
                text=texts.USER_BLOCK,
                callback_data=f"admin:block:{tg_id}",
            )
        )
    kb.row(InlineKeyboardButton(text=texts.BACK_TO_ADMIN_CUSTOMERS, callback_data=ADMIN_CUSTOMERS))
    kb.row(InlineKeyboardButton(text=texts.BACK_ADMIN, callback_data=ADMIN_BACK_MENU))
    return kb.as_markup()


def admin_customer_orders_keyboard(
    tg_id: int,
    orders: list[dict[str, Any]],
    page: int = 1,
    total_pages: int = 1,
) -> InlineKeyboardMarkup:
    """Admin view of a customer's order history with pagination."""
    kb = InlineKeyboardBuilder()
    for o in orders:
        status = texts.STATUS_LABELS.get(o["status"], o["status"])
        date_str = f" ({o['date']})" if o.get("date") else ""
        total_str = f" — {o['total']:,} ریال" if "total" in o else ""
        label = f"#{o['id']} — {status}{total_str}{date_str}"
        if len(label) > 40:
            label = label[:39] + "…"
        kb.row(InlineKeyboardButton(text=label, callback_data=f"admin:order:{o['id']}"))
    if total_pages > 1:
        nav = InlineKeyboardBuilder()
        if page > 1:
            nav.button(text="‹ قبلی", callback_data=f"admin:uorders:{tg_id}:page:{page - 1}")
        nav.button(text=f"{page}/{total_pages}", callback_data=f"admin:uorders:{tg_id}:noop")
        if page < total_pages:
            nav.button(text="بعدی ›", callback_data=f"admin:uorders:{tg_id}:page:{page + 1}")
        nav.adjust(3)
        kb.attach(nav)
    kb.row(
        InlineKeyboardButton(
            text=texts.BACK_TO_ADMIN_CUSTOMER,
            callback_data=f"admin:user:{tg_id}",
        )
    )
    kb.row(InlineKeyboardButton(text=texts.BACK_ADMIN, callback_data=ADMIN_BACK_MENU))
    return kb.as_markup()


def admin_customers_keyboard(
    customers: list[dict[str, Any]],
    page: int = 1,
    total_pages: int = 1,
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for c in customers:
        user_id = c.get("tg_id", c.get("platform_user_id"))
        label = c["display_name"] or user_id
        kb.button(text=f"👥 {label}", callback_data=f"admin:user:{user_id}")
    kb.adjust(1)
    if total_pages > 1:
        nav = InlineKeyboardBuilder()
        if page > 1:
            nav.button(text="‹ قبلی", callback_data=f"admin:clist:page:{page - 1}")
        nav.button(text=f"{page}/{total_pages}", callback_data="admin:clist:noop")
        if page < total_pages:
            nav.button(text="بعدی ›", callback_data=f"admin:clist:page:{page + 1}")
        nav.adjust(3)
        kb.attach(nav)
    kb.row(
        InlineKeyboardButton(
            text=texts.ADMIN_CUSTOMER_SEARCH_BUTTON,
            callback_data="admin:customer_search",
        )
    )
    kb.row(
        InlineKeyboardButton(
            text=texts.ADMIN_CUSTOMERS_EXPORT_BUTTON,
            callback_data=ADMIN_CUSTOMERS_EXPORT,
        )
    )
    kb.row(InlineKeyboardButton(text=texts.BACK_ADMIN, callback_data=ADMIN_BACK_MENU))
    return kb.as_markup()


def admin_customer_search_keyboard(
    customers: list[dict[str, Any]], query: str, page: int = 1, total_pages: int = 1
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for customer in customers:
        label = customer.get("display_name") or f"tg:{customer['tg_id']}"
        kb.row(
            InlineKeyboardButton(
                text=f"👥 {label}",
                callback_data=f"admin:user:{customer['tg_id']}",
            )
        )
    if total_pages > 1:
        nav = InlineKeyboardBuilder()
        if page > 1:
            nav.button(text="‹ قبلی", callback_data=f"admin:csearch:page:{page - 1}")
        nav.button(text=f"{page}/{total_pages}", callback_data="admin:csearch:noop")
        if page < total_pages:
            nav.button(text="بعدی ›", callback_data=f"admin:csearch:page:{page + 1}")
        nav.adjust(3)
        kb.attach(nav)
    kb.row(
        InlineKeyboardButton(
            text=texts.ADMIN_CUSTOMER_SEARCH_BUTTON,
            callback_data="admin:customer_search",
        )
    )
    kb.row(
        InlineKeyboardButton(
            text=texts.ADMIN_CUSTOMER_SEARCH_BACK,
            callback_data=ADMIN_CUSTOMERS,
        )
    )
    return kb.as_markup()


def admin_customer_search_empty_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text=texts.ADMIN_CUSTOMER_SEARCH_BACK,
            callback_data=ADMIN_CUSTOMERS,
        )
    )
    return kb.as_markup()


def admin_customer_search_cancel_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text=texts.ADMIN_CUSTOMER_SEARCH_BACK,
            callback_data=ADMIN_CUSTOMERS,
        )
    )
    return kb.as_markup()


# --- admin customer search --------------------------------------------------


def admin_customer_search_prompt_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text=texts.ADMIN_CUSTOMER_SEARCH_BACK,
            callback_data=ADMIN_CUSTOMERS,
        )
    )
    return kb.as_markup()


def admin_orders_keyboard(
    orders: list[dict[str, Any]],
    page: int = 1,
    total_pages: int = 1,
    status: str | None = None,
) -> InlineKeyboardMarkup:
    """Admin order list — one order per row, paginated, with a status filter
    row on top (O1/A1: query only the page, never all orders)."""
    kb = InlineKeyboardBuilder()
    filter_opts = (
        (None, "همه"),
        ("new", "در انتظار"),
        ("payment_rejected", "رد شده"),
        ("confirmed", "تأیید"),
        ("shipped", "ارسال"),
        ("done", "تحویل"),
    )
    filter_row: list[InlineKeyboardButton] = []
    for value, label in filter_opts:
        text = f"• {label}" if (status or None) == value else label
        cb = "admin:ofilter" if value is None else f"admin:ofilter:{value}"
        filter_row.append(InlineKeyboardButton(text=text, callback_data=cb))
    # 6 filters won't fit one screen row on phones — pack 3 + 3 so nothing wraps.
    kb.row(*filter_row[:3])
    kb.row(*filter_row[3:])
    for o in orders:
        kb.row(
            InlineKeyboardButton(
                text=f"#{o['id']} — {o['status']}",
                callback_data=f"admin:order:{o['id']}",
            )
        )
    if total_pages > 1:
        nav = InlineKeyboardBuilder()
        suffix = f":{status}" if status else ""
        if page > 1:
            nav.button(text="‹ قبلی", callback_data=f"admin:olist:page:{page - 1}{suffix}")
        nav.button(text=f"{page}/{total_pages}", callback_data="admin:olist:noop")
        if page < total_pages:
            nav.button(text="بعدی ›", callback_data=f"admin:olist:page:{page + 1}{suffix}")
        nav.adjust(3)
        kb.attach(nav)
    kb.row(InlineKeyboardButton(text=texts.BACK_ADMIN, callback_data=ADMIN_BACK_MENU))
    return kb.as_markup()


def admin_order_detail_keyboard(oid: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="وضعیت جدید", callback_data=f"admin:ostatus:{oid}")
    kb.button(text=texts.ADMIN_APPROVE, callback_data=f"admin:pay:app:{oid}")
    kb.button(text=texts.ADMIN_REJECT, callback_data=f"admin:pay:rej:{oid}")
    kb.button(text="✏️ ثبت توضیح وضعیت", callback_data=f"admin:note:{oid}")
    kb.row(InlineKeyboardButton(text=texts.BACK_TO_ADMIN_ORDERS, callback_data=ADMIN_ORDERS))
    kb.row(InlineKeyboardButton(text=texts.BACK_ADMIN, callback_data=ADMIN_BACK_MENU))
    return kb.as_markup()


def admin_status_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for s in ("new", "confirmed", "shipped", "done", "cancelled"):
        label = texts.STATUS_LABELS.get(s, s)
        kb.button(text=label, callback_data=f"admin:setstatus:{s}")
    kb.adjust(2)
    kb.row(InlineKeyboardButton(text=texts.ADMIN_CANCEL, callback_data="admin:order:back"))
    return kb.as_markup()


def admin_confirm_keyboard(action: str, oid: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.ADMIN_FINAL_CONFIRM, callback_data=f"admin:pay:final:{action}:{oid}")
    kb.button(text=texts.ADMIN_CANCEL, callback_data=f"admin:pay:cancel:{oid}")
    kb.adjust(2)
    kb.row(InlineKeyboardButton(text=texts.BACK_ADMIN, callback_data=ADMIN_BACK_MENU))
    return kb.as_markup()
