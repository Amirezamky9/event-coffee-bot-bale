from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message

from app.db.models import Order
from app.handlers import customer as customer_mod
from app.services import accounts, cart, catalog, checkout, purchase
from app.states import Payment


class _Call:
    def __init__(self, data: str, user_id: int = 42, message: object = None) -> None:
        self.data = data
        self.from_user = SimpleNamespace(id=user_id)
        self.bot = None
        self.message = message
        self.alerts: list[tuple[tuple, dict]] = []

    async def answer(self, *args: object, **kwargs: object) -> None:
        self.alerts.append((args, kwargs))


async def _order(db, user_id: int = 42) -> int:
    async with db.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        await accounts.upsert_user(session, tg_id=user_id, username="test", display_name="Test")
        await cart.add_or_bump(
            session,
            user_id=user_id,
            product_id=products[0].id,
            weight="250",
            grind_key="w",
            qty=1,
        )
        order = await checkout.commit_order(
            session,
            user_id=user_id,
            first_name="علی",
            last_name="محمدی",
            phone="09123456789",
            postal_code="1234567890",
            address="خیابان آزادی، پلاک ۵",
        )
        return order.id


def _fsm(user_id: int = 42) -> FSMContext:
    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    return FSMContext(storage=storage, key=key)


async def test_payment_cancel_uses_pending_guard_for_stale_order(seeded, monkeypatch):
    order_id = await _order(seeded)
    async with seeded.session() as session:
        await purchase.mark_paid(session, order_id)
    rendered: list[str] = []

    async def capture(call, text, kb=None, **kwargs):  # noqa: ARG001
        rendered.append(text)

    monkeypatch.setattr(customer_mod, "edit_text", capture)
    state = _fsm()
    await state.set_state(Payment.awaiting_receipt)
    await state.update_data(order_id=order_id)
    await customer_mod.payment_cancel(_Call("payment:cancel"), state, seeded)

    async with seeded.session() as session:
        assert (await session.get(Order, order_id)).status == purchase.STATUS_PAID
    assert rendered


async def test_payment_photo_requires_owner_and_new_order(seeded):
    order_id = await _order(seeded, user_id=42)
    sent: list[str] = []

    async def answer(text: str, **kwargs: object) -> None:
        sent.append(text)

    message = SimpleNamespace(
        from_user=SimpleNamespace(id=99),
        photo=[SimpleNamespace(file_id="forged", file_unique_id="u")],
        bot=None,
        answer=answer,
    )
    state = _fsm(99)
    await state.set_state(Payment.awaiting_receipt)
    await state.update_data(order_id=order_id)
    await customer_mod.payment_photo(message, state, seeded)
    assert sent and sent[0] == customer_mod.texts.ERROR_GENERIC

    async with seeded.session() as session:
        assert await purchase.receipt_count(session, order_id) == 0
        await purchase.mark_paid(session, order_id)
    sent.clear()
    state = _fsm(42)
    await state.set_state(Payment.awaiting_receipt)
    await state.update_data(order_id=order_id)
    message.from_user = SimpleNamespace(id=42)
    await customer_mod.payment_photo(message, state, seeded)
    assert sent and sent[0] == customer_mod.texts.ERROR_GENERIC


async def test_customer_orders_refresh_matches_menu_handler(seeded, monkeypatch):
    order_id = await _order(seeded, user_id=1)
    rendered: list[str] = []

    async def capture(call, text, kb=None, **kwargs):  # noqa: ARG001
        rendered.append(text)

    monkeypatch.setattr(customer_mod, "edit_text", capture)
    await customer_mod.my_orders(_Call("my:orders", user_id=1), seeded)
    assert rendered and f"#{order_id}" in rendered[0]


async def test_image_product_open_replaces_old_message_and_acknowledges(seeded, monkeypatch):
    fake_client = SimpleNamespace(send_photo=AsyncMock(return_value={"message_id": 777}))
    monkeypatch.setattr("app.services.bale_client.get_client", lambda: fake_client)
    message = MagicMock(spec=Message)
    message.chat = SimpleNamespace(id=42)
    message.answer = AsyncMock()
    message.delete = AsyncMock()
    call = _Call("product:view:2", message=message)
    state = _fsm()
    await customer_mod.product_view(call, seeded, state)
    fake_client.send_photo.assert_awaited_once()
    assert fake_client.send_photo.await_args.args[0] == 42
    message.answer.assert_awaited_once()
    message.delete.assert_awaited_once()
    assert (await state.get_data())["_product_photo_msg_id"] == 777
    assert call.alerts


async def test_image_product_selection_keeps_edit_in_place(seeded):
    message = MagicMock(spec=Message)
    message.edit_text = AsyncMock()
    call = _Call("pd:2:1000:w:1", message=message)
    await customer_mod.product_select(call, seeded)
    message.edit_text.assert_awaited_once()
    message.delete.assert_not_called()


async def test_image_product_open_falls_back_to_text(seeded, monkeypatch):
    fake_client = SimpleNamespace(
        send_photo=AsyncMock(side_effect=RuntimeError("bale unavailable"))
    )
    monkeypatch.setattr("app.services.bale_client.get_client", lambda: fake_client)
    message = MagicMock(spec=Message)
    message.chat = SimpleNamespace(id=42)
    message.edit_text = AsyncMock()
    message.answer = AsyncMock()
    rendered: list[str] = []

    async def capture(call, text, kb=None, **kwargs):  # noqa: ARG001
        rendered.append(text)

    monkeypatch.setattr(customer_mod, "edit_text", capture)
    call = _Call("product:view:2", message=message)
    await customer_mod.product_view(call, seeded, _fsm())
    assert rendered
    assert call.alerts
