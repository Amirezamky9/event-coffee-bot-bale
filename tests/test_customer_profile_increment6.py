"""Increment 6: Behavior-level tests for reusable customer shipping profile and fast checkout.

TDD Vertical Slices:
1. First checkout persists full shipping profile in DB User row.
2. Subsequent checkout with complete profile skips re-entry prompts and renders review directly.
3. Confirming fast checkout uses saved profile and commits order with immutable snapshot.
4. Partial/missing profile fails closed: preloads valid fields and prompts ONLY missing fields.
5. Corrupted/invalid fields in DB fail closed (fail validation -> prompted cleanly, no crash).
6. Single-field edit updates the field, returns to summary, and updates User profile on confirm.
7. Snapshot immutability: modifying User profile later does NOT alter prior order shipping snapshot.
8. Privacy & authorization: unauthorized user cannot view another customer's order shipping details.
9. Abandoned/cancelled checkout does NOT persist partial profile to DB before confirm.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy import select

from app import texts
from app.db.models import Order, User
from app.handlers import customer as customer_mod
from app.services import accounts, cart, catalog
from app.services import checkout as checkout_svc
from app.states import Checkout, Payment


@pytest.fixture(autouse=True)
def _patch_edit_text(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _mock_edit_text(call: Any, text: str, kb: Any = None, **kwargs: Any) -> None:
        if hasattr(call, "edited"):
            call.edited.append((text, {"reply_markup": kb, **kwargs}))

    monkeypatch.setattr(customer_mod, "edit_text", _mock_edit_text)


@dataclass
class _Message:
    text: str = ""
    user_id: int = 42
    bot: object = None
    chat_id: int = 42

    def __post_init__(self) -> None:
        self.from_user = SimpleNamespace(id=self.user_id, full_name="User", username="user")
        self.chat = SimpleNamespace(id=self.chat_id)
        self.sent: list[tuple[str, dict]] = []

    async def answer(self, text: str, **kwargs: object) -> SimpleNamespace:
        self.sent.append((text, kwargs))
        return SimpleNamespace(
            message_id=200 + len(self.sent), text=text, reply_markup=kwargs.get("reply_markup")
        )


def _msg(text: str, user_id: int = 42) -> _Message:
    return _Message(text, user_id=user_id)


class _Call:
    def __init__(
        self,
        data: str,
        user_id: int = 42,
        bot: object = None,
        message: object = None,
    ) -> None:
        self.data = data
        self.user_id = user_id
        self.bot = bot
        self.from_user = SimpleNamespace(id=self.user_id, full_name="User", username="user")
        self.edited: list[tuple[str, dict]] = []
        self.alerts: list[tuple[tuple, dict]] = []
        self.message = message or SimpleNamespace(
            message_id=100,
            chat=SimpleNamespace(id=user_id),
            text="",
        )

    async def answer(self, *args: object, **kwargs: object) -> None:
        self.alerts.append((args, kwargs))


def _call(data: str, user_id: int = 42, bot: object = None) -> _Call:
    return _Call(data, user_id=user_id, bot=bot)


def _ctx(user_id: int = 42) -> FSMContext:
    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    return FSMContext(storage=storage, key=key)


async def _seed_user_cart(seeded, user_id: int = 42) -> int:
    async with seeded.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        await accounts.upsert_user(
            session, tg_id=user_id, username="tester", display_name="Test User"
        )
        await cart.add_or_bump(
            session,
            user_id=user_id,
            product_id=products[0].id,
            weight="250",
            grind_key="w",
            qty=2,
        )
        return products[0].id


async def test_first_checkout_persists_full_shipping_profile_in_user_table(seeded):
    """Slice 1: First checkout with all 5 fields persists first_name, last_name,
    phone, postal_code, and address into User DB row."""
    await _seed_user_cart(seeded, user_id=101)

    async with seeded.session() as session:
        order = await checkout_svc.commit_order(
            session,
            user_id=101,
            first_name="رضا",
            last_name="حسینی",
            phone="09121112233",
            postal_code="1234567890",
            address="تهران، خیابان آزادی، پلاک ۱۰",
        )
        assert order.id is not None
        assert order.shipping["first_name"] == "رضا"
        assert order.shipping["last_name"] == "حسینی"

        user = await session.get(User, 101)
        assert user is not None
        assert user.first_name == "رضا"
        assert user.last_name == "حسینی"
        assert user.phone == "09121112233"
        assert user.postal_code == "1234567890"
        assert user.address == "تهران، خیابان آزادی، پلاک ۱۰"


async def test_subsequent_checkout_with_complete_profile_skips_prompts(
    seeded,
):
    """Slice 2: A customer with a complete profile enters checkout and lands directly
    on the review summary without being prompted for any individual fields."""
    await _seed_user_cart(seeded, user_id=102)

    # Pre-populate complete profile in DB
    async with seeded.session() as session:
        user = await session.get(User, 102)
        assert user is not None
        user.first_name = "مریم"
        user.last_name = "کاظمی"
        user.phone = "09351112233"
        user.postal_code = "9876543210"
        user.address = "اصفهان، میدان نقش جهان، پلاک ۲۰"
        await session.commit()

    ctx = _ctx(102)
    call = _call("cart:checkout", user_id=102)
    await customer_mod.checkout_start(call, ctx, seeded)

    # State must be review immediately (no first_name state)
    assert await ctx.get_state() == Checkout.review.state

    # Data in FSM must be preloaded from profile
    data = await ctx.get_data()
    assert data["first_name"] == "مریم"
    assert data["last_name"] == "کاظمی"
    assert data["phone"] == "09351112233"
    assert data["postal_code"] == "9876543210"
    assert data["address"] == "اصفهان، میدان نقش جهان، پلاک ۲۰"

    # Message must be edited with review summary
    assert len(call.edited) == 1
    body, kwargs = call.edited[0]
    assert texts.CHECKOUT_REVIEW_TITLE in body
    assert "مریم" in body
    assert "کاظمی" in body
    assert "09351112233" in body
    assert "9876543210" in body
    assert "اصفهان، میدان نقش جهان" in body

    # Must have confirm and edit buttons
    markup = kwargs.get("reply_markup")
    assert markup is not None
    callbacks = [btn.callback_data for row in markup.inline_keyboard for btn in row]
    assert "checkout:confirm" in callbacks
    assert "checkout:edit" in callbacks
    assert "cart:back" in callbacks


async def test_subsequent_checkout_confirm_uses_saved_profile_and_creates_order(seeded):
    """Slice 3: Direct confirmation of fast checkout commits order with exact profile snapshot."""
    await _seed_user_cart(seeded, user_id=103)

    async with seeded.session() as session:
        user = await session.get(User, 103)
        assert user is not None
        user.first_name = "احسان"
        user.last_name = "نوری"
        user.phone = "09124445566"
        user.postal_code = "1122334455"
        user.address = "شیراز، بلوار ارم، پلاک ۳۰"
        await session.commit()

    ctx = _ctx(103)
    call_start = _call("cart:checkout", user_id=103)
    await customer_mod.checkout_start(call_start, ctx, seeded)

    call_confirm = _call("checkout:confirm", user_id=103)
    await customer_mod.checkout_confirm(call_confirm, ctx, seeded)

    assert await ctx.get_state() == Payment.awaiting_receipt.state

    async with seeded.session() as session:
        orders = (
            await session.scalars(
                select(Order).where(Order.user_id == 103).order_by(Order.id.desc())
            )
        ).all()
        assert len(orders) == 1
        order = orders[0]
        assert order.status == "new"
        assert order.shipping["first_name"] == "احسان"
        assert order.shipping["last_name"] == "نوری"
        assert order.shipping["phone"] == "09124445566"
        assert order.shipping["postal_code"] == "1122334455"
        assert order.shipping["address"] == "شیراز، بلوار ارم، پلاک ۳۰"


async def test_partial_profile_prompts_only_missing_fields(seeded):
    """Slice 4: A partial profile (e.g. name only) preloads existing fields and prompts
    only the missing ones in sequence before reaching the review summary."""
    await _seed_user_cart(seeded, user_id=104)

    # User only has first_name and last_name in DB
    async with seeded.session() as session:
        user = await session.get(User, 104)
        assert user is not None
        user.first_name = "سارا"
        user.last_name = "احمدی"
        user.phone = None
        user.postal_code = None
        user.address = None
        await session.commit()

    ctx = _ctx(104)
    call = _call("cart:checkout", user_id=104)
    await customer_mod.checkout_start(call, ctx, seeded)

    # First missing field is phone! (Skips first_name and last_name prompts)
    assert await ctx.get_state() == Checkout.phone.state
    assert len(call.edited) == 1
    assert texts.PHONE_PROMPT in call.edited[0][0]

    # Enter phone -> next missing is postal_code
    msg_phone = _msg("09129998877", user_id=104)
    await customer_mod.checkout_phone(msg_phone, ctx, seeded)
    assert await ctx.get_state() == Checkout.postal_code.state
    assert texts.POSTAL_PROMPT in msg_phone.sent[-1][0]

    # Enter postal_code -> next missing is address
    msg_postal = _msg("1234567890", user_id=104)
    await customer_mod.checkout_postal(msg_postal, ctx, seeded)
    assert await ctx.get_state() == Checkout.address.state
    assert texts.ADDRESS_PROMPT in msg_postal.sent[-1][0]

    # Enter address -> all complete -> review summary
    msg_addr = _msg("مشهد، خیابان امام رضا، کوچه سوم", user_id=104)
    await customer_mod.checkout_address(msg_addr, ctx, seeded)
    assert await ctx.get_state() == Checkout.review.state

    review_text = msg_addr.sent[-1][0]
    assert texts.CHECKOUT_REVIEW_TITLE in review_text
    assert "سارا" in review_text
    assert "احمدی" in review_text
    assert "09129998877" in review_text
    assert "1234567890" in review_text
    assert "مشهد، خیابان امام رضا" in review_text


async def test_partial_profile_with_only_address_missing_prompts_only_address(seeded):
    """Slice 5: When 4 out of 5 fields are present, only the 5th (address) is prompted."""
    await _seed_user_cart(seeded, user_id=105)

    async with seeded.session() as session:
        user = await session.get(User, 105)
        assert user is not None
        user.first_name = "کیوان"
        user.last_name = "راد"
        user.phone = "09127778899"
        user.postal_code = "5544332211"
        user.address = None
        await session.commit()

    ctx = _ctx(105)
    call = _call("cart:checkout", user_id=105)
    await customer_mod.checkout_start(call, ctx, seeded)

    assert await ctx.get_state() == Checkout.address.state
    assert texts.ADDRESS_PROMPT in call.edited[0][0]

    msg_addr = _msg("تبریز، خیابان ارتش، پلاک ۴۰", user_id=105)
    await customer_mod.checkout_address(msg_addr, ctx, seeded)
    assert await ctx.get_state() == Checkout.review.state
    assert "کیوان" in msg_addr.sent[-1][0]
    assert "تبریز، خیابان ارتش" in msg_addr.sent[-1][0]


async def test_invalid_stored_profile_field_fails_closed_and_requires_reentry(seeded):
    """Slice 6: Corrupted phone format in DB fails validation, dropped, prompted cleanly."""
    await _seed_user_cart(seeded, user_id=106)

    async with seeded.session() as session:
        user = await session.get(User, 106)
        assert user is not None
        user.first_name = "امید"
        user.last_name = "پاکزاد"
        user.phone = "123"  # invalid phone
        user.postal_code = "1234567890"
        user.address = "تهران، میدان ونک"
        await session.commit()

    ctx = _ctx(106)
    call = _call("cart:checkout", user_id=106)
    # Must not raise KeyError or ValidationError
    await customer_mod.checkout_start(call, ctx, seeded)

    # Must prompt for phone because DB phone was invalid
    assert await ctx.get_state() == Checkout.phone.state
    assert texts.PHONE_PROMPT in call.edited[0][0]

    # Provide valid phone -> goes straight to review (since other 4 fields are valid)
    msg_phone = _msg("09125556677", user_id=106)
    await customer_mod.checkout_phone(msg_phone, ctx, seeded)
    assert await ctx.get_state() == Checkout.review.state
    assert "امید" in msg_phone.sent[-1][0]
    assert "09125556677" in msg_phone.sent[-1][0]


async def test_edit_single_field_from_reusable_profile_updates_user_on_confirm(seeded):
    """Slice 7: Editing a single field from fast checkout summary updates the field,
    shows summary with new value, and updates User DB row upon order confirm."""
    await _seed_user_cart(seeded, user_id=107)

    async with seeded.session() as session:
        user = await session.get(User, 107)
        assert user is not None
        user.first_name = "حمید"
        user.last_name = "مرادی"
        user.phone = "09121113355"
        user.postal_code = "1112223334"
        user.address = "آدرس قدیمی پلاک ۱"
        await session.commit()

    ctx = _ctx(107)
    await customer_mod.checkout_start(_call("cart:checkout", user_id=107), ctx, seeded)
    assert await ctx.get_state() == Checkout.review.state

    # Tap edit -> pick address
    await customer_mod.checkout_edit(_call("checkout:edit", user_id=107), ctx)
    assert await ctx.get_state() == Checkout.editing.state

    await customer_mod.checkout_edit_field(_call("edit:address", user_id=107), ctx)
    assert await ctx.get_state() == Checkout.address.state

    # Submit new address -> straight back to review
    msg_new_addr = _msg("آدرس جدید پلاک ۹۹", user_id=107)
    await customer_mod.checkout_address(msg_new_addr, ctx, seeded)
    assert await ctx.get_state() == Checkout.review.state
    assert "آدرس جدید پلاک ۹۹" in msg_new_addr.sent[-1][0]
    assert "آدرس قدیمی" not in msg_new_addr.sent[-1][0]

    # Confirm order
    await customer_mod.checkout_confirm(_call("checkout:confirm", user_id=107), ctx, seeded)

    # Verify User DB row is updated with new address
    async with seeded.session() as session:
        updated_user = await session.get(User, 107)
        assert updated_user is not None
        assert updated_user.address == "آدرس جدید پلاک ۹۹"
        assert updated_user.first_name == "حمید"
        assert updated_user.phone == "09121113355"


async def test_order_shipping_snapshot_immutability_when_user_profile_changes_later(seeded):
    """Slice 8: Modifying User profile later does NOT alter prior order shipping snapshot."""
    await _seed_user_cart(seeded, user_id=108)

    async with seeded.session() as session:
        order1 = await checkout_svc.commit_order(
            session,
            user_id=108,
            first_name="پیمان",
            last_name="شمس",
            phone="09120001122",
            postal_code="1234567890",
            address="آدرس اول سفارش یک",
        )
        order1_id = order1.id

        # Directly update User row (as if edited in later order or admin)
        user = await session.get(User, 108)
        assert user is not None
        user.first_name = "پیمان جدید"
        user.address = "آدرس تغییر یافته کاربر"
        await session.commit()

    async with seeded.session() as session:
        refetched_order1 = await session.get(Order, order1_id)
        assert refetched_order1 is not None
        assert refetched_order1.shipping["first_name"] == "پیمان"
        assert refetched_order1.shipping["address"] == "آدرس اول سفارش یک"


async def test_user_privacy_isolation_cannot_access_other_user_order_detail(seeded):
    """Slice 9: User B cannot view User A's order shipping details via callback."""
    await _seed_user_cart(seeded, user_id=109)

    async with seeded.session() as session:
        order = await checkout_svc.commit_order(
            session,
            user_id=109,
            first_name="شخص",
            last_name="الف",
            phone="09120000001",
            postal_code="1111111111",
            address="آدرس محرمانه شخص الف",
        )
        order_id = order.id

    # User 200 attempts to read User 109's order detail
    call_intruder = _call(f"my:detail:{order_id}", user_id=200)
    await customer_mod.my_order_detail(call_intruder, seeded)

    # Must deny access and alert NOT_FOUND
    assert len(call_intruder.alerts) == 1
    assert call_intruder.alerts[0][0][0] == texts.NOT_FOUND
    assert len(call_intruder.edited) == 0


async def test_abandoned_checkout_does_not_mutate_db_user_profile(seeded):
    """Slice 10: In-flight FSM inputs before confirm do NOT write to DB User table."""
    await _seed_user_cart(seeded, user_id=110)

    ctx = _ctx(110)
    await customer_mod.checkout_start(_call("cart:checkout", user_id=110), ctx, seeded)
    await customer_mod.checkout_first_name(_msg("نام تستی", user_id=110), ctx, seeded)
    await customer_mod.checkout_last_name(_msg("فامیلی تستی", user_id=110), ctx, seeded)

    # Cancel before confirm
    await customer_mod.checkout_back(_call("cart:back", user_id=110), ctx, seeded)

    async with seeded.session() as session:
        user = await session.get(User, 110)
        assert user is not None
        assert user.first_name is None
        assert user.last_name is None
        assert user.phone is None
        assert user.address is None
