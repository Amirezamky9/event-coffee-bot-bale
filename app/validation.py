"""Pure input validators for Persian customer data.

All functions are synchronous and side-effect-free so they are trivially
unit-testable. Each returns normalized data on success or raises
``ValueError`` with a Persian, user-facing message.
"""

from __future__ import annotations

import re

# Persian (۰-۹) + Arabic-Indic (٠-٩) digits → ASCII 0-9.
_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalize_digits(value: str) -> str:
    """Convert Persian/Arabic digits to ASCII; leave other chars untouched."""
    return value.translate(_PERSIAN_DIGITS)


def calculate_package_price(
    base_price_per_kg: int, weight_grams: int, markup_percent: int = 0
) -> int:
    """Deterministic integer rounding for Rial prices per package variant.

    Base package price: (base_price_per_kg * weight_grams + 500) // 1000
    With markup: (base_package_price * (100 + markup_percent) + 50) // 100
    """
    if (
        not isinstance(base_price_per_kg, int)
        or not isinstance(weight_grams, int)
        or not isinstance(markup_percent, int)
    ):
        raise ValueError("Base price, package weight, and markup percent must be integers")
    if base_price_per_kg <= 0 or weight_grams <= 0:
        raise ValueError("Base price and package weight must be strictly positive integers")
    if markup_percent < 0:
        raise ValueError("Markup percent must be non-negative")

    base_pkg_price = (base_price_per_kg * weight_grams + 500) // 1000
    if markup_percent == 0:
        return base_pkg_price
    return (base_pkg_price * (100 + markup_percent) + 50) // 100


def parse_markup_percent(value: str, *, max_percent: int = 500) -> int:
    """Parse non-negative markup percentage from string with Persian/Arabic digits.

    Accepts: '0', '15', '۱۵', '20%', '٪۲۰', '/skip', 'ندارد'.
    Rejects: negatives, values above max_percent, invalid formats.
    """
    v = normalize_digits(value.strip().lower())
    if not v or v in ("/skip", "skip", "ندارد", "هیچ", "بدون مارک‌آپ"):
        return 0
    # Remove percentage signs and spaces
    cleaned = v.replace("%", "").replace("٪", "").replace("درصد", "").strip()
    cleaned = cleaned.replace(",", "").replace("،", "").replace(" ", "")
    if not cleaned.isdigit():
        raise ValueError("درصد مارک‌آپ باید یک عدد معتبر باشد.")
    percent = int(cleaned)
    if percent < 0:
        raise ValueError("درصد مارک‌آپ نمی‌تواند منفی باشد.")
    if percent > max_percent:
        raise ValueError(f"درصد مارک‌آپ نمی‌تواند بیشتر از {max_percent}٪ باشد.")
    return percent


def parse_package_markups(
    value: str,
    weights: list[int],
    *,
    max_percent: int = 500,
) -> dict[int, int]:
    """Parse markups corresponding to a list of package weights.

    Accepts:
    - Single percentage (e.g. '10' or '10%') applied to all weights.
    - Comma-separated list (e.g. '15, 10, 0' or '۱۵، ۱۰، ۰') exactly matching len(weights).
    - '/skip' for 0% on all.
    """
    v = normalize_digits(value.strip()).replace("،", ",")
    if not v or v.lower() in ("/skip", "skip", "ندارد", "هیچ"):
        return dict.fromkeys(weights, 0)

    parts = [p.strip() for p in v.split(",") if p.strip()]
    if len(parts) == 1 and len(weights) > 1:
        # Single value applied to all weights
        single_val = parse_markup_percent(parts[0], max_percent=max_percent)
        return dict.fromkeys(weights, single_val)

    if len(parts) != len(weights):
        raise ValueError(
            f"تعداد مقادیر مارک‌آپ ({len(parts)}) باید با تعداد بسته‌ها ({len(weights)}) برابر باشد."
        )

    result: dict[int, int] = {}
    for w, part in zip(weights, parts, strict=True):
        result[w] = parse_markup_percent(part, max_percent=max_percent)
    return result


def calculate_package_availability(
    available_grams: int, package_grams: int
) -> tuple[int, int]:
    """Return (package_count, remainder_grams) using integer floor division."""
    if not isinstance(package_grams, int) or package_grams <= 0:
        raise ValueError("Package grams must be a positive integer")
    if available_grams < 0:
        return 0, 0
    count = available_grams // package_grams
    remainder = available_grams % package_grams
    return count, remainder


def parse_weight_grams(
    value: str,
    *,
    allow_zero: bool = False,
    max_grams: int = 10_000_000,
) -> int:
    """Parse weight string in grams or kg with Persian/Arabic digits and common units.

    Accepts: '250', '250g', '250 گرم', '1kg', '1.5 kg', '۱/۵ کیلو', etc.
    Rejects: negatives, non-integer fractional grams, unknown units, overflow.
    """
    v = normalize_digits(value.strip())
    if not v:
        raise ValueError("مقدار وزن نمی‌تواند خالی باشد.")

    # Normalize Persian/Arabic decimal separators (slash / momayyez)
    v = v.replace("٫", ".").replace("/", ".")

    # Unit matching
    # kg variants: kg, kgs, kilo, kilogram, کیلو, کیلوگرم
    # g variants: g, gr, gram, grams, گرم
    unit_kg_patterns = ("کیلوگرم", "کیلو", "kgs", "kg", "kilo")
    unit_g_patterns = ("گرم", "grams", "gram", "gr", "g")

    is_kg = False
    lower_v = v.lower()
    for pat in unit_kg_patterns:
        if pat in lower_v:
            is_kg = True
            lower_v = lower_v.replace(pat, "").strip()
            break
    if not is_kg:
        for pat in unit_g_patterns:
            if pat in lower_v:
                lower_v = lower_v.replace(pat, "").strip()
                break

    # Strip remaining spaces or commas
    cleaned = lower_v.replace(" ", "").replace(",", "")
    if not cleaned:
        raise ValueError("مقدار وزن نامعتبر است.")

    try:
        num = float(cleaned)
    except ValueError as exc:
        raise ValueError("فرمت وزن نامعتبر است.") from exc

    if num < 0:
        raise ValueError("مقدار وزن نمی‌تواند منفی باشد.")
    if num == 0 and not allow_zero:
        raise ValueError("مقدار وزن باید بیشتر از صفر باشد.")

    if is_kg:
        # Check that kg * 1000 results in an exact integer gram
        grams_float = round(num * 1000, 6)
        if not grams_float.is_integer():
            raise ValueError("مقدار وزن بر حسب گرم باید عدد صحیح باشد.")
        grams = int(grams_float)
    else:
        if not num.is_integer():
            raise ValueError("مقدار وزن بر حسب گرم باید عدد صحیح باشد.")
        grams = int(num)

    if grams > max_grams:
        raise ValueError(f"مقدار وزن بیش از حد مجاز است (حداکثر {max_grams:,} گرم).")

    return grams


def parse_package_weights(
    value: str,
    *,
    max_stock_grams: int | None = None,
) -> list[int]:
    """Parse comma-separated list of package weights into sorted list of integer grams.

    Rejects duplicates and packages exceeding max_stock_grams (when max_stock_grams > 0).
    """
    normalized = normalize_digits(value.strip()).replace("،", ",")
    raw_parts = [p.strip() for p in normalized.split(",") if p.strip()]
    if not raw_parts:
        raise ValueError("لیست وزن‌های بسته‌بندی نمی‌تواند خالی باشد.")

    seen: set[int] = set()
    result: list[int] = []
    for part in raw_parts:
        grams = parse_weight_grams(part, allow_zero=False)
        if grams in seen:
            raise ValueError(f"وزن بسته‌بندی تکراری است: {grams}g")
        if max_stock_grams is not None and max_stock_grams > 0 and grams > max_stock_grams:
            raise ValueError(
                f"وزن بسته ({grams:,} گرم) نمی‌تواند بزرگ‌تر از کل موجودی "
                f"({max_stock_grams:,} گرم) باشد."
            )
        seen.add(grams)
        result.append(grams)

    return sorted(result)


def parse_reserve_grams(value: str, *, max_stock_grams: int) -> int:
    """Parse optional admin-held reserve buffer. /skip or empty returns 0."""
    v = value.strip().lower()
    if not v or v in ("/skip", "skip", "0", "۰", "ندارد", "هیچ"):
        return 0

    grams = parse_weight_grams(v, allow_zero=True, max_grams=max_stock_grams)
    if grams > max_stock_grams:
        raise ValueError(
            f"بافر رزرو مدیر ({grams:,} گرم) نمی‌تواند از کل موجودی "
            f"({max_stock_grams:,} گرم) بیشتر باشد."
        )
    return grams


def parse_price_per_kg(value: str) -> int:
    """Parse base price per 1000 grams in Rial."""
    v = normalize_digits(value.strip()).replace(",", "").replace("،", "")
    if not v.isdigit():
        raise ValueError("قیمت هر کیلوگرم باید یک عدد معتبر به ریال باشد.")
    price = int(v)
    if price <= 0:
        raise ValueError("قیمت هر کیلوگرم باید عددی مثبت باشد.")
    return price


_PHONE_RE = re.compile(r"^09\d{9}$")
_POSTAL_RE = re.compile(r"^\d{10}$")


def _is_letter(ch: str) -> bool:
    # Letters (Unicode) only — covers Persian (Arabic block), Latin, accents.
    # Hyphen/apostrophe are permitted inside a name so double names work.
    return ch.isalpha() or ch in ("-", "'")


def validate_name(value: str) -> str:
    """First/last name — letters / spaces / '- / , min 2 chars."""
    v = value.strip()
    if not v:
        raise ValueError("نام نمی‌تواند خالی باشد.")
    if len(v) < 2:
        raise ValueError("نام باید حداقل ۲ حرف باشد.")
    if not all(_is_letter(ch) or ch.isspace() for ch in v):
        raise ValueError("نام فقط باید شامل حروف و فاصله باشد (اعداد استفاده نکنید).")
    return v


def validate_phone(value: str) -> str:
    """Iranian mobile: `09xxxxxxxxx` (11 digits), Persian digits accepted."""
    v = normalize_digits(value.strip())
    v = v.replace(" ", "").replace("-", "")
    if not v.isdigit():
        raise ValueError("شماره تماس باید فقط شامل عدد باشد.")
    if not _PHONE_RE.match(v):
        raise ValueError("شماره تماس نامعتبر است. فرمت صحیح: ۰۹۱۲۳۴۵۶۷۸۹")
    return v


def validate_postal_code(value: str) -> str:
    """Iranian postal code — exactly 10 digits (Persian or ASCII)."""
    v = normalize_digits(value.strip())
    if not v.isdigit() or not _POSTAL_RE.match(v):
        raise ValueError("کد پستی باید دقیقاً ۱۰ رقم باشد.")
    return v


def validate_address(value: str) -> str:
    """Free-form address — non-empty, min 5 chars."""
    v = value.strip()
    if not v:
        raise ValueError("آدرس نمی‌تواند خالی باشد.")
    if len(v) < 5:
        raise ValueError("آدرس باید حداقل ۵ حرف باشد.")
    return v


def validate_reject_reason(value: str) -> str:
    """Admin payment rejection reason — non-empty, max 500 chars."""
    v = value.strip()
    if not v:
        raise ValueError("دلیل رد پرداخت نمی‌تواند خالی باشد.")
    if len(v) > 500:
        raise ValueError("دلیل رد پرداخت حداکثر ۵۰۰ کاراکتر است.")
    return v
