# معماری جامع و مشخصات بازطراحی بخش مدیریت و تسویه حساب (EVENT Coffee Bot v2)
## Canonical Architecture, 4-Component Inventory Ledger & Non-Destructive Migration

**Document ID:** `ADMIN-CHECKOUT-DESIGN`
**Status:** AMENDED ARCHITECTURAL DESIGN (RESOLVED BLOCKER & LIFECYCLE SCOPE)
**Date:** 2026-08-31
**Target Quality Gate:** Score > 8.5 / 10.0 (Strict Enterprise Standard)
**Scope Boundary:** Read-Only Discovery & Design Document (Engineering Documentation Only).

---

### ۰. اصلاحیه طراحی و رفع بلاکر معماری (Design Amendment & Resolved Blocker)

#### ۰.۱ تحلیل بلاکر معماری قبلی (Previous Architectural Flaw)
در طرح‌های اولیه، یک ادغام نامعتبر (Ambiguous Conflation) بین **بافر رزرو دستی/اختیاری ادمین** (Admin-Held Buffer) و **رزرو موقت ناشی از ثبت سفارش مشتری** (Pending Checkout Reservation) وجود داشت. این ابهام سبب می‌شد که:
1. در صورت لغو سفارش مشتری یا رد پرداخت، تشخیص داده نشود که کدام بخش از رزرو باید به ظرفیت آزاد بازگردد.
2. با تغییر دستی رزرو توسط ادمین در پنل، وضعیت سفارش‌های زنده مشتریان دچار خطا یا Double-Release شود.
3. موجودی فیزیکی واقعی انبار (Physical On-Hand) از موجودی تاریخی کل ثبت‌شده و مقادیر قطعی فروخته‌شده تفکیک نشود.

#### ۰.۲ تفکیک صریح و بدون ابهام ۴ مؤلفه موجودی (4-Component Inventory Model)
برای رفع قطعی این بلاکر، مدل کانونیکال موجودی به ۴ مؤلفه مستقل، شفاف و دارای اینواریانت‌های دقیق پایگاه داده تفکیک گردید:
- **`stock_grams` (کل موجودی فیزیکی ثبت‌شده):** مجموع کل گرم قهوه فیزیکی وارد شده به انبار.
- **`admin_held_grams` (بافر رزرو دستی مدیر):** مقداری از موجودی که ادمین به صورت دستی برای فروش حضوری، تست باریستا یا رزرو اختصاصی قفل کرده و مشتریان تلگرام حق سفارش آن را ندارند.
- **`order_reserved_grams` (رزرو موقت سفارش‌های جاری):** مجموع گرم‌های سفارش‌های مشتریان با وضعیت `new` (در انتظار پرداخت یا بررسی فیش). در وضعیت‌های `paid` و `confirmed` این مقدار برای سفارش صفر شده و به `sold_grams` منتقل می‌گردد.
- **`sold_grams` (موجودی قطعی فروخته‌شده):** مجموع گرم‌های سفارش‌هایی که پرداخت آن‌ها قطعی شده است (`paid`, `confirmed`, `shipped`, `done`). در وضعیت‌های پرداخت‌شده و تأییدشده، `sold_grams` مسئول و مرجع قطعی موجودی است.

$$\text{available\_grams} = \text{stock\_grams} - \text{admin\_held\_grams} - \text{sold\_grams} - \text{order\_reserved\_grams}$$
$$\text{physical\_on\_hand\_grams} = \text{stock\_grams} - \text{sold\_grams}$$

تمام وضعیت‌ها و فرآیندهای لایف‌سایکل با این مدل کانونیکال تطبیق یافتند.

---

### ۱. تحلیل وضعیت موجود و نقشه‌برداری شکاف‌ها (Current State & Gap Map)

| مؤلفه سیستم | ارجاع وضعیت فعلی (`path:line`) | رفتار فعلی (Current Behavior) | رفتار هدف و شکاف معماری (Target & Gap Map) |
| :--- | :--- | :--- | :--- |
| **قیمت پایه محصول** | `app/db/models.py:51` | فیلد `price: Mapped[int]` قیمت ثابت و مستقل از وزن را به ریال نگه‌می‌دارد. | افزودن فیلد `base_price_per_kg: Mapped[int]` (قیمت به ازای ۱۰۰۰ گرم ریال) با حفظ غیرمخرب `price` قدیمی. |
| **انواع وزن بسته** | `app/db/models.py:52-54` | فیلد `weight_variants: Mapped[list[str]]` وزن‌ها را به صورت رشته در JSON نگهداری می‌کند (مانند `["250", "500"]`). | مهاجرت به ساختار کانونیکال گرم صحیح (`list[int]` مانند `[250, 500, 1000]`). |
| **گزینه آسیاب (Grind)** | `app/db/models.py:55, 73, 109`<br>`app/states.py:40`<br>`app/handlers/manager.py:298-308`<br>`app/keyboards.py:109-115`<br>`app/texts.py:23-25` | فیلدها و مراحل FSM مربوط به آسیاب در تمام لایه‌ها فعال است. | حذف کامل آسیاب از FSM، کیبوردها، متن‌ها و سفارش‌های جدید با حفظ غیرمخرب ستون‌های دیتابیس برای نمایش رکوردهای قدیمی. |
| **انبارداری و ۴ مؤلفه موجودی** | `app/db/models.py:45-59` | هیچ فیلدی برای ثبت موجودی یا رزرو در جدول `products` وجود ندارد. | افزودن `stock_grams`, `admin_held_grams`, `order_reserved_grams`, `sold_grams` با قیدهای CheckConstraint. |
| **تخصیص سفارش و لجر انبار** | `app/db/models.py:61-80` | سفارش‌ها و اقلام فاقد فیلد ثبت گرم تخصیص‌یافته (`allocated_grams`) هستند. | افزودن `allocated_grams` در `orders` و `order_items` جهت ردیابی دقیق و جلوگیری از Double-Release. |
| **محاسبه قیمت سبد و تسویه** | `app/services/cart.py:112`<br>`app/services/checkout.py:155` | فرمول بر اساس `product.price * item.qty` بوده و وزن بسته نادیده گرفته می‌شود. | فرمول رندسازی صحیح Half-Up عدد صحیح بر اساس قیمت هر کیلوگرم و وزن بسته به گرم. |
| **چرخه حیات رزرو انبار** | `app/services/checkout.py:38-100`<br>`app/services/purchase.py:88-142` | سفارش بدون بررسی موجودی ثبت می‌شود؛ لغو یا رد پرداخت اثری بر موجودی ندارد. | قفل ردیفی اتمیک در ثبت، آزادسازی در لغو/رد، انتقال به `sold_grams` در `mark_paid`، لغو ادمین فقط در `new`, `paid`, `confirmed` (بدون تغییر خودکار در `shipped`/`done`) و بررسی مجدد در `resubmit`. |
| **ردیابی حسابرسی رویدادها** | `app/db/models.py:113-125` | جدول `OrderEvent` شناسه عامل و تغییرات موجودی را ثبت نمی‌کند. | افزودن `actor_type` (`customer`/`admin`/`system`), `actor_id` (Telegram ID) و `delta_grams`. |
| **انتشار فیش به مدیران** | `app/handlers/customer.py:692-742` | فیش پرداخت بدون مدیریت وضعیت همزمانی ارسال می‌شود. | انتشار همزمان (Fan-Out) به تمام `TELEGRAM_ADMIN_IDS` همراه با ابطال اتمیک دکمه‌های پیام‌های همزمان (Stale Buttons). |
| **صفحه‌بندی سفارش‌های مشتری** | `app/handlers/customer.py:764-779` | لیست سفارش‌های مشتری بدون صفحه‌بندی ارسال می‌شود. | ایجاد صفحه‌بندی ۵ موردی (`PAGE_SIZE = 5`) بر روی ایندکس `(user_id, id DESC)`. |
| **جستجوی مشتریان ادمین** | `app/services/accounts.py:63-100` | فقط لیست صفحه‌بندی‌شده کلی بدون جستجوی فیلترشده وجود دارد. | افزودن جستجوی نرمال‌شده بر اساس `tg_id`, `username`, `phone` و `display_name`. |

---

### ۲. مدل کانونیکال موجودی، لجر تخصیص و قیمت‌گذاری قطعی (Canonical Inventory & Pricing)

#### ۲.۱ ساختار داده مدل محصول (`Product`)
```python
class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Pricing
    base_price_per_kg: Mapped[int] = mapped_column(Integer, default=1000000, nullable=False)
    price: Mapped[int | None] = mapped_column(Integer, nullable=True)  # Legacy read-only snapshot
    weight_variants: Mapped[list[int]] = mapped_column(
        JSON, default=list, nullable=False
    )  # e.g. [250, 500, 1000]

    # 4-Component Inventory (in integer grams)
    stock_grams: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False
    )  # Total Physical Registered
    admin_held_grams: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False
    )  # Admin-held manual buffer
    order_reserved_grams: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False
    )  # Active 'new' checkout holds
    sold_grams: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False
    )  # Finalized 'paid' sales

    image_file_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    grind_option: Mapped[str | None] = mapped_column(
        String(32), nullable=True
    )  # Legacy read-only snapshot

    __table_args__ = (
        CheckConstraint("stock_grams >= 0", name="ck_products_stock_nonnegative"),
        CheckConstraint("admin_held_grams >= 0", name="ck_products_admin_held_nonnegative"),
        CheckConstraint("order_reserved_grams >= 0", name="ck_products_order_reserved_nonnegative"),
        CheckConstraint("sold_grams >= 0", name="ck_products_sold_nonnegative"),
        CheckConstraint(
            "admin_held_grams + sold_grams + order_reserved_grams <= stock_grams",
            name="ck_products_allocation_le_stock",
        ),
        CheckConstraint("base_price_per_kg > 0", name="ck_products_price_positive"),
    )
```

#### ۲.۲ محاسبات و پروپرتی‌های اشتقاقی (Derived Quantities)
```python
@property
def available_grams(self) -> int:
    """Free capacity available for customer checkout orders."""
    return self.stock_grams - self.admin_held_grams - self.sold_grams - self.order_reserved_grams


@property
def physical_on_hand_grams(self) -> int:
    """Actual physical stock physically present in warehouse."""
    return self.stock_grams - self.sold_grams
```

#### ۲.۳ فرمول قطعی محاسبه قیمت ریالی (Deterministic Integer Math)
محاسبه قیمت ریالی هر بسته بر اساس قیمت هر کیلوگرم و وزن بسته به صورت عدد صحیح و بدون ممیز شناور:
```python
def calculate_package_price(base_price_per_kg: int, weight_grams: int) -> int:
    """Deterministic integer rounding for Rial prices per package variant.
    Formula: (base_price_per_kg * weight_grams + 500) // 1000
    """
    if base_price_per_kg <= 0 or weight_grams <= 0:
        raise ValueError("Base price and weight must be strictly positive integers")
    return (base_price_per_kg * weight_grams + 500) // 1000
```
- **مبلغ کل ردیف سبد خرید:**
  $$\text{line\_total} = \text{calculate\_package\_price}(\text{base\_price\_per\_kg}, \text{weight\_grams}) \times \text{qty}$$

---

### ۳. استراتژی ارتقای بدون قطعی و کاملاً افزایشی (Zero-Downtime Non-Destructive Migration)

#### ۳.۱ عدم جعل داده‌ها و حفظ ستون‌های Legacy (Zero Data-Fabrication Guarantee)
1. **ممنوعیت کامل تبدیل فرضی قیمت:** هیچ‌گونه فرمول فرضی بر روی قیمت‌های پیشین اعمال نخواهد شد؛ قیمت‌های قدیمی به صورت `price` دست‌نخورده باقی می‌مانند و ستون `base_price_per_kg` با مقدار مجاز پیش‌فرض ثبت شده و در پنل ادمین جهت بازبینی علامت‌گذاری می‌شود.
2. **عدم حذف ستون‌های تاریخی:** ستون‌های `price` و `grind_option` در جدول `products` و `weight` و `grind` در `order_items` و `cart_items` حذف نمی‌شوند تا رکوردهای تاریخی دست‌نخورده باقی بمانند.

#### ۳.۲ کدهای DDL در `app/db/engine.py:initdb()`
```sql
-- ۱. ایجاد ستون‌های افزایشی با مقادیر پیش‌فرض امن
ALTER TABLE products ADD COLUMN IF NOT EXISTS base_price_per_kg INTEGER DEFAULT 1000000;
ALTER TABLE products ADD COLUMN IF NOT EXISTS stock_grams INTEGER DEFAULT 0;
ALTER TABLE products ADD COLUMN IF NOT EXISTS admin_held_grams INTEGER DEFAULT 0;
ALTER TABLE products ADD COLUMN IF NOT EXISTS order_reserved_grams INTEGER DEFAULT 0;
ALTER TABLE products ADD COLUMN IF NOT EXISTS sold_grams INTEGER DEFAULT 0;

ALTER TABLE orders ADD COLUMN IF NOT EXISTS allocated_grams INTEGER DEFAULT 0;

ALTER TABLE cart_items ADD COLUMN IF NOT EXISTS weight_grams INTEGER DEFAULT 250;

ALTER TABLE order_items ADD COLUMN IF NOT EXISTS weight_grams INTEGER DEFAULT 250;
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS unit_price INTEGER DEFAULT 0;

ALTER TABLE order_events ADD COLUMN IF NOT EXISTS actor_type VARCHAR(16) DEFAULT 'customer';
ALTER TABLE order_events ADD COLUMN IF NOT EXISTS actor_id BIGINT DEFAULT 0;
ALTER TABLE order_events ADD COLUMN IF NOT EXISTS delta_grams INTEGER DEFAULT 0;

-- ۲. ایجاد ایندکس‌های ترکیبی و کارایی
CREATE INDEX IF NOT EXISTS idx_orders_user_created ON orders (user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_orders_status_id ON orders (status, id DESC);
CREATE INDEX IF NOT EXISTS idx_order_items_order_id ON order_items (order_id);
CREATE INDEX IF NOT EXISTS idx_order_events_order_id ON order_events (order_id, id ASC);
CREATE INDEX IF NOT EXISTS idx_payment_receipts_order_id ON payment_receipts (order_id);
CREATE INDEX IF NOT EXISTS idx_users_phone ON users (phone);
CREATE INDEX IF NOT EXISTS idx_users_username ON users (username);
```

---

### ۴. ماتریس گذار وضعیت‌ها و لجر تخصیص موجودی (State Transitions & Allocation Ledger)

#### ۴.۱ جدول جامع عملیات موجودی (Inventory Operations Matrix)

| عملیات (Action) | وضعیت مبدأ $\rightarrow$ مقصد | شرط اجرای اتمیک | تغییرات موجودی محصول (`Product`) | تغییرات سفارش (`Order`) | رویداد حسابرسی (`OrderEvent`) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **ثبت سفارش (Checkout Confirm)** | `None` $\rightarrow$ `new` | `available_grams >= req_grams` | `order_reserved_grams += req` | `allocated_grams = req`<br>`status = 'new'` | `event='created'`<br>`actor_type='customer'`<br>`delta_grams=+req` |
| **تأیید پرداخت (Mark Paid)** | `new` $\rightarrow$ `paid` | `status == 'new'`<br>`allocated_grams > 0` | `order_reserved_grams -= req`<br>`sold_grams += req` | `allocated_grams = req`<br>`status = 'paid'` | `event='paid'`<br>`actor_type='admin'`<br>`delta_grams=0` |
| **تأیید آماده‌سازی/سفارش (Confirm)** | `paid` $\rightarrow$ `confirmed` | `status == 'paid'`<br>`allocated_grams > 0` | بدون تغییر (`sold_grams` قبلاً لحاظ شده) | `allocated_grams = req`<br>`status = 'confirmed'` | `event='confirmed'`<br>`actor_type='admin'`<br>`delta_grams=0` |
| **لغو توسط مشتری (Customer Cancel)** | `new` $\rightarrow$ `cancelled` | `status == 'new'`<br>`allocated_grams > 0` | `order_reserved_grams -= req` | `allocated_grams = 0`<br>`status = 'cancelled'` | `event='cancelled'`<br>`actor_type='customer'`<br>`delta_grams=-req` |
| **رد فیش توسط ادمین (Admin Reject)** | `new` $\rightarrow$ `payment_rejected` | `status == 'new'`<br>`allocated_grams > 0` | `order_reserved_grams -= req` | `allocated_grams = 0`<br>`status = 'payment_rejected'` | `event='payment_rejected'`<br>`actor_type='admin'`<br>`delta_grams=-req` |
| **ارسال مجدد فیش (Customer Resubmit)** | `payment_rejected` $\rightarrow$ `new` | `receipt_count < 2`<br>`available_grams >= req` | `order_reserved_grams += req` | `allocated_grams = req`<br>`status = 'new'` | `event='resubmitted'`<br>`actor_type='customer'`<br>`delta_grams=+req` |
| **لغو سفارش پرداخت‌نشده توسط مدیر** | `new` $\rightarrow$ `cancelled` | `status == 'new'`<br>`allocated_grams > 0` | `order_reserved_grams -= req` | `allocated_grams = 0`<br>`status = 'cancelled'` | `event='admin_cancel'`<br>`actor_type='admin'`<br>`delta_grams=-req` |
| **لغو سفارش پرداخت‌شده/تأییدشده توسط مدیر** | `paid` / `confirmed` $\rightarrow$ `cancelled` | `status in ('paid', 'confirmed')`<br>`allocated_grams > 0` | `sold_grams -= req` (`order_reserved_grams` صفر است) | `allocated_grams = 0`<br>`status = 'cancelled'` | `event='admin_cancel'`<br>`actor_type='admin'`<br>`delta_grams=-req` |
| **سفارش‌های ارسال‌شده/تحویل‌شده (Shipped / Done)** | `shipped` / `done` $\rightarrow$ فاقد لغو خودکار | خارج از محدوده خودکار (Out-of-Scope) | بدون تغییر خودکار موجودی | بدون تغییر خودکار | بدون رویداد خودکار |
| **تغییر بافر رزرو ادمین** | N/A | `admin_held_grams_new <= stock_grams - sold_grams - order_reserved_grams` | `admin_held_grams = new_val` | N/A | `event='stock_adjusted'`<br>`actor_type='admin'` |

#### ۴.۲ جلوگیری قطعی از Double-Release و تضمین Idempotency
1. **قید اعتبارسنجی پایگاه داده (`CheckConstraint`):** اگر تحت هر شرایطی `order_reserved_grams` یا `sold_grams` کمتر از صفر شود یا مجموع تخصیص‌ها از `stock_grams` فراتر رود، پایگاه داده بلافاصله استثنای `CheckConstraint` صادر کرده و کل تراکنش را Rollback می‌کند.
2. **جداسازی لجر و مسئولیت قطعی موجودی:** برای سفارش‌های `paid` و `confirmed`، مقدار `order_reserved_grams` سفارش صفر بوده و `sold_grams` مسئول قطعی موجودی است. در هنگام لغو ادمین روی این وضعیت‌ها، مقدار مستقیماً از `sold_grams` کسر و به ظرفیت آزاد بازمی‌گردد.
3. **محافظت در سطح ردیف سفارش (`Order.allocated_grams`) و Idempotency:** در هنگام آزادسازی یا لغو سفارش، مقدار `allocated_grams` سفارش صفر می‌شود (`allocated_grams = 0`). هر تلاش ثانویه یا تکراری برای آزادسازی/لغو به دلیل صفر بودن `allocated_grams` متوقف شده و هیچ تغییری روی محصول اعمال نخواهد کرد (Idempotent Deallocation).
4. **ایزولاسیون همزمانی با قفل ردیفی:** در PostgreSQL با `SELECT ... FOR UPDATE` روی ردیف‌های مرتب‌شده بر اساس `product_id` و در محیط تست‌های SQLite با پل نرم‌افزاری `_PRODUCT_LOCKS: dict[int, asyncio.Lock]` تضمین می‌شود که عملیات تخصیص و آزادسازی به صورت کاملاً سریال و بدون Race Condition رخ می‌دهد.

---

### ۵. جریان‌های کاربری و ماشین وضعیت (FSM & UX Flows)

#### ۵.۱ ویزارد مدیریت: افزودن محصول (`ProductAdd`)
مراحل گام‌به‌گام ویزارد ادمین با پشتیبانی کامل از ۴ مؤلفه موجودی:
1. **نام محصول (`ProductAdd.name`):** دریافت عنوان فارسی/انگلیسی قهوه.
2. **موجودی فیزیکی کل (`ProductAdd.stock`):** دریافت کل گرم فیزیکی موجود در انبار (`stock_grams` مانند `10000`).
3. **قیمت هر کیلوگرم (`ProductAdd.price`):** دریافت قیمت ۱۰۰۰ گرم به ریال (`base_price_per_kg` مانند `1500000`).
4. **وزن‌های بسته‌بندی (`ProductAdd.weights`):** دریافت وزن‌های مجاز به صورت لیست عددی (مانند `250, 500, 1000`).
5. **بافر رزرو دستی مدیر (`ProductAdd.admin_held`):** دریافت گرم رزرو اختصاصی ادمین (`admin_held_grams`) یا `/skip` (پیش‌فرض `0`).
6. **تصویر و تأیید نهایی (`ProductAdd.image`):** دریافت تصویر یا `/skip` و سپس نمایش کارت پیش‌نمایش نهایی با نمایش `available_grams` و درج در دیتابیس.

#### ۵.۲ ویزارد ویرایش محصول (`ProductEdit`)
- امکان اصلاح مستقل فیلدهای نام، توضیحات، قیمت بر کیلوگرم، موجودی فیزیکی کل، بافر رزرو ادمین، وزن‌ها و تصویر بدون ابطال سایر فیلدها.

#### ۵.۳ تسویه حساب مشتری و پروفایل چندبارمصرف (Customer Fast Checkout)
- **پروفایل قابل استفاده مجدد:** بازخوانی اطلاعات قبلی کاربر (`phone`, `postal_code`, `address`). در صورت وجود، کاربر فقط با ۱ کلیک تأیید می‌کند.
- **ویرایش تک‌فیلد از پیش‌نمایش (`Checkout.review`):** کلیک روی دکمه «✏️ ویرایش» کاربر را به مرحله ویرایش همان فیلد برده و بلافاصله پس از ورود مقدار جدید، مستقیماً به پیش‌نمایش نهایی بازمی‌گرداند.
- **اسنپ‌شات غیرقابل‌تغییر:** پس از ثبت سفارش، اطلاعات ارسال در `Order.shipping` فریز می‌شود.

---

### ۶. حذف کامل گزینه آسیاب (Grind Option Elimination)

1. **حذف از لایه نمایش و تعامل:**
   - حذف کامل مرحله `ProductAdd.grind` از ماشین وضعیت مدیریت.
   - حذف دکمه‌های آسیاب از کیبورد جزئیات محصول در `app/keyboards.py`.
   - ساده‌سازی الگوی داده Callback دکمه‌های کاتالوگ به صورت `pd:<pid>:<weight>:<qty>`.
2. **سازگاری غیرمخرب با گذشته:**
   - فیلد `grind` در `OrderItem` و `grind_option` در `Product` حفظ شده و در سفارش‌های جدید مقدار `None` می‌گیرند، اما در صورت وجود در سفارش‌های گذشته، در پنل مدیریت نمایش داده می‌شوند.

---

### ۷. تفکیک زمینه‌های لغو سفارش (Admin vs Customer Cancel)

| شاخص | لغو توسط مشتری (Customer Cancel) | لغو توسط مدیر (Admin Cancel) |
| :--- | :--- | :--- |
| **وضعیت‌های مجاز مبدأ** | فقط وضعیت `new` (قبل از تأیید پرداخت). | فقط وضعیت‌های `new`، `paid` و `confirmed`. لغو خودکار در وضعیت‌های `shipped` و `done` غیرمجاز است. |
| **دلیل لغو** | اختیاری. | اجباری (ثبت متن در `OrderEvent.note`). |
| **رفتار با موجودی** | `order_reserved_grams -= req` (آزادسازی رزرو). | در `new`: `order_reserved_grams -= req`<br>در `paid` و `confirmed`: `sold_grams -= req` (برگشت از موجودی فروخته‌شده؛ `order_reserved_grams` صفر است).<br>در `shipped` و `done`: بدون هیچ‌گونه تغییر خودکار در موجودی (Out-of-Scope). |
| **ثبت حسابرسی** | `actor_type = 'customer'`, `actor_id = user_id`. | `actor_type = 'admin'`, `actor_id = admin_id`. |

---

### ۸. سیستم انتشار فیش، همزمانی مدیران و دکمه‌های منقضی (Receipt Fan-Out & Stale Buttons)

1. **انتشار همزمان به تمام مدیران (`TELEGRAM_ADMIN_IDS`):**
   - پس از ارسال عکس فیش، پیام فیش به همراه دکمه‌های تأیید/رد با `asyncio.gather(*tasks, return_exceptions=True)` برای تمام مدیران ارسال می‌شود.
2. **مدیریت تداخل کلیک همزمان (Stale Button Handling):**
   - به محض کلیک اولین ادمین، وضعیت سفارش به صورت اتمیک تغییر می‌یابد.
   - کلیک ادمین دوم با خطای `Stale Action` مواجه شده و پاپ‌آپ اخطار تلگرام نمایش داده می‌شود:
     `«⚠️ این سفارش قبلاً توسط مدیر دیگری تعیین تکلیف شده است.»`
   - دکمه‌های پیام ادمین دوم بلافاصله با فراخوانی `edit_message_reply_markup` حذف می‌شوند.
3. **سقف دفعات ارسال فیش (`MAX_RECEIPTS_PER_ORDER = 2`):**
   - در صورت رد پرداخت، دکمه ارسال مجدد فیش فقط تا ۲ تلاش مجاز است و در تلاش سوم پیام پشتیبانی نمایش داده می‌شود.

---

### ۹. صفحه‌بندی سفارش‌ها و موتور جستجوی مشتریان (Pagination & Customer Search)

#### ۹.۱ صفحه‌بندی سفارش‌های مشتری (`Customer Orders`)
- نمایش سفارش‌ها به صورت صفحات ۵ موردی (`PAGE_SIZE = 5`) با استفاده از ایندکس `idx_orders_user_created`.
- ناوبری سریع با دکمه‌های «‹ قبلی»، «شماره صفحه» و «بعدی ›».

#### ۹.۲ موتور جستجوی مشتریان در پنل ادمین (`Admin Customer Search`)
- **نرمال‌سازی کامل:** تبدیل ارقام فارسی/عربی، حذف فاصله‌های زائد و علامت `@`.
- **جستجوی ترکیبی کارا:** جستجو روی `tg_id`, `username`, `phone`, `display_name` با محدودیت `LIMIT 20` و اعمال فیلتر سفت‌وسخت دسترسی ادمین (`_is_admin`).

---

### ۱۰. گراف وابستگی پیاده‌سازی و ماتریس پذیرش (Sequenced Increment DAG & Acceptance Matrix)

```
Increment 1: 4-Component DB Inventory Schema & Non-Destructive Migration
  │
  ▼
Increment 2: Product Wizard (4-Component Grams & Pricing) & Pricing Domain Service
  │
  ▼
Increment 3: Transactional Checkout Allocation Ledger & Lifecycle Semantics
  │
  ▼
Increment 4: Complete Grind Option Elimination & Legacy History Display
  │
  ▼
Increment 5: Multi-Admin Receipt Fan-Out & Stale Button Mitigation
  │
  ▼
Increment 6: Reusable Customer Shipping Profile & Fast Checkout
  │
  ▼
Increment 7: Customer Orders Pagination & Composite Indexing
  │
  ▼
Increment 8: Admin Customer Search, Normalization & Security Guard
```

#### ماتریس پذیرش و گیت‌های تست هر گام (Acceptance Matrix):
- **Increment 1 (اسکیما و داده):** موفقیت اجرای `initdb()` روی دیتابیس خام و دیتابیس حاوی داده‌های قدیمی؛ بررسی کارکرد درست قیدهای `CheckConstraint` ۴ مؤلفه‌ای.
- **Increment 2 (ویزارد و قیمت‌گذاری):** اعتبارسنجی فرمول رندسازی صحیح و اجرای ویزارد ادمین با دریافت موجودی فیزیکی و بافر رزرو ادمین.
- **Increment 3 (لجر تخصیص انبار):** تست رقابت همزمان دو کاربر برای خرید آخرین بسته، تست لغو مشتری در `new`، تست لغو ادمین در وضعیت‌های مجاز (`new`, `paid`, `confirmed`) با اعتبارسنجی صفر بودن `order_reserved_grams` در `paid`/`confirmed` و کسر صحیح از `sold_grams`، اطمینان از عدم امکان لغو خودکار در `shipped`/`done`، تست رد پرداخت و ارسال مجدد فیش با اطمینان از رفتارهای کاملاً Idempotent و عدم وقوع Double-Release.
- **Increment 4 (حذف آسیاب):** تست واسط کاربری خرید و کاتالوگ بدون گزینه آسیاب با حفظ نمایش فیلد آسیاب در سفارش‌های قدیمی.
- **Increment 5 (فن‌اوت فیش و همزمانی):** تست ارسال به تمام ادمین‌ها و ابطال دکمه‌های ادمین دوم در کلیک همزمان.
- **Increment 6 (پروفایل مشتری):** تست تسویه حساب سریع با ۱ کلیک تأیید برای مشتریان دارای پروفایل قبلی.
- **Increment 7 (صفحه‌بندی):** تست صفحه‌بندی ۵ تایی سفارش‌های مشتری با بیش از ۱۵ سفارش.
- **Increment 8 (جستجوی مشتریان):** تست جستجو بر اساس شماره تلفن با ارقام فارسی و نام کاربری با و بدون `@`.

---

### ۱۱. گیت‌های سلامت نهایی و شروط توقف (Final QA Gates & Blockers)

1. **معیارهای کیفیت فنی:**
   - پاس شدن ۱۰۰٪ تست‌های واحد و یکپارچگی (`pytest`).
   - پاس شدن بررسی دقیق تایپ‌ها (`mypy --strict app`).
   - رعایت استاندارد کدنویسی و تمیزی (`ruff check .`).
2. **رعایت استانداردهای پایداری داده:**
   - عدم اجرای هرگونه دستور تخریبی بر روی ستون‌ها یا جداول لایو.
   - عدم اعمال حدس یا فرض بر روی مقادیر مالی بدون تأیید مدیر.

---

### ۱۲. موارد خارج از محدوده صریح (Explicit Out-of-Scope)

1. استقرار زنده روی سرور پروداکشن قبل از اتمام مراحل تست و تأیید محلی.
2. دستکاری فایل‌های کانفیگ، توکن‌ها یا سکرت‌های مربوط به محیط‌های خارجی مانند Roujan یا Hermes.
3. اتصال به درگاه‌های پرداخت بانکی واقعی یا ارسال پیام‌های ناخواسته به کاربران واقعی تلگرام.
4. ایجاد برنچ، مرج، کامیت یا تگ نسخه بدون دستور مستقیم.
5. فرآیند استرداد وجه (Refund) یا مرجوعی کالا (Return) پس از ارسال یا تحویل در وضعیت‌های `shipped` و `done`؛ لغو پس از ارسال یا تحویل در این مأموریت صریحاً خارج از محدوده (Out-of-Scope) بوده، نیازمند تصمیم و فرآیند عملیاتی جداگانه است و هیچ‌گونه تغییر خودکار بر روی موجودی انبار (`sold_grams` یا `stock_grams`) انجام نمی‌دهد.

---
*(پایان سند معماری کانونیکال بازطراحی مدیریت و تسویه حساب)*
