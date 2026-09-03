"""Centralized Persian user-facing strings.

Keeping every string here makes copy reviewable and keeps handlers free of
scattered literals. Inline ``callback_data`` payloads stay in the keyboards
module (ASCII, namespaced), NOT here.
"""

from __future__ import annotations

WELCOME = (
    "☕ به فروشگاه قهوه EVENT خوش آمدید!\n\n"
    "انتخاب وزن بسته‌بندی، ثبت سفارش و مشاهده وضعیت‌های ثبت‌شده.\n"
    "از منوی زیر گزینه مورد نظر را انتخاب کنید:"
)
WELCOME_MENU_LABEL = "فروشگاه قهوه EVENT"

CATALOG_TITLE = "☕ کاتالوگ قهوه"
CART_TITLE = "🛒 سبد خرید شما"
EMPTY_CART = "ℹ️ <b>سبد خرید شما خالی است.</b>"
EMPTY_CATALOG = "ℹ️ <b>فعلاً محصولی در فروشگاه ثبت نشده است.</b> بعداً دوباره سر بزنید 🙏"

PRODUCT_PRICE = "قیمت: {price} ریال"
PRODUCT_WEIGHTS = "وزن‌ها: {weights}"
PRODUCT_GRIND = "نوع آسیاب: {grind}"
PRODUCT_GRIND_WHOLE = "دانه کامل"
PRODUCT_GRIND_GROUND = "آسیاب‌شده"
PRODUCT_NOT_FOUND = "❌ <b>خطا</b>\nاین محصول دیگر موجود نیست."

ADD_TO_CART = "افزودن به سبد"
BACK_TO_CATALOG = "← بازگشت به کاتالوگ"
BACK_TO_CART = "🔙 بازگشت به سبد"
CANCEL_ACTION = "✖️ انصراف"
BACK_TO_MENU = "🏠 منو"
BACK_TO_MY_ORDERS = "‹ بازگشت به سفارش‌های من"
BACK_TO_ADMIN_ORDERS = "‹ بازگشت به لیست سفارش‌ها"
BACK_TO_ADMIN_CUSTOMERS = "‹ بازگشت به لیست مشتریان"
BACK_TO_ADMIN_CUSTOMER = "‹ بازگشت به مشخصات مشتری"
BACK_ADMIN = "‹ بازگشت به منوی مدیریت"

CART_TOTAL = "جمع کل: {total} ریال"
CART_EMPTY_HINT = "سبد خالی است."
CHECKOUT = "ادامه ثبت سفارش"
CART_INC = "➕"
CART_DEC = "➖"
CART_REMOVE = "🗑 حذف"
CART_CLEAR = "🗑 خالی کردن سبد"
CART_ITEM_HINT = "برای تغییر تعداد از دکمه‌های زیر استفاده کنید"
BACK_TO_SHOP = "← بازگشت به فروشگاه"

CHECKOUT_START = (
    "📝 <b>مراحل ثبت اطلاعات ارسال</b> (۵ مرحله)\n"
    "در هر مرحله مقدار را ارسال کنید. برای لغو از دکمه «بازگشت به سبد» یا /cancel استفاده کنید:"
)

NAME_PROMPT = "مرحله ۱ از ۵: لطفاً نام خود را بنویسید و ارسال کنید:"
LAST_NAME_PROMPT = "مرحله ۲ از ۵: لطفاً نام خانوادگی خود را بنویسید و ارسال کنید:"
PHONE_PROMPT = "مرحله ۳ از ۵: شماره تماس را ارسال کنید (مثال: ۰۹۱۲۳۴۵۶۷۸۹):"
POSTAL_PROMPT = "مرحله ۴ از ۵: کد پستی ۱۰ رقمی را بدون خط تیره ارسال کنید:"
ADDRESS_PROMPT = "مرحله ۵ از ۵: آدرس پستی کامل خود را ارسال کنید:"

CHECKOUT_REVIEW_TITLE = "📋 بررسی نهایی سفارش"
REVIEW_FIELD_NAME = "نام"
REVIEW_FIELD_LAST = "نام خانوادگی"
REVIEW_FIELD_PHONE = "شماره تماس"
REVIEW_FIELD_POSTAL = "کد پستی"
REVIEW_FIELD_ADDRESS = "آدرس"

CONFIRM_ORDER = "✅ تأیید و ثبت سفارش"
EDIT_ORDER = "✏️ ویرایش"
EDIT_FIELD_PROMPT = "کدام مورد را ویرایش می‌کنید؟"

ORDER_SAVED = "✅ <b>موفق</b>\nسفارش شما ثبت شد."
ORDER_TOTAL_LINE = "مبلغ قابل پرداخت: {total} ریال"
PAYMENT_INSTRUCTIONS = (
    "💰 لطفاً مبلغ دقیق سفارش را فقط به کارت زیر واریز کنید:\n\n"
    "شماره کارت: {card}\n"
    "به نام: {holder}\n\n"
    "سپس عکس فیش واریز را در همین ربات ارسال کنید 📸\n"
    "لطفاً از ارسال اطلاعات حساس غیرمرتبط خودداری کنید."
)
# Line appended to payment prompts so the customer can reach the admin.
SUPPORT_LINE = "پشتیبانی/ادمین: {contact}"
AWAITING_PHOTO_HINT = "⏳ منتظر عکس فیش هستیم. لطفاً یک عکس ارسال کنید."
PAYMENT_PHOTO_REJECTED = (
    "❌ <b>خطا</b>\n"
    "فقط ارسال عکس فیش واریز معتبر است. "
    "لطفاً تصویر فیش را ارسال کنید یا از دکمه انصراف استفاده کنید."
)
REJECT_REASON_INVALID = (
    "❌ <b>خطا</b>\n"
    "دلیل رد پرداخت نمی‌تواند خالی باشد. "
    "لطفاً دلیل مشخص را بنویسید (یا «انصراف» را بفرستید):"
)

ADMIN_PAYMENT_NOTIFY = "🧾 فیش پرداخت جدید\nسفارش #{order_id}\nمبلغ: {total} ریال"
ADMIN_APPROVE = "✅ تأیید پرداخت"
ADMIN_REJECT = "❌ رد پرداخت"
ADMIN_CONFIRM_APPROVE = "⚠️ مطمئن هستید که پرداخت تأیید شود؟"
ADMIN_CONFIRM_REJECT = "⚠️ مطمئن هستید که پرداخت رد شود؟"
ADMIN_CONFIRM_DELETE = "⚠️ مطمئن هستید که این محصول حذف شود؟"
ADMIN_CONFIRM_DELETE_PRODUCT = (
    "⚠️ <b>آیا از حذف محصول «{name}» مطمئن هستید؟</b>\n\n"
    "محصول از فروشگاه پنهان می‌شود اما سوابق سفارش‌های گذشته حفظ خواهد شد."
)
ADMIN_FINAL_CONFIRM = "✅ تأیید نهایی"
ADMIN_CANCEL = "✖️ انصراف"

PAYMENT_APPROVED = "✅ <b>موفق</b>\nپرداخت تأیید شد. سفارش در حال آماده‌سازی است"
PAYMENT_REJECTED = "❌ <b>پرداخت شما رد شد.</b>\n{reason}\n\n{contact_line}"
PAYMENT_REJECT_REASON_PROMPT = "دلیل رد پرداخت را بنویسید:"
RESUBMIT_RECEIPT = "🔄 ارسال مجدد فیش"
PAYMENT_ALREADY_HANDLED = "ℹ️ این درخواست قبلاً رسیدگی شده است."

# Tells the admin a customer hit «ارسال مجدد فیش» for an order (heads-up that
# a fresh receipt photo is coming).
ADMIN_RESUBMIT_NOTIFY = (
    "🔄 <b>مشتری درخواست ارسال مجدد فیش</b>\nسفارش #{order_id}\nمبلغ: {total} ریال\nکاربر: {user}"
)

ORDER_STATUS = "وضعیت سفارش: {status}"
ORDER_STATUS_NOTIFICATION = (
    "📦 <b>به‌روزرسانی سفارش #{order_id}</b>\nوضعیت سفارش شما به «<b>{status}</b>» تغییر یافت."
)
ORDER_TRACKING_NOTIFICATION = "📦 <b>توضیح رهگیری سفارش #{order_id}</b>\n{note}"

CUSTOMER_MENU = "🏠 منوی اصلی"
ORDERS_LIST_EMPTY = "ℹ️ <b>سفارشی ثبت نکرده‌اید.</b>"
ORDERS_LIST_TITLE = "📋 سفارش‌های من"
ORDERS_LIST_REFRESH = "🔄 به‌روزرسانی"
ORDERS_DETAIL_TITLE = "📦 جزئیات سفارش #{order_id}"
ORDERS_DATE_LINE = "تاریخ ثبت: {date}"
ORDERS_ITEMS_TITLE = "اقلام سفارش:"
ORDERS_SHIPPING_TITLE = "اطلاعات ارسال:"
ORDERS_EMPTY_LINE = "—"

# Human-readable status labels for the customer tracking screen. Key = the
# raw order status string stored on Order.status.
STATUS_LABELS = {
    "new": "در انتظار پرداخت",
    "paid": "پرداخت تأیید شد",
    "confirmed": "تأیید شد",
    "shipped": "ارسال شد",
    "done": "تحویل شد",
    "cancelled": "لغو شد",
    "payment_rejected": "پرداخت رد شد",
}

# Persian labels for order audit events.
EVENT_LABELS = {
    "created": "ثبت سفارش",
    "receipt_submitted": "فیش پرداخت ارسال شد",
    "receipt_resubmit": "ارسال مجدد فیش",
    "paid": "پرداخت تأیید شد",
    "payment_rejected": "پرداخت رد شد",
    "tracking_note": "ثبت توضیح وضعیت",
}

ADMIN_CANCEL_HINT = "\n\n(برای انصراف: «انصراف» یا /cancel)"
TIMELINE_TITLE = "🕒 روند سفارش:"
EVENT_STATUS_NOTE = "📦 {label} — {note}"

# Receipt attempt limit (C2): a customer may upload a second receipt photo but
# a third one is refused and support is suggested.
RECEIPT_LIMIT_REACHED = "⚠️ <b>حداکثر ۲ بار ارسال فیش.</b>\nبرای پیگیری با پشتیبانی در ارتباط باشید"
RECEIPT_ATTEMPTS_LEFT = "شانس ارسال باقی‌مانده: {remaining}"

# Admin sets a status AND a free-text delivery note shown to the customer.
ADMIN_TRACKING_NOTE_PROMPT = (
    "✏️ توضیح وضعیت را بنویسید (مثلاً «تحویل اداره پست شد، کد رهگیری: ۱۲۳۴۵۶»)\n"
    "برای ثبت بدون توضیح، کلمه «رد کردن» را بفرستید:"
)
TRACKING_NOTE_LINE = "📦 وضعیت: {status} — {note}"

ADMIN_MENU = "⚙️ پنل مدیریت"
ADMIN_PRODUCTS = "📦 محصولات"
ADMIN_ADD_PRODUCT = "➕ افزودن محصول"
ADMIN_CUSTOMERS = "👥 مشتریان"
ADMIN_ORDERS = "📋 سفارش‌ها"

PRODUCT_NAME_PROMPT = "نام محصول را وارد کنید:"
PRODUCT_STOCK_PROMPT = "موجودی کل فیزیکی انبار را وارد کنید (مثلاً: ۱۰ کیلوگرم یا 10000):"
PRODUCT_PRICE_PROMPT = "قیمت هر ۱۰۰۰ گرم (۱ کیلوگرم) را به ریال وارد کنید:"
PRODUCT_WEIGHTS_PROMPT = "وزن‌های بسته‌بندی را با کاما وارد کنید (مثلاً: 250, 500, 1000 یا ۲۵۰، ۵۰۰):"
PRODUCT_MARKUPS_PROMPT = (
    "درصد مارک‌آپ بسته‌بندی‌ها را وارد کنید "
    "(مثلاً ۱۵ یا برای هر بسته جداگانه ۱۵، ۱۰، ۰ یا /skip برای صفر):"
)
PRODUCT_ADMIN_HELD_PROMPT = "بافر رزرو دستی مدیر را وارد کنید (یا برای صفر /skip را بفرستید):"
PRODUCT_IMAGE_PROMPT = "عکس محصول را ارسال کنید (یا /skip):"
PRODUCT_CREATED = "✅ <b>موفق</b>\nمحصول «{name}» ایجاد شد."
PRODUCT_UPDATED = "✅ <b>موفق</b>\nمحصول به‌روزرسانی شد."
REJECT_RECORDED = "✅ <b>موفق</b>\nرد پرداخت ثبت شد."

STOCK_INVALID = "❌ <b>خطا</b>\nمقدار موجودی نامعتبر است. مثال: ۱۰ کیلوگرم یا 10000"
PRICE_INVALID = "❌ <b>خطا</b>\nقیمت باید یک عدد معتبر به ریال باشد."
WEIGHTS_INVALID = (
    "❌ <b>خطا</b>\nفرمت وزن‌ها اشتباه است یا وزن بسته از موجودی بیشتر است. مثال: 250, 500, 1000"
)
MARKUPS_INVALID = (
    "❌ <b>خطا</b>\n"
    "درصد مارک‌آپ نامعتبر است. درصد معتبر (مثلاً ۱۵ یا ۱۵، ۱۰، ۰) وارد کنید یا /skip بفرستید."
)
RESERVE_INVALID = "❌ <b>خطا</b>\nمقدار رزرو نامعتبر است یا از کل موجودی بیشتر است."
NAME_EMPTY = "❌ <b>خطا</b>\nنام نمی‌تواند خالی باشد."
IMAGE_REQUIRED = "❌ <b>خطا</b>\nلطفاً یک عکس بفرستید یا /skip."

PRODUCT_LIST_EMPTY = "ℹ️ <b>هیچ محصولی ثبت نشده است.</b>"
PRODUCT_TOGGLE_ACTIVE = "فعال/غیرفعال"
PRODUCT_EDIT = "ویرایش"
PRODUCT_DELETE = "حذف"

CUSTOMERS_EMPTY = "ℹ️ <b>هنوز مشتری‌ای ثبت نشده است.</b>"
CUSTOMER_LINE = "{display_name} — {phone} — {order_count} سفارش"
ADMIN_CUSTOMER_SEARCH_PROMPT = (
    "🔎 عبارت جست‌وجو را وارد کنید (شناسه، نام، نام خانوادگی، نام کاربری یا موبایل):"
    + ADMIN_CANCEL_HINT
)
ADMIN_CUSTOMER_SEARCH_NO_RESULTS = "ℹ️ مشتری‌ای با این عبارت پیدا نشد."
ADMIN_CUSTOMER_SEARCH_INVALID = "❌ عبارت جست‌وجو نامعتبر است. لطفاً دوباره تلاش کنید."
ADMIN_CUSTOMER_SEARCH_RESULT_TITLE = "🔎 نتایج جست‌وجوی مشتری برای «{query}»"
ADMIN_CUSTOMER_SEARCH_RESULT_LINE = "{display_name} — {phone} — {order_count} سفارش"
ADMIN_CUSTOMER_SEARCH_BUTTON = "🔎 جست‌وجوی مشتری"
ADMIN_CUSTOMERS_EXPORT_BUTTON = "📥 خروجی اکسل مشتریان"
ADMIN_CUSTOMER_SEARCH_BACK = "‹ بازگشت به فهرست مشتریان"
ADMIN_CUSTOMERS_EXPORT_SUCCESS = "✅ فایل اکسل مشتریان با موفقیت تولید و ارسال شد."

ORDERS_EMPTY = "ℹ️ <b>سفارشی ثبت نشده است.</b>"
ORDER_DETAIL = "سفارش #{id} — {status}\nمبلغ: {total} ریال"

STATUS_CHANGED = "✅ <b>موفق</b>\nوضعیت سفارش به «{status}» تغییر کرد."

# Short alert shown when the «راهنما» button on the home menu is tapped
# (callback alerts cannot render HTML — keep this plain text).
HELP_ALERT = "📖 راهنما — دستورات را با /help ببینید."

# Full HTML help, rendered as a message by the /help command.
HELP_TEXT = (
    "📖 <b>راهنمای فروشگاه قهوه EVENT</b>\n\n"
    "<b>دستورات</b>\n"
    "<code>/start</code> — منوی اصلی\n"
    "<code>/help</code> — این راهنما\n"
    "<code>/cancel</code> — لغو عملیات جاری\n"
    "<code>/admin</code> — پنل مدیریت (فقط مدیر)\n\n"
    "<b>نحوه سفارش</b>\n"
    "۱. از کاتالوگ محصول را انتخاب کنید.\n"
    "۲. وزن بسته‌بندی و تعداد را تعیین کنید.\n"
    "۳. «🛒 افزودن به سبد» را بزنید و سپس «✅ ثبت سفارش» را انتخاب کنید.\n"
    "۴. اطلاعات ارسال را وارد و در پایان تأیید کنید.\n\n"
    "<b>پرداخت</b>\n"
    "پس از ثبت سفارش، مبلغ را به کارت معرفی‌شده واریز کرده و عکس فیش را ارسال کنید. "
    "پس از بررسی و تأیید مدیر، وضعیت سفارش در همین ربات برای شما ارسال می‌شود.\n\n"
    "<b>پشتیبانی</b>\n"
    "برای هر سؤال با مدیر فروشگاه در تماس باشید 🙏"
)

FLOW_CANCELLED = "❌ <b>عملیات جاری لغو شد.</b>"
ADDED_TO_CART = "✅ <b>موفق</b>\nبه سبد اضافه شد."
REMOVED_FROM_CART = "✅ <b>موفق</b>\nاز سبد حذف شد."
RECEIPT_SUBMITTED = "✅ <b>موفق</b>\nفیش دریافت شد. در انتظار تأیید مدیر."
NATIVE_PAYMENT_CONFIRMED = (
    "✅ <b>پرداخت با موفقیت تأیید شد.</b>\nسفارش شما ثبت شد و برای آماده‌سازی ارسال می‌شود."
)
NATIVE_PAYMENT_ADMIN_NOTIFY = (
    "🧾 <b>پرداخت بله — سفارش #{order_id}</b>\n"
    "مبلغ: {total} ریال\n\n"
    "اقلام:\n{items}\n\n"
    "نام: {first_name} {last_name}\n"
    "موبایل: {phone}\n"
    "کد پستی: {postal_code}\n"
    "آدرس: {address}"
)

# Short plain toasts for callback alerts (Telegram alerts cannot render HTML).
TOAST_ADDED = "✅ به سبد اضافه شد"
TOAST_REMOVED = "✅ از سبد حذف شد"
TOAST_EMPTY_CART = "سبد خرید شما خالی است"
TOAST_PRODUCT_GONE = "این محصول دیگر موجود نیست"
TOAST_STOCK_UNAVAILABLE = "موجودی کافی برای این سفارش وجود ندارد"
TOAST_STOCK_SHORTAGE = TOAST_STOCK_UNAVAILABLE + "؛ حداکثر تعداد قابل سفارش: {maximum} بسته"

ERROR_GENERIC = "❌ <b>خطا</b>\nمشکلی پیش آمد. لطفاً دوباره تلاش کنید 🙏"
ERROR_NOT_ADMIN = "⛔ <b>خطا</b>\nشما دسترسی مدیریت ندارید."
NOT_FOUND = "❌ <b>خطا</b>\nموردی یافت نشد."
RESUBMIT_UNAVAILABLE = "این سفارش برای حساب شما نیست یا دیگر قابل ارسال مجدد نیست."

# --- admin broadcast ---
ADMIN_BROADCAST = "📢 ارسال پیام همگانی"
ADMIN_BROADCAST_PROMPT = (
    "📢 <b>ارسال پیام همگانی</b>\n\n"
    "متن پیام را ارسال کنید:\n"
    "(پشتیبانی HTML: <b>, <i>, <code>)"
    + ADMIN_CANCEL_HINT
)
ADMIN_BROADCAST_CONFIRM = (
    "📢 <b>تأیید ارسال همگانی</b>\n\n"
    "پیام زیر به <b>{count}</b> کاربر ارسال خواهد شد:\n\n"
    "———\n{text}\n———"
)
ADMIN_BROADCAST_START = "📢 در حال ارسال پیام به {count} کاربر..."
ADMIN_BROADCAST_PROGRESS = "📢 در حال ارسال... {sent}/{total}"
ADMIN_BROADCAST_DONE = (
    "✅ <b>ارسال همگانی تمام شد</b>\n\n"
    "ارسال‌شده: {sent}\n"
    "ناموفق: {failed}\n"
    "مسدود: {blocked}"
)
ADMIN_BROADCAST_CANCELLED = "❌ ارسال لغو شد. ارسال‌شده: {sent}"
ADMIN_BROADCAST_EMPTY = "ℹ️ هیچ کاربری در سیستم ثبت نشده است."

# --- auto-block after 3 rejections ---
BLOCKED_USER_ORDER = "⛔ حساب شما مسدود شده است. برای پیگیری با پشتیبانی تماس بگیرید."
USER_BLOCKED_STATUS = "وضعیت: ⛔ مسدود ({rejection_count} رد)"
USER_UNBLOCK = "🚫 رفع مسدودیت"
USER_BLOCK = "🔒 مسدود کردن"
USER_UNBLOCKED = "✅ مسدودیت رفع شد."
USER_BLOCKED = "✅ کاربر مسدود شد."
