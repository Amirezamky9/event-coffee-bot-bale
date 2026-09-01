"""Regression: render templates with the EXACT dict shapes the services emit.

These used to KeyError at runtime: cart items carry ``grind_key`` (not
``grind``) and customer rows carry ``display_name`` (not ``display``). The
handlers build these bodies on every view, so a shape mismatch is a live
crash — not a cosmetic one.
"""

from __future__ import annotations

from app import texts
from app.handlers.customer import _cart_line, _show_review


async def test_customer_line_renders_with_service_shape(seeded):
    """accounts.list_customers emits display_name/phone/order_count."""
    row = {"platform_user_id": 1, "display_name": "علی", "phone": "0912", "order_count": 3}
    rendered = texts.CUSTOMER_LINE.format(**row)
    assert "علی" in rendered and "0912" in rendered and "3" in rendered


async def test_cart_line_renders_with_service_shape(seeded):
    """cart.list_items emits grind_key, not grind."""
    item = {
        "id": 1,
        "name": "Espresso",
        "price": 100_000,
        "weight": "250",
        "grind_key": "g",
        "qty": 2,
        "line_total": 200_000,
    }
    line = _cart_line(item)
    assert "آسیاب‌شده" in line
    assert "Espresso" in line


async def test_cart_line_escapes_user_input(seeded):
    item = {
        "id": 1,
        "name": "<script>alert('x')</script>",
        "price": 1,
        "weight": "250",
        "grind_key": "w",
        "qty": 1,
        "line_total": 1,
    }
    line = _cart_line(item)
    assert "<script>" not in line
    assert "&lt;script&gt;" in line


async def test_show_review_escapes_freeform_address(seeded):
    """S1: the checkout review renders user data under HTML parse mode. A
    hostile address (free-form field) must be escaped or Telegram rejects the
    message with 'can't parse entities'."""
    from types import SimpleNamespace

    from aiogram.fsm.context import FSMContext
    from aiogram.fsm.storage.base import StorageKey
    from aiogram.fsm.storage.memory import MemoryStorage

    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=7, user_id=7)
    ctx = FSMContext(storage=storage, key=key)
    await ctx.update_data(
        first_name="علی",
        last_name="محمدی",
        phone="09123456789",
        postal_code="1234567890",
        address="خیابان <b>آزادی</b> & کوچه ۵",
    )

    sent: list[str] = []

    async def _answer(text: str, **kw: object) -> None:
        sent.append(text)

    msg = SimpleNamespace(
        from_user=SimpleNamespace(id=7),
        photo=None,
        bot=None,
        answer=_answer,
    )
    await _show_review(msg, ctx, seeded)
    assert sent
    body = sent[0]
    # raw HTML tags stripped — escaped form preserved
    assert "<b>آزادی</b>" not in body
    assert "خیابان &lt;b&gt;آزادی&lt;/b&gt; &amp; کوچه ۵" in body


def test_help_text_no_sms_claim():
    assert "پیامک" not in texts.HELP_TEXT
    assert "در همین ربات" in texts.HELP_TEXT


def test_admin_event_labels_render_persian():
    from app.handlers.manager import _admin_event_label

    for raw_event, expected_persian in texts.EVENT_LABELS.items():
        assert _admin_event_label(raw_event) == expected_persian
    assert _admin_event_label("status:shipped") == "ارسال شد"
    assert _admin_event_label("status:new") == "در انتظار پرداخت"


def test_payment_instructions_trust_copy():
    prompt = texts.PAYMENT_INSTRUCTIONS.format(card="6037991812345678", holder="علی محمدی")
    assert "مبلغ دقیق سفارش" in prompt
    assert "فقط به کارت زیر" in prompt
    assert "در همین ربات" in prompt
    assert "اطلاعات حساس غیرمرتبط" in prompt


def test_welcome_value_proposition_and_no_unsupported_claims():
    assert "EVENT" in texts.WELCOME
    assert "انتخاب وزن بسته‌بندی" in texts.WELCOME
    assert "ثبت سفارش" in texts.WELCOME
    assert "مشاهده وضعیت‌های ثبت‌شده" in texts.WELCOME
    # Guard against unevidenced marketing claims and unsupported speed/fulfillment implications
    assert "ثبت سریع" not in texts.WELCOME
    assert "تا تحویل" not in texts.WELCOME
    assert "ساعت" not in texts.WELCOME
    assert "تضمین" not in texts.WELCOME
    assert "رایگان" not in texts.WELCOME


def test_checkout_step_progression_prompts():
    assert "مرحله ۱ از ۵" in texts.NAME_PROMPT
    assert "مرحله ۲ از ۵" in texts.LAST_NAME_PROMPT
    assert "مرحله ۳ از ۵" in texts.PHONE_PROMPT
    assert "مرحله ۴ از ۵" in texts.POSTAL_PROMPT
    assert "مرحله ۵ از ۵" in texts.ADDRESS_PROMPT
    assert "اطلاعات ارسال" in texts.CHECKOUT_START
    assert "بازگشت به سبد" in texts.CHECKOUT_START


