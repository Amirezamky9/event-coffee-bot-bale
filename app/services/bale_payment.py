"""Native Bale payment contract without a live provider client."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import BalePaymentTransaction, Order, OrderItem, Product
from app.services import purchase

# Native payment state is recorded only after inquiry verification.

CURRENCY_IRR = "IRR"
_MAX_PAYLOAD_BYTES = 128
_NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_MAX_ID_DIGITS = 18
_SETTLEMENT_LOCKS: dict[tuple[asyncio.AbstractEventLoop, int], asyncio.Lock] = {}


def _settlement_lock(order_id: int) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    key = (loop, order_id)
    if key not in _SETTLEMENT_LOCKS:
        _SETTLEMENT_LOCKS[key] = asyncio.Lock()
    return _SETTLEMENT_LOCKS[key]


def _bounded_id(value: str) -> int:
    if not value.isascii() or len(value) > _MAX_ID_DIGITS:
        raise ValueError("malformed invoice payload")
    result = int(value)
    if result <= 0:
        raise ValueError("malformed invoice payload")
    return result




class BalePaymentRejected(ValueError):
    """Raised when Bale data cannot be safely bound to an order."""


@dataclass(frozen=True, slots=True)
class BaleInvoiceRequest:
    chat_id: int
    user_id: int
    title: str
    description: str
    payload: str
    amount: int
    currency: str = CURRENCY_IRR
    sandbox: bool = True


@dataclass(frozen=True, slots=True)
class BalePreCheckout:
    user_id: int
    currency: str
    total_amount: int
    invoice_payload: str


@dataclass(frozen=True, slots=True)
class BaleInquiry:
    transaction_id: str
    status: str
    user_id: int
    amount: int
    currency: str
    order_id: int


class BalePaymentGateway(Protocol):
    async def inquire(self, transaction_id: str) -> BaleInquiry:
        """Return a provider inquiry result for a transaction."""


class BaleClientGateway:
    """Production gateway using the direct Bale API client."""

    async def inquire(self, transaction_id: str) -> BaleInquiry:
        from app.services.bale_client import get_client

        client = get_client()
        tx = await client.inquire_transaction(transaction_id)
        return BaleInquiry(
            transaction_id=tx.get("id", transaction_id),
            status=tx.get("status", "unknown"),
            user_id=int(tx.get("userID", 0)),
            amount=int(tx.get("amount", 0)),
            currency=tx.get("currency", CURRENCY_IRR),
            order_id=0,  # caller must match against order
        )


class SandboxBalePaymentGateway:
    """Deterministic in-memory gateway for tests and sandbox wiring only."""

    def __init__(self, inquiries: dict[str, BaleInquiry]) -> None:
        self._inquiries = inquiries
        self.calls: list[str] = []

    async def inquire(self, transaction_id: str) -> BaleInquiry:
        self.calls.append(transaction_id)
        try:
            return self._inquiries[transaction_id]
        except KeyError as exc:
            raise BalePaymentRejected("unknown transaction") from exc


def build_invoice_payload(order_id: int, user_id: int, nonce: str) -> str:
    if order_id <= 0 or user_id <= 0 or not _NONCE_RE.fullmatch(nonce):
        raise ValueError("invalid invoice binding")
    payload = f"ord:{order_id}:{user_id}:{nonce}"
    if len(payload.encode("utf-8")) > _MAX_PAYLOAD_BYTES:
        raise ValueError("invoice payload is too long")
    return payload


def parse_invoice_payload(payload: str) -> tuple[int, int, str]:
    if not isinstance(payload, str) or len(payload.encode("utf-8")) > _MAX_PAYLOAD_BYTES:
        raise ValueError("malformed invoice payload")
    parts = payload.split(":")
    if len(parts) != 4 or parts[0] != "ord":
        raise ValueError("malformed invoice payload")
    try:
        order_id, user_id = _bounded_id(parts[1]), _bounded_id(parts[2])
    except (TypeError, ValueError) as exc:
        raise ValueError("malformed invoice payload") from exc
    return order_id, user_id, _valid_nonce(parts[3])


def _valid_nonce(nonce: str) -> str:
    if not _NONCE_RE.fullmatch(nonce):
        raise ValueError("malformed invoice payload")
    return nonce


def build_invoice_request(
    order: Order,
    *,
    chat_id: int,
    user_id: int,
    nonce: str,
    sandbox: bool = True,
) -> BaleInvoiceRequest:
    if order.id is None or order.user_id != user_id or chat_id <= 0:
        raise ValueError("invoice identity does not match order")
    payload = build_invoice_payload(order.id, user_id, nonce)
    return BaleInvoiceRequest(
        chat_id=chat_id,
        user_id=user_id,
        title=f"Order #{order.id}"[:32],
        description=f"Coffee order #{order.id}"[:255],
        payload=payload,
        amount=_integer_amount(order.total),
        sandbox=sandbox,
    )


def _integer_amount(amount: int) -> int:
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise ValueError("amount must be a positive integer Rial value")
    return amount


async def validate_pre_checkout(session: AsyncSession, query: BalePreCheckout) -> Order:
    try:
        order_id, payload_user_id, _ = parse_invoice_payload(query.invoice_payload)
    except ValueError as exc:
        raise BalePaymentRejected(str(exc)) from exc
    if query.currency != CURRENCY_IRR or query.user_id != payload_user_id:
        raise BalePaymentRejected("invoice identity or currency mismatch")
    order = await session.get(Order, order_id)
    if order is None or order.status != "new":
        raise BalePaymentRejected("order is not awaiting payment")
    if order.payment_method != "bale_pay":
        raise BalePaymentRejected("order is not using native payment")
    if order.user_id != query.user_id or order.total != query.total_amount:
        raise BalePaymentRejected("invoice amount or user mismatch")
    if order.bale_invoice_payload != query.invoice_payload:
        raise BalePaymentRejected("unknown invoice payload")
    if not await _reservation_is_valid(session, order):
        raise BalePaymentRejected("order reservation is no longer valid")
    return order


async def _reservation_is_valid(session: AsyncSession, order: Order) -> bool:
    if order.allocated_grams <= 0:
        return False
    rows = await session.execute(
        select(Product, OrderItem)
        .join(OrderItem, OrderItem.product_id == Product.id)
        .where(OrderItem.order_id == order.id)
    )
    total = 0
    for product, item in rows:
        grams = item.allocated_grams or item.qty * (item.weight_grams or 250)
        if grams <= 0 or not product.active or product.order_reserved_grams < grams:
            return False
        total += grams
    return total == order.allocated_grams


async def settle_payment(
    session: AsyncSession,
    *,
    invoice_payload: str,
    transaction_id: str,
    gateway: BalePaymentGateway | None = None,
) -> Order:
    if gateway is None:
        gateway = BaleClientGateway()
    try:
        order_id, payload_user_id, _ = parse_invoice_payload(invoice_payload)
    except ValueError as exc:
        raise BalePaymentRejected(str(exc)) from exc
    if not transaction_id or len(transaction_id) > 128:
        raise BalePaymentRejected("invalid transaction")

    async with _settlement_lock(order_id):
        existing = await session.scalar(
            select(BalePaymentTransaction).where(
                BalePaymentTransaction.transaction_id == transaction_id
            )
        )
        if existing is not None:
            if existing.order_id != order_id or existing.status != "paid":
                raise BalePaymentRejected("transaction replay or conflict")
            order = await session.get(Order, order_id)
            if order is None or order.status != purchase.STATUS_PAID:
                raise BalePaymentRejected("transaction state mismatch")
            return order

        order = await session.get(Order, order_id)
        if order is None or order.user_id != payload_user_id:
            raise BalePaymentRejected("unknown invoice payload")
        if order.bale_invoice_payload != invoice_payload:
            raise BalePaymentRejected("unknown invoice payload")
        if order.payment_method != "bale_pay":
            raise BalePaymentRejected("order is not using native payment")
        if order.status not in ("new", purchase.STATUS_PAID):
            raise BalePaymentRejected("order already settled or unavailable")
        inquiry = await gateway.inquire(transaction_id)
        if (
            inquiry.transaction_id != transaction_id
            or inquiry.user_id != order.user_id
            or inquiry.status.lower() != "paid"
            or inquiry.amount != order.total
            or inquiry.currency != CURRENCY_IRR
        ):
            raise BalePaymentRejected("inquiry does not match order")

        transaction = BalePaymentTransaction(
            order_id=order.id,
            transaction_id=transaction_id,
            status="paid",
            amount=inquiry.amount,
            currency=inquiry.currency,
            inquiry_status=inquiry.status,
        )
        if order.status == purchase.STATUS_PAID:
            session.add(transaction)
            await session.commit()
            return order
        return await purchase.mark_paid(
            session,
            order.id,
            admin_id=order.user_id,
            actor_type="bale_native",
            event_note="Bale Native Payment Confirmed",
            payment_transaction=transaction,
        )
