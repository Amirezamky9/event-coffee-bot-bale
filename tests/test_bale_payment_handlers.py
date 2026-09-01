"""Offline tests for native Bale payment handler boundaries."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.types import Chat, Message, PreCheckoutQuery, SuccessfulPayment, User
from sqlalchemy import select

from app.db.models import BalePaymentTransaction, Order, Product
from app.handlers import customer
from app.services import accounts, bale_payment, cart, checkout


class _Bot:
    def __init__(self) -> None:
        self.invoices: list[dict[str, object]] = []

    async def send_invoice(self, **kwargs: object) -> None:
        self.invoices.append(kwargs)


class _Call:
    def __init__(self, user_id: int, bot: _Bot, data: str = "payment:native:1") -> None:
        self.from_user = SimpleNamespace(id=user_id)
        self.bot = bot
        self.data = data
        self.answers: list[tuple[tuple[object, ...], dict[str, object]]] = []

    async def answer(self, *args: object, **kwargs: object) -> None:
        self.answers.append((args, kwargs))


class _State:
    def __init__(self) -> None:
        self.data: dict[str, object] = {}
        self.state: str | None = None

    async def get_data(self) -> dict[str, object]:
        return dict(self.data)

    async def update_data(self, **kwargs: object) -> None:
        self.data.update(kwargs)

    async def set_state(self, state: object) -> None:
        self.state = str(state)


async def _order(seeded, user_id: int = 42) -> Order:
    async with seeded.session() as session:
        product = (await session.scalars(select(Product).where(Product.active.is_(True)))).first()
        assert product is not None
        await accounts.upsert_user(session, tg_id=user_id, username="buyer", display_name="Buyer")
        await cart.add_or_bump(
            session, user_id=user_id, product_id=product.id, weight="250", grind_key="w", qty=1
        )
        return await checkout.commit_order(
            session,
            user_id=user_id,
            first_name="علی",
            last_name="محمدی",
            phone="09123456789",
            postal_code="1234567890",
            address="آدرس تستی کامل",
        )


def _query(user_id: int, total: int, payload: str) -> PreCheckoutQuery:
    return PreCheckoutQuery(
        id="pc-1",
        from_user=User(id=user_id, is_bot=False, first_name="Buyer"),
        currency="IRR",
        total_amount=total,
        invoice_payload=payload,
    )


def _payment(user_id: int, total: int, payload: str, charge_id: str) -> Message:
    return Message(
        message_id=1,
        date=datetime.now(),
        chat=Chat(id=user_id, type="private"),
        from_user=User(id=user_id, is_bot=False, first_name="Buyer"),
        successful_payment=SuccessfulPayment(
            currency="IRR",
            total_amount=total,
            invoice_payload=payload,
            telegram_payment_charge_id=charge_id,
            provider_payment_charge_id="provider-trace",
        ),
    )


@pytest.mark.asyncio
async def test_native_choice_sends_invoice_and_stores_payload(seeded, monkeypatch) -> None:
    order = await _order(seeded)
    bot = _Bot()
    state = _State()
    monkeypatch.setattr(
        customer,
        "get_settings",
        lambda: SimpleNamespace(
            bale_provider_token="TEST:provider",
            bale_payment_sandbox=True,
            card_number="",
            card_holder="",
            admin_contact_label="",
        ),
    )
    gateway = bale_payment.SandboxBalePaymentGateway({})

    await customer.payment_native(_Call(order.user_id, bot), state, seeded, gateway=gateway)

    assert len(bot.invoices) == 1
    invoice = bot.invoices[0]
    assert invoice["currency"] == "IRR"
    assert invoice["provider_token"] == "TEST:provider"
    prices = invoice["prices"]
    assert len(prices) == 1
    assert prices[0].amount == order.total
    assert isinstance(invoice["payload"], str)
    assert invoice["payload"].startswith(f"ord:{order.id}:{order.user_id}:")
    async with seeded.session() as session:
        stored = await session.get(Order, order.id)
        assert stored is not None
        assert stored.payment_method == "bale_pay"
        assert stored.bale_invoice_payload == invoice["payload"]
        assert stored.status == "new"


@pytest.mark.asyncio
async def test_c2c_choice_resets_prior_native_binding(seeded, monkeypatch) -> None:
    order = await _order(seeded)
    bot = _Bot()
    state = _State()
    monkeypatch.setattr(
        customer,
        "get_settings",
        lambda: SimpleNamespace(
            bale_provider_token="TEST:provider",
            bale_payment_sandbox=True,
            card_number="",
            card_holder="",
            admin_contact_label="",
        ),
    )
    async with seeded.session() as session:
        current = await session.get(Order, order.id)
        assert current is not None
        current.payment_method = "bale_pay"
        current.bale_invoice_payload = "ord:1:42:fixednonce"
        await session.commit()
    rendered: list[tuple[str, object]] = []

    async def capture(call, text, markup=None, **kwargs):  # noqa: ARG001
        rendered.append((text, markup))

    monkeypatch.setattr(customer, "edit_text", capture)
    await customer.payment_c2c(_Call(order.user_id, bot, f"payment:c2c:{order.id}"), state, seeded)

    assert rendered
    assert (await state.get_data())["payment_method"] == "c2c"
    async with seeded.session() as session:
        stored = await session.get(Order, order.id)
        assert stored is not None
        assert stored.payment_method == "c2c"
        assert stored.bale_invoice_payload is None


@pytest.mark.asyncio
async def test_native_choice_fails_closed_when_sandbox_is_not_explicit(seeded, monkeypatch) -> None:
    order = await _order(seeded)
    bot = _Bot()
    state = _State()
    monkeypatch.setattr(
        customer,
        "get_settings",
        lambda: SimpleNamespace(
            bale_provider_token="TEST:provider",
            bale_payment_sandbox=False,
            card_number="",
            card_holder="",
            admin_contact_label="",
        ),
    )

    await customer.payment_native(
        _Call(order.user_id, bot),
        state,
        seeded,
        gateway=bale_payment.SandboxBalePaymentGateway({}),
    )

    assert bot.invoices == []


async def test_native_choice_fails_closed_without_provider_or_gateway(seeded, monkeypatch) -> None:
    order = await _order(seeded)
    bot = _Bot()
    state = _State()
    monkeypatch.setattr(
        customer,
        "get_settings",
        lambda: SimpleNamespace(
            bale_provider_token="",
            bale_payment_sandbox=False,
            card_number="",
            card_holder="",
            admin_contact_label="",
        ),
    )

    await customer.payment_native(_Call(order.user_id, bot), state, seeded, gateway=None)

    assert bot.invoices == []
    async with seeded.session() as session:
        stored = await session.get(Order, order.id)
        assert stored is not None and stored.payment_method == "c2c"


@pytest.mark.asyncio
async def test_pre_checkout_answers_once_and_does_not_mark_paid(seeded, monkeypatch) -> None:
    order = await _order(seeded)
    payload = bale_payment.build_invoice_payload(order.id, order.user_id, "fixednonce")
    async with seeded.session() as session:
        current = await session.get(Order, order.id)
        assert current is not None
        current.payment_method = "bale_pay"
        current.bale_invoice_payload = payload
        await session.commit()

    query = _query(order.user_id, order.total, payload)
    answer = AsyncMock()
    monkeypatch.setattr(PreCheckoutQuery, "answer", answer)
    await customer.pre_checkout(query, seeded)

    answer.assert_awaited_once_with(ok=True)
    async with seeded.session() as session:
        current = await session.get(Order, order.id)
        assert current is not None and current.status == "new"


@pytest.mark.asyncio
async def test_pre_checkout_rejects_tampering_and_non_native_order(seeded, monkeypatch) -> None:
    order = await _order(seeded)
    payload = bale_payment.build_invoice_payload(order.id, order.user_id, "fixednonce")
    async with seeded.session() as session:
        current = await session.get(Order, order.id)
        assert current is not None
        current.bale_invoice_payload = payload
        await session.commit()

    answer = AsyncMock()
    monkeypatch.setattr(PreCheckoutQuery, "answer", answer)
    query = _query(order.user_id, order.total + 1, payload)
    await customer.pre_checkout(query, seeded)
    answer.assert_awaited_once()
    assert answer.await_args.kwargs["ok"] is False

    answer.reset_mock()
    query = _query(order.user_id, order.total, payload)
    await customer.pre_checkout(query, seeded)
    assert answer.await_args.kwargs["ok"] is False


@pytest.mark.asyncio
async def test_successful_payment_inquires_settles_once(seeded, monkeypatch) -> None:
    monkeypatch.setattr(
        customer,
        "get_settings",
        lambda: SimpleNamespace(bale_payment_sandbox=True),
    )

    order = await _order(seeded)
    payload = bale_payment.build_invoice_payload(order.id, order.user_id, "fixednonce")
    async with seeded.session() as session:
        current = await session.get(Order, order.id)
        assert current is not None
        current.payment_method = "bale_pay"
        current.bale_invoice_payload = payload
        await session.commit()

    gateway = bale_payment.SandboxBalePaymentGateway(
        {
            "charge-1": bale_payment.BaleInquiry(
                transaction_id="charge-1",
                status="paid",
                user_id=order.user_id,
                amount=order.total,
                currency="IRR",
                order_id=order.id,
            )
        }
    )
    await customer.successful_payment(
        _payment(order.user_id, order.total, payload, "charge-1"), seeded, gateway=gateway
    )
    await customer.successful_payment(
        _payment(order.user_id, order.total, payload, "charge-1"), seeded, gateway=gateway
    )

    assert gateway.calls == ["charge-1"]
    async with seeded.session() as session:
        current = await session.get(Order, order.id)
        transactions = (await session.scalars(select(BalePaymentTransaction))).all()
        assert current is not None and current.status == "paid"
        assert len(transactions) == 1


@pytest.mark.asyncio
async def test_successful_payment_rejects_mismatch_without_mutation(seeded) -> None:
    order = await _order(seeded)
    payload = bale_payment.build_invoice_payload(order.id, order.user_id, "fixednonce")
    async with seeded.session() as session:
        current = await session.get(Order, order.id)
        assert current is not None
        current.payment_method = "bale_pay"
        current.bale_invoice_payload = payload
        await session.commit()

    gateway = bale_payment.SandboxBalePaymentGateway({})
    message = _payment(order.user_id, order.total + 1, payload, "charge-bad")
    await customer.successful_payment(message, seeded, gateway=gateway)

    assert gateway.calls == []
    async with seeded.session() as session:
        current = await session.get(Order, order.id)
        assert current is not None and current.status == "new"
