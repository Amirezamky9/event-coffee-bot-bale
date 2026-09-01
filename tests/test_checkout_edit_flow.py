"""D2 + resubmit-notify regression: editing ONE checkout field returns to the
summary without re-asking the others, and «ارسال مجدد فیش» notifies admins.

Handlers are called directly with plain stubs; services run against the seeded
in-memory SQLite manager (no Telegram network).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from app import texts
from app.db.models import Order
from app.handlers import customer as customer_mod
from app.handlers import manager as manager_mod
from app.handlers.customer import (
    _payment_prompt,
    checkout_address,
    checkout_confirm,
    checkout_edit,
    checkout_edit_field,
    checkout_first_name,
    checkout_last_name,
    checkout_phone,
    checkout_postal,
    payment_resubmit,
)
from app.services import accounts, cart, catalog, purchase
from app.services import checkout as checkout_svc
from app.states import Checkout, Payment


@dataclass
class _Message:
    text: str
    user_id: int = 42
    bot: object = None

    def __post_init__(self) -> None:
        self.from_user = SimpleNamespace(id=self.user_id)
        self.sent: list[tuple[str, dict]] = []

    async def answer(self, text: str, **kwargs: object) -> None:
        self.sent.append((text, kwargs))


def _msg(text: str, user_id: int = 42) -> _Message:
    return _Message(text, user_id=user_id)


@dataclass
class _Call:
    data: str
    user_id: int = 42
    bot: object = None
    message: object = field(default_factory=SimpleNamespace)

    def __post_init__(self) -> None:
        self.from_user = SimpleNamespace(id=self.user_id)

    async def answer(self, *args: object, **kwargs: object) -> None:
        pass


def _call(data: str, user_id: int = 42, bot: object = None) -> _Call:
    return _Call(data, user_id=user_id, bot=bot)


@dataclass
class _FakeBot:
    sent: list = field(default_factory=list)

    async def send_message(self, chat_id: int, text: str, **kwargs: object) -> None:
        self.sent.append(("send_message", chat_id, text, kwargs))

    async def send_photo(self, chat_id: int, photo: str, caption: str, **kwargs: object) -> None:
        self.sent.append(("send_photo", chat_id, photo, caption, kwargs))


class _FakeSettings:
    admin_ids = {111, 222}
    admin_contact_label = "@adminfoo"
    card_number = "6104-1111-2222-3333"
    card_holder = "Ali"


def _ctx(user_id: int = 42) -> FSMContext:
    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    return FSMContext(storage=storage, key=key)


async def _seed_cart(seeded, user_id: int = 42) -> int:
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
            qty=1,
        )
        return products[0].id


async def _fill_checkout(ctx: FSMContext, seeded) -> None:
    await checkout_first_name(_msg("علی"), ctx, seeded)
    await checkout_last_name(_msg("محمدی"), ctx, seeded)
    await checkout_phone(_msg("09123456789"), ctx, seeded)
    await checkout_postal(_msg("1234567890"), ctx, seeded)
    await checkout_address(_msg("خیابان آزادی، پلاک ۵"), ctx, seeded)


async def _make_rejected_order(seeded, user_id: int = 42) -> Order:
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
            qty=1,
        )
        order = await checkout_svc.commit_order(
            session,
            user_id=user_id,
            first_name="علی",
            last_name="محمدی",
            phone="09123456789",
            postal_code="1234567890",
            address="خیابان آزادی، پلاک ۵",
        )
        await purchase.reject_payment(session, order.id, "فیش خوانا نیست")
        return order


# --- D2: edit ONE field → straight back to summary ---------------------------

async def test_render_cart_formats_total(monkeypatch, seeded):
    await _seed_cart(seeded)
    rendered = []

    async def capture_edit(call, body, markup):
        rendered.append((body, markup))

    monkeypatch.setattr(customer_mod, "edit_text", capture_edit)
    await customer_mod._render_cart(_call("cart"), seeded)

    body, _ = rendered[0]
    assert texts.CART_TOTAL.format(total="150,000") in body
    assert "{total}" not in body


async def test_edit_phone_returns_to_summary_without_asking_others(seeded):
    await _seed_cart(seeded)
    ctx = _ctx()
    await _fill_checkout(ctx, seeded)
    assert await ctx.get_state() == Checkout.review.state

    # tap «ویرایش» then pick phone
    await checkout_edit(_call("checkout:edit"), ctx)
    assert await ctx.get_state() == Checkout.editing.state
    await checkout_edit_field(_call("edit:phone"), ctx)
    assert await ctx.get_state() == Checkout.phone.state

    # submit the NEW phone
    new_msg = _msg("09991234567")
    await checkout_phone(new_msg, ctx, seeded)

    # must land BACK on review, never on the next field
    assert await ctx.get_state() == Checkout.review.state
    data = await ctx.get_data()
    assert data["phone"] == "09991234567"
    assert data.get("editing_field") is None

    rendered = new_msg.sent[-1][0]
    assert "09991234567" in rendered
    assert "09123456789" not in rendered
    # the review only asks for confirm/edit/back — no new field prompt
    assert "کد پستی خود را" not in rendered


async def test_edit_address_commits_with_updated_field(seeded):
    await _seed_cart(seeded)
    ctx = _ctx()
    await _fill_checkout(ctx, seeded)

    await checkout_edit(_call("checkout:edit"), ctx)
    await checkout_edit_field(_call("edit:address"), ctx)
    await checkout_address(_msg("خیابان ولیعصر، کوچه یک"), ctx, seeded)

    await checkout_confirm(_call("checkout:confirm"), ctx, seeded)
    assert await ctx.get_state() == Payment.awaiting_receipt.state
    async with seeded.session() as session:
        order = await session.get(Order, 1)
        assert order is not None
        assert order.shipping["address"] == "خیابان ولیعصر، کوچه یک"
        assert order.shipping["phone"] == "09123456789"


async def test_edit_rejects_invalid_new_phone_stays_in_state(seeded):
    await _seed_cart(seeded)
    ctx = _ctx()
    await _fill_checkout(ctx, seeded)

    await checkout_edit(_call("checkout:edit"), ctx)
    await checkout_edit_field(_call("edit:phone"), ctx)
    # invalid phone → stays in phone state, review not shown
    bad = _msg("123")
    await checkout_phone(bad, ctx, seeded)
    assert await ctx.get_state() == Checkout.phone.state
    assert (await ctx.get_data())["phone"] == "09123456789"  # unchanged


# --- D3: resubmit notifies each admin ----------------------------------------

async def test_resubmit_notifies_each_admin(seeded, monkeypatch):
    order = await _make_rejected_order(seeded)
    fake = _FakeBot()

    monkeypatch.setattr(customer_mod, "get_settings", lambda: _FakeSettings())

    await payment_resubmit(_call(f"payment:resubmit:{order.id}", bot=fake), _ctx(), seeded)

    sent_texts = [t for m, c, t, _ in fake.sent if m == "send_message"]
    assert len(sent_texts) == 2
    for text in sent_texts:
        assert f"#{order.id}" in text
        assert "فیش" in text
    chat_ids = [c for m, c, *rest in fake.sent if m == "send_message"]
    assert sorted(chat_ids) == [111, 222]
    # purchase.resubmit_receipt moved the order back to 'new' (photo accepted next)
    async with seeded.session() as session:
        assert (await session.get(Order, order.id)).status == "new"


async def test_payment_prompt_contains_support_contact(monkeypatch):
    monkeypatch.setattr(customer_mod, "get_settings", lambda: _FakeSettings())
    body = _payment_prompt()
    assert texts.SUPPORT_LINE.format(contact="@adminfoo") in body


async def test_reject_notice_contains_support_contact(seeded, monkeypatch):
    order = await _make_rejected_order(seeded)
    fake = _FakeBot()

    monkeypatch.setattr(manager_mod, "get_settings", lambda: _FakeSettings())
    await manager_mod._notify_customer(
        _call("", bot=fake),
        seeded,
        order,
        approved=False,
        reason="فیش خوانا نیست",
    )
    sent = [(m, c, t, kw) for m, c, t, kw in fake.sent if m == "send_message"]
    assert sent
    for _, _, text, _ in sent:
        assert "@adminfoo" in text
    # the reject message carries the «ارسال مجدد فیش» button for the customer
    _, _, _, kw = sent[-1]
    markup = kw.get("reply_markup")
    assert markup is not None
    payloads = [
        btn.callback_data
        for row in markup.inline_keyboard
        for btn in row
        if btn.callback_data
    ]
    assert f"payment:resubmit:{order.id}" in payloads
