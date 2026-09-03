"""Focused Recovery Increment 4B-1 cart stock regressions."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from app import texts
from app.db.models import CartItem, Product
from app.handlers import customer as customer_mod
from app.services import cart, checkout


class _CallStub:
    def __init__(self, data: str, user_id: int = 1) -> None:
        self.data = data
        self.from_user = SimpleNamespace(id=user_id)
        self.answers: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    async def answer(self, *args: Any, **kwargs: Any) -> None:
        self.answers.append((args, kwargs))


@pytest.mark.asyncio
async def test_add_rejects_over_limit_before_creating_cart_item(seeded) -> None:
    async with seeded.session() as session:
        product = await session.scalar(select(Product).where(Product.name == "Espresso"))
        assert product is not None
        product.stock_grams = 1_000
        product.admin_held_grams = 0
        product.sold_grams = 0
        product.order_reserved_grams = 0
        await session.commit()

        with pytest.raises(checkout.InsufficientStockError, match="stock"):
            await cart.add_or_bump(
                session, user_id=1, product_id=product.id, weight="500", qty=3
            )

        assert await session.scalar(select(CartItem).where(CartItem.user_id == 1)) is None


@pytest.mark.asyncio
async def test_increment_rejects_third_package_without_changing_quantity(seeded) -> None:
    async with seeded.session() as session:
        product = await session.scalar(select(Product).where(Product.name == "Espresso"))
        assert product is not None
        product.stock_grams = 1_000
        product.admin_held_grams = 0
        product.sold_grams = 0
        product.order_reserved_grams = 0
        await session.commit()

        item = await cart.add_or_bump(
            session, user_id=1, product_id=product.id, weight="500", qty=2
        )
        item_id = item.id
        with pytest.raises(checkout.InsufficientStockError, match="stock"):
            await cart.inc(session, item_id, 1)

        session.expire_all()
        stored = await session.get(CartItem, item_id)
        assert stored is not None and stored.qty == 2


@pytest.mark.asyncio
async def test_cart_add_shows_stock_alert_without_creating_cart_item(seeded) -> None:
    async with seeded.session() as session:
        product = await session.scalar(select(Product).where(Product.name == "Espresso"))
        assert product is not None
        product.stock_grams = 1_000
        product.admin_held_grams = 0
        product.sold_grams = 0
        product.order_reserved_grams = 0
        await session.commit()

    call = _CallStub("cart:add:1:500:3")
    await customer_mod.cart_add(call, seeded, state=None)  # type: ignore[arg-type]

    assert call.answers == [
        ((texts.TOAST_STOCK_UNAVAILABLE,), {"show_alert": True}),
    ]
    async with seeded.session() as session:
        assert await session.scalar(select(CartItem).where(CartItem.user_id == 1)) is None


@pytest.mark.asyncio
async def test_cart_inc_shows_available_package_max_without_changing_quantity(seeded) -> None:
    async with seeded.session() as session:
        product = await session.scalar(select(Product).where(Product.name == "Espresso"))
        assert product is not None
        product.stock_grams = 1_000
        product.admin_held_grams = 0
        product.sold_grams = 0
        product.order_reserved_grams = 0
        item = await cart.add_or_bump(
            session, user_id=1, product_id=product.id, weight="500", qty=2
        )
        item_id = item.id

    call = _CallStub(f"cart:inc:{item_id}")
    await customer_mod.cart_inc(call, seeded)

    assert call.answers == [
        ((texts.TOAST_STOCK_SHORTAGE.format(maximum=2),), {"show_alert": True}),
    ]
    async with seeded.session() as session:
        stored = await session.get(CartItem, item_id)
        assert stored is not None and stored.qty == 2
        assert await session.scalar(select(CartItem).where(CartItem.user_id == 1)) is not None
