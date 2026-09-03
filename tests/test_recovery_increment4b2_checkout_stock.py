"""Focused Recovery Increment 4B-2 checkout stock regressions."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy import func, select

from app import texts
from app.db.models import CartItem, Order, OrderEvent, OrderItem, Product
from app.handlers import customer
from app.services import accounts, cart, checkout


@dataclass
class _Call:
    user_id: int
    data: str = "checkout:confirm"
    answers: list[tuple[tuple, dict]] = field(default_factory=list)
    message: object = field(default_factory=SimpleNamespace)

    def __post_init__(self) -> None:
        self.from_user = SimpleNamespace(id=self.user_id)
        self.bot = None

    async def answer(self, *args: object, **kwargs: object) -> None:
        self.answers.append((args, kwargs))


def _ctx(user_id: int) -> FSMContext:
    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    return FSMContext(storage=storage, key=key)


async def _checkout_data(state: FSMContext) -> None:
    await state.set_data(
        {
            "first_name": "علی",
            "last_name": "محمدی",
            "phone": "09123456789",
            "postal_code": "1234567890",
            "address": "خیابان آزادی، پلاک ۵",
        }
    )


async def _product(seeded) -> Product:
    async with seeded.session() as session:
        product = await session.scalar(select(Product).where(Product.name == "Espresso"))
        assert product is not None
        return product


async def _add_cart(
    seeded, user_id: int, product_id: int, *, weight: str = "500", qty: int = 1
) -> None:
    async with seeded.session() as session:
        await accounts.upsert_user(
            session, tg_id=user_id, username=f"u{user_id}", display_name="Test"
        )
        await cart.add_or_bump(
            session, user_id=user_id, product_id=product_id, weight=weight, qty=qty
        )


async def test_checkout_shortage_is_visible_and_preserves_cart_after_stock_change(seeded) -> None:
    product = await _product(seeded)
    await _add_cart(seeded, 301, product.id)
    async with seeded.session() as session:
        stored = await session.get(Product, product.id)
        assert stored is not None
        stored.stock_grams = 250
        await session.commit()

    state = _ctx(301)
    await _checkout_data(state)
    call = _Call(301)
    await customer.checkout_confirm(call, state, seeded)

    assert any(texts.TOAST_STOCK_UNAVAILABLE in args[0] for args, _ in call.answers if args)
    async with seeded.session() as session:
        assert await session.scalar(select(func.count(Order.id))) == 0
        assert await session.scalar(select(func.count(OrderItem.id))) == 0
        assert await session.scalar(select(func.count(OrderEvent.id))) == 0
        assert (
            await session.scalar(select(func.count(CartItem.id)).where(CartItem.user_id == 301))
            == 1
        )



@pytest.mark.asyncio
async def test_checkout_uses_held_and_active_reservation_in_effective_availability(seeded) -> None:
    product = await _product(seeded)
    async with seeded.session() as session:
        stored = await session.get(Product, product.id)
        assert stored is not None
        stored.stock_grams = 2_000
        stored.admin_held_grams = 500
        stored.order_reserved_grams = 500
        stored.sold_grams = 250
        await accounts.upsert_user(session, tg_id=302, username="u302", display_name="Test")
        session.add(
            CartItem(
                user_id=302,
                product_id=product.id,
                weight="500",
                weight_grams=500,
                qty=2,
            )
        )
        await session.commit()
        with pytest.raises(checkout.InsufficientStockError):
            await checkout.commit_order(
                session,
                user_id=302,
                first_name="علی",
                last_name="محمدی",
                phone="09123456789",
                postal_code="1234567890",
                address="آدرس",
            )
        session.expire_all()
        stored = await session.get(Product, product.id)
        assert stored is not None
        assert stored.available_grams == 750
        assert stored.order_reserved_grams == 500


@pytest.mark.asyncio
async def test_checkout_rejects_stale_package_without_writing(seeded) -> None:
    product = await _product(seeded)
    await _add_cart(seeded, 303, product.id)
    async with seeded.session() as session:
        stored = await session.get(Product, product.id)
        assert stored is not None
        stored.weight_variants = [250]
        await session.commit()
        with pytest.raises(checkout.ProductUnavailableError):
            await checkout.commit_order(
                session,
                user_id=303,
                first_name="علی",
                last_name="محمدی",
                phone="09123456789",
                postal_code="1234567890",
                address="آدرس",
            )
        assert await session.scalar(select(func.count(Order.id))) == 0
        assert (
            await session.scalar(select(func.count(CartItem.id)).where(CartItem.user_id == 303))
            == 1
        )


@pytest.mark.asyncio
async def test_checkout_retry_is_idempotent_after_shortage_then_recovery(seeded) -> None:
    product = await _product(seeded)
    await _add_cart(seeded, 304, product.id, weight="250")
    async with seeded.session() as session:
        stored = await session.get(Product, product.id)
        assert stored is not None
        stored.stock_grams = 0
        await session.commit()
        with pytest.raises(checkout.InsufficientStockError):
            await checkout.commit_order(
                session,
                user_id=304,
                first_name="علی",
                last_name="محمدی",
                phone="09123456789",
                postal_code="1234567890",
                address="آدرس",
            )
        stored.stock_grams = 250
        await session.commit()
        order = await checkout.commit_order(
            session,
            user_id=304,
            first_name="علی",
            last_name="محمدی",
            phone="09123456789",
            postal_code="1234567890",
            address="آدرس",
        )
        assert order.id is not None
        with pytest.raises(checkout.CartEmptyError):
            await checkout.commit_order(
                session,
                user_id=304,
                first_name="علی",
                last_name="محمدی",
                phone="09123456789",
                postal_code="1234567890",
                address="آدرس",
            )
        assert await session.scalar(select(func.count(Order.id))) == 1
        assert await session.scalar(select(func.count(OrderItem.id))) == 1
        assert await session.scalar(select(func.count(OrderEvent.id))) == 1


@pytest.mark.asyncio
async def test_customer_checkout_race_final_package_has_one_winner_and_visible_loser(
    seeded,
) -> None:
    product = await _product(seeded)
    async with seeded.session() as session:
        stored = await session.get(Product, product.id)
        assert stored is not None
        stored.stock_grams = 500
        stored.admin_held_grams = stored.sold_grams = stored.order_reserved_grams = 0
        await session.commit()
    await _add_cart(seeded, 305, product.id)
    await _add_cart(seeded, 306, product.id)

    async def attempt(user_id: int) -> _Call:
        state = _ctx(user_id)
        await _checkout_data(state)
        call = _Call(user_id)
        await customer.checkout_confirm(call, state, seeded)
        return call

    calls = await asyncio.gather(attempt(305), attempt(306))
    async with seeded.session() as session:
        orders = (await session.scalars(select(Order).order_by(Order.id))).all()
        stored = await session.get(Product, product.id)
        assert stored is not None
        assert len(orders) == 1
        assert stored.order_reserved_grams == 500
        assert stored.available_grams == 0
        assert (
            stored.stock_grams
            >= stored.admin_held_grams + stored.sold_grams + stored.order_reserved_grams
            >= 0
        )
        winner = orders[0].user_id
        loser = 306 if winner == 305 else 305
        assert (
            await session.scalar(
                select(func.count(CartItem.id)).where(CartItem.user_id == winner)
            )
            == 0
        )
        assert (
            await session.scalar(
                select(func.count(CartItem.id)).where(CartItem.user_id == loser)
            )
            == 1
        )
    loser_call = next(call for call in calls if call.user_id == loser)
    assert any(texts.TOAST_STOCK_UNAVAILABLE in args[0] for args, _ in loser_call.answers if args)
