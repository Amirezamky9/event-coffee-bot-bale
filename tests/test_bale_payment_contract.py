"""Focused contract tests for the native Bale payment service."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from sqlalchemy import select

from app.db.models import BalePaymentTransaction, Order, OrderEvent, Product
from app.services import accounts, cart, checkout
from app.services.bale_payment import (
    BaleInquiry,
    BaleInvoiceRequest,
    BalePaymentRejected,
    BalePreCheckout,
    SandboxBalePaymentGateway,
    build_invoice_payload,
    build_invoice_request,
    parse_invoice_payload,
    settle_payment,
    validate_pre_checkout,
)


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


async def _prepared(seeded, user_id: int = 42) -> tuple[int, str, int]:
    order = await _order(seeded, user_id)
    async with seeded.session() as session:
        request = build_invoice_request(
            order,
            chat_id=user_id,
            user_id=user_id,
            nonce="fixednonce",
            sandbox=True,
        )
        stored = await session.get(Order, order.id)
        assert stored is not None
        stored.bale_invoice_payload = request.payload
        stored.payment_method = "bale_pay"
        await session.commit()
    return order.id, request.payload, order.total


def test_invoice_payload_is_bounded_deterministic_and_parseable() -> None:
    payload = build_invoice_payload(17, 42, "fixednonce")
    assert payload == "ord:17:42:fixednonce"
    assert len(payload.encode("ascii")) <= 128
    assert parse_invoice_payload(payload) == (17, 42, "fixednonce")
    with pytest.raises(ValueError):
        build_invoice_payload(17, 42, "bad:nonce")


def test_invoice_request_has_native_contract_fields() -> None:
    # The DTO is intentionally pure: creating it cannot call a provider.
    request = BaleInvoiceRequest(
        chat_id=123,
        user_id=123,
        title="Order #1",
        description="Coffee",
        payload="ord:1:123:nonce",
        amount=100,
        sandbox=True,
    )
    assert request.amount == 100
    assert request.currency == "IRR"
    assert request.sandbox is True


@pytest.mark.asyncio
async def test_precheckout_accepts_exact_order_and_rejects_tampering(seeded) -> None:
    order_id, payload, total = await _prepared(seeded)
    async with seeded.session() as session:
        accepted = await validate_pre_checkout(
            session,
            BalePreCheckout(
                user_id=42, currency="IRR", total_amount=total, invoice_payload=payload
            ),
        )
        assert accepted.id == order_id
        for query in (
            replace(BalePreCheckout(42, "IRR", total, payload), total_amount=total + 1),
            replace(BalePreCheckout(42, "IRR", total, payload), user_id=99),
            replace(BalePreCheckout(42, "IRR", total, payload), currency="USD"),
            replace(BalePreCheckout(42, "IRR", total, payload), invoice_payload=payload + "x"),
        ):
            with pytest.raises(BalePaymentRejected):
                await validate_pre_checkout(session, query)
        unchanged = await session.get(Order, order_id)
        assert unchanged is not None and unchanged.status == "new"


@pytest.mark.asyncio
async def test_settlement_inquires_and_is_idempotent(seeded) -> None:
    order_id, payload, total = await _prepared(seeded)
    gateway = SandboxBalePaymentGateway(
        {
            "tx-1": BaleInquiry(
                transaction_id="tx-1",
                status="paid",
                user_id=42,
                amount=total,
                currency="IRR",
                order_id=order_id,
            )
        }
    )
    async with seeded.session() as session:
        first = await settle_payment(
            session, invoice_payload=payload, transaction_id="tx-1", gateway=gateway
        )
        assert first.status == "paid"
    async with seeded.session() as session:
        second = await settle_payment(
            session, invoice_payload=payload, transaction_id="tx-1", gateway=gateway
        )
        assert second.status == "paid"
        assert (
            len(
                (
                    await session.scalars(
                        select(BalePaymentTransaction).where(
                            BalePaymentTransaction.order_id == order_id
                        )
                    )
                ).all()
            )
            == 1
        )
        assert (await session.get(Order, order_id)).bale_transaction_id == "tx-1"


@pytest.mark.asyncio
async def test_settlement_rejects_unpaid_or_mismatched_inquiry_without_mutation(seeded) -> None:
    order_id, payload, total = await _prepared(seeded)
    for status, amount in (("pending", total), ("paid", total + 1)):
        gateway = SandboxBalePaymentGateway(
            {
                "tx-bad": BaleInquiry(
                    transaction_id="tx-bad",
                    status=status,
                    user_id=42,
                    amount=amount,
                    currency="IRR",
                    order_id=order_id,
                )
            }
        )
        async with seeded.session() as session:
            with pytest.raises(BalePaymentRejected):
                await settle_payment(
                    session, invoice_payload=payload, transaction_id="tx-bad", gateway=gateway
                )
            current = await session.get(Order, order_id)
            assert current is not None and current.status == "new"
            assert not (await session.scalars(select(BalePaymentTransaction))).all()


@pytest.mark.asyncio
async def test_settlement_rejects_unknown_transaction_without_mutation(seeded) -> None:
    order_id, payload, _ = await _prepared(seeded)
    gateway = SandboxBalePaymentGateway({})
    async with seeded.session() as session:
        with pytest.raises(BalePaymentRejected, match="unknown transaction"):
            await settle_payment(
                session, invoice_payload=payload, transaction_id="tx-unknown", gateway=gateway
            )
        current = await session.get(Order, order_id)
        assert current is not None and current.status == "new"
        assert not (await session.scalars(select(BalePaymentTransaction))).all()


@pytest.mark.asyncio
async def test_conflicting_replay_fails_but_exact_paid_binding_is_idempotent(seeded) -> None:
    order_id, payload, total = await _prepared(seeded)
    gateway = SandboxBalePaymentGateway(
        {
            "tx-replay": BaleInquiry(
                transaction_id="tx-replay",
                status="paid",
                user_id=42,
                amount=total,
                currency="IRR",
                order_id=order_id,
            )
        }
    )
    async with seeded.session() as session:
        await settle_payment(
            session, invoice_payload=payload, transaction_id="tx-replay", gateway=gateway
        )
    other_id, other_payload, _ = await _prepared(seeded, user_id=43)
    async with seeded.session() as session:
        with pytest.raises(BalePaymentRejected, match="replay or conflict"):
            await settle_payment(
                session,
                invoice_payload=other_payload,
                transaction_id="tx-replay",
                gateway=gateway,
            )
    assert other_id != order_id
    assert gateway.calls == ["tx-replay"]


@pytest.mark.asyncio
async def test_concurrent_settlement_converts_stock_and_emits_one_paid_event(seeded) -> None:
    order_id, payload, total = await _prepared(seeded)
    gateway = SandboxBalePaymentGateway(
        {
            "tx-a": BaleInquiry("tx-a", "paid", 42, total, "IRR", order_id),
            "tx-b": BaleInquiry("tx-b", "paid", 42, total, "IRR", order_id),
        }
    )

    async def settle(transaction_id: str) -> str:
        async with seeded.session() as session:
            order = await settle_payment(
                session,
                invoice_payload=payload,
                transaction_id=transaction_id,
                gateway=gateway,
            )
            return order.status

    assert await asyncio.gather(settle("tx-a"), settle("tx-b")) == ["paid", "paid"]
    async with seeded.session() as session:
        assert len((await session.scalars(select(BalePaymentTransaction))).all()) == 2
        events = await session.scalars(
            select(OrderEvent).where(OrderEvent.order_id == order_id, OrderEvent.event == "paid")
        )
        assert len(events.all()) == 1
        current = await session.get(Order, order_id)
        assert current is not None and current.status == "paid"
        assert current.allocated_grams == 250


@pytest.mark.asyncio
async def test_settlement_rejects_transaction_bound_to_wrong_order(seeded) -> None:
    order_id, payload, total = await _prepared(seeded)
    gateway = SandboxBalePaymentGateway(
        {
            "tx-wrong-order": BaleInquiry(
                "tx-wrong-order", "paid", 42, total, "IRR", order_id + 1
            )
        }
    )
    async with seeded.session() as session:
        with pytest.raises(BalePaymentRejected):
            await settle_payment(
                session,
                invoice_payload=payload,
                transaction_id="tx-wrong-order",
                gateway=gateway,
            )
        current = await session.get(Order, order_id)
        assert current is not None and current.status == "new"


@pytest.mark.asyncio
async def test_payload_parser_rejects_unbounded_numeric_fields() -> None:
    with pytest.raises(ValueError):
        parse_invoice_payload("ord:" + "9" * 100 + ":42:fixednonce")
    with pytest.raises(ValueError):
        parse_invoice_payload("ord:1:42:fixednonce:extra")


def test_invoice_request_rejects_non_positive_total() -> None:
    order = Order(id=1, user_id=42, status="new", total=0, allocated_grams=0, shipping={})
    with pytest.raises(ValueError, match="positive integer"):
        build_invoice_request(
            order, chat_id=42, user_id=42, nonce="fixednonce", sandbox=True
        )


@pytest.mark.asyncio
async def test_unknown_replayed_transaction_does_not_call_gateway_after_paid(seeded) -> None:
    order_id, payload, total = await _prepared(seeded)
    gateway = SandboxBalePaymentGateway(
        {
            "tx-paid": BaleInquiry("tx-paid", "paid", 42, total, "IRR", order_id)
        }
    )
    async with seeded.session() as session:
        await settle_payment(
            session, invoice_payload=payload, transaction_id="tx-paid", gateway=gateway
        )
    async with seeded.session() as session:
        await settle_payment(
            session, invoice_payload=payload, transaction_id="tx-paid", gateway=gateway
        )
    assert gateway.calls == ["tx-paid"]
