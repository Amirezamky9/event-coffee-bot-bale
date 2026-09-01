"""Input validators: Persian digits, phone/postal/name rules."""

from __future__ import annotations

import pytest

from app.validation import (
    normalize_digits,
    validate_address,
    validate_name,
    validate_phone,
    validate_postal_code,
    validate_reject_reason,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("۰۹۱۲۳۴۵۶۷۸۹", "09123456789"),
        ("٠١٢٣٤٥٦٧٨٩", "0123456789"),
        ("123-۴۵", "123-45"),
    ],
)
def test_normalize_digits(value, expected):
    assert normalize_digits(value) == expected


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("علی", True),
        ("علی محمدی", True),
        ("آرش", True),
        ("O'Brien", True),
        ("Jane-Anne", True),
        ("علی123", False),
        ("ع", False),  # 1 char
        ("", False),
        ("  ", False),
    ],
)
def test_validate_name(value, ok):
    if ok:
        assert validate_name(value) == value.strip()
    else:
        with pytest.raises(ValueError):
            validate_name(value)


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("09123456789", True),
        ("۰۹۱۲۳۴۵۶۷۸۹", True),  # Persian digits
        ("0912 345 6789", True),  # spaces stripped
        ("0912-345-6789", True),  # hyphens stripped
        ("02123456789", False),  # landline, not 09...
        ("123", False),
        ("0912345678", False),  # 10 digits
        ("091234567890", False),  # 12 digits
        ("abc", False),
    ],
)
def test_validate_phone(value, ok):
    if ok:
        assert validate_phone(value) == "09123456789"
    else:
        with pytest.raises(ValueError):
            validate_phone(value)


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("1234567890", True),
        ("۱۲۳۴۵۶۷۸۹۰", True),  # Persian digits
        ("12345", False),
        ("123456789", False),  # 9 digits
        ("12345678901", False),  # 11 digits
        ("123456789a", False),
        ("", False),
    ],
)
def test_validate_postal_code(value, ok):
    if ok:
        assert validate_postal_code(value) == "1234567890"
    else:
        with pytest.raises(ValueError):
            validate_postal_code(value)


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("خیابان آزادی، کوچه دوازدهم، پلاک ۵", True),
        ("تهران", True),  # >= 5 chars
        ("abcde", True),
        ("", False),
        ("   ", False),
        ("abcd", False),  # 4 chars
    ],
)
def test_validate_address(value, ok):
    if ok:
        assert validate_address(value) == value.strip()
    else:
        with pytest.raises(ValueError):
            validate_address(value)


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("فیش ناخواناست", True),
        ("مبلغ واریزی کمتر از فاکتور است", True),
        ("a", True),
        ("x" * 500, True),
        ("", False),
        ("   ", False),
        ("\n\t  ", False),
        ("x" * 501, False),
    ],
)
def test_validate_reject_reason(value, ok):
    if ok:
        assert validate_reject_reason(value) == value.strip()
    else:
        with pytest.raises(ValueError):
            validate_reject_reason(value)
