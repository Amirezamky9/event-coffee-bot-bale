"""Category 8 UX regression: prompt ID tracking and cleanup during text entry."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from app.edit_utils import PROMPT_KEY, cleanup_prompt, send_prompt
from app.handlers import customer as customer_mod
from app.handlers import manager as manager_mod


@dataclass
class _FakeBot:
    deleted: list[tuple[int, int]] = field(default_factory=list)
    sent: list[tuple[str, int, str, dict]] = field(default_factory=list)

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        self.deleted.append((chat_id, message_id))

    async def send_message(self, chat_id: int, text: str, **kwargs: object) -> None:
        self.sent.append(("send_message", chat_id, text, kwargs))


@dataclass
class _SentMsg:
    message_id: int
    text: str = ""
    reply_markup: object = None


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
        self._next_id = 200

    async def answer(self, text: str, **kwargs: object) -> _SentMsg:
        self.sent.append((text, kwargs))
        self._next_id += 1
        return _SentMsg(
            message_id=self._next_id,
            text=text,
            reply_markup=kwargs.get("reply_markup"),
        )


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
        self.message = message or SimpleNamespace(
            message_id=100,
            chat=SimpleNamespace(id=user_id),
            text="",
            edit_text=_dummy_edit,
        )
        self.alerts: list[tuple[tuple, dict]] = []
        self.edited: list[tuple[str, dict]] = []

    async def answer(self, *args: object, **kwargs: object) -> None:
        self.alerts.append((args, kwargs))


async def _dummy_edit(*args: object, **kwargs: object) -> None:
    pass


def _ctx(user_id: int = 42) -> FSMContext:
    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    return FSMContext(storage=storage, key=key)


class _FakeAdminSettings:
    admin_ids = {111, 222}
    admin_contact_label = "@adminfoo"

    def is_admin(self, user_id: int) -> bool:
        return user_id in self.admin_ids


async def test_send_prompt_tracks_id_and_cleans_prior():
    bot = _FakeBot()
    ctx = _ctx(42)
    msg = _Message("hi", user_id=42, bot=bot)

    # 1. First prompt
    sent1 = await send_prompt(msg, ctx, "Prompt 1")
    assert sent1 is not None
    data = await ctx.get_data()
    assert data[PROMPT_KEY] == sent1.message_id
    assert len(bot.deleted) == 0

    # 2. Second prompt cleans prior
    sent2 = await send_prompt(msg, ctx, "Prompt 2")
    assert sent2 is not None
    data = await ctx.get_data()
    assert data[PROMPT_KEY] == sent2.message_id
    assert bot.deleted == [(42, sent1.message_id)]


async def test_cleanup_prompt_suppresses_exceptions():
    ctx = _ctx(42)
    await ctx.update_data({PROMPT_KEY: 999})

    class _FailingBot:
        async def delete_message(self, chat_id: int, message_id: int) -> None:
            raise RuntimeError("Telegram API network error")

    # Must not raise
    await cleanup_prompt(_FailingBot(), 42, ctx)


async def test_checkout_step_progression_tracks_and_cleans_prompts(seeded):
    bot = _FakeBot()
    ctx = _ctx(42)

    # Seed cart
    async with seeded.session() as session:
        prods, _, _ = await customer_mod.catalog.public_page(session, 1)
        await customer_mod.accounts.upsert_user(
            session,
            tg_id=42,
            username="tester",
            display_name="Tester",
        )
        await customer_mod.cart.add_or_bump(
            session,
            user_id=42,
            product_id=prods[0].id,
            weight="250",
            grind_key="w",
            qty=1,
        )

    # Start checkout from callback
    call_msg = SimpleNamespace(
        message_id=101,
        chat=SimpleNamespace(id=42),
        edit_text=_dummy_edit,
    )
    call = _Call("cart:checkout", user_id=42, bot=bot, message=call_msg)
    await customer_mod.checkout_start(call, ctx, seeded)

    data = await ctx.get_data()
    assert data.get(PROMPT_KEY) == 101

    # 1. first_name -> advances to last_name
    msg1 = _Message("علی", user_id=42, bot=bot)
    await customer_mod.checkout_first_name(msg1, ctx, seeded)
    assert (42, 101) in bot.deleted
    data1 = await ctx.get_data()
    prompt1_id = data1.get(PROMPT_KEY)
    assert prompt1_id is not None

    # 2. Invalid last_name -> replaces error prompt cleanly
    bad_msg = _Message("1234", user_id=42, bot=bot)
    await customer_mod.checkout_last_name(bad_msg, ctx, seeded)
    assert (42, prompt1_id) in bot.deleted
    data_bad = await ctx.get_data()
    prompt_bad_id = data_bad.get(PROMPT_KEY)
    assert prompt_bad_id is not None

    # 3. Valid last_name -> advances to phone
    msg2 = _Message("محمدی", user_id=42, bot=bot)
    await customer_mod.checkout_last_name(msg2, ctx, seeded)
    assert (42, prompt_bad_id) in bot.deleted


async def test_checkout_edit_field_tracks_prompt():
    ctx = _ctx(42)
    call_msg = SimpleNamespace(
        message_id=303,
        chat=SimpleNamespace(id=42),
        edit_text=_dummy_edit,
    )
    call = _Call("edit:phone", user_id=42, message=call_msg)
    await customer_mod.checkout_edit_field(call, ctx)

    data = await ctx.get_data()
    assert data.get(PROMPT_KEY) == 303


async def test_admin_product_add_wizard_tracks_and_cleans_prompts(monkeypatch):
    monkeypatch.setattr(manager_mod, "get_settings", lambda: _FakeAdminSettings())
    bot = _FakeBot()
    ctx = _ctx(111)

    # 1. Start add product
    call_msg = SimpleNamespace(
        message_id=401,
        chat=SimpleNamespace(id=111),
        edit_text=_dummy_edit,
    )
    call = _Call("admin:add_product", user_id=111, bot=bot, message=call_msg)
    await manager_mod.add_product_start(call, ctx)
    assert (await ctx.get_data()).get(PROMPT_KEY) == 401

    # 2. Enter name -> prompt stock
    msg_name = _Message("قهوه جدید", user_id=111, bot=bot, chat_id=111)
    await manager_mod.add_product_name(msg_name, ctx)
    assert (111, 401) in bot.deleted
    stock_prompt_id = (await ctx.get_data()).get(PROMPT_KEY)
    assert stock_prompt_id is not None

    # 3. Enter stock -> prompt price
    msg_stock = _Message("5000", user_id=111, bot=bot, chat_id=111)
    await manager_mod.add_product_stock(msg_stock, ctx)
    assert (111, stock_prompt_id) in bot.deleted


async def test_admin_reject_reason_tracks_and_cleans_prompt(monkeypatch, seeded):
    monkeypatch.setattr(manager_mod, "get_settings", lambda: _FakeAdminSettings())
    bot = _FakeBot()
    ctx = _ctx(111)
    await ctx.update_data(pending_reject_order_id=1)

    # Call rej -> edit_text body
    call_msg = SimpleNamespace(
        message_id=501,
        chat=SimpleNamespace(id=111),
        edit_text=_dummy_edit,
    )
    call = _Call("admin:pay:final:rej:1", user_id=111, bot=bot, message=call_msg)
    await manager_mod.admin_pay(call, ctx, seeded)
    assert (await ctx.get_data()).get(PROMPT_KEY) == 501

    # Bad reason -> replaces error prompt
    bad_msg = _Message("   ", user_id=111, bot=bot, chat_id=111)
    await manager_mod.reject_reason(bad_msg, ctx, seeded)
    assert (111, 501) in bot.deleted
    bad_prompt_id = (await ctx.get_data()).get(PROMPT_KEY)
    assert bad_prompt_id is not None
