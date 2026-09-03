"""Cart repository + selection state machine.

The detail screen holds its pending selection (weight, grind_key, qty) in
``callback_data``; this module only persists the cart line once the user taps
"add to cart".
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import CartItem, Product
from app.services import checkout
from app.validation import calculate_package_price

_DEFAULT_WEIGHT_GRAMS = 250


def _product_weight(product: Product, weight: str | None, stored: int | None = None) -> int:
    if (
        stored is not None
        and isinstance(stored, int)
        and not isinstance(stored, bool)
        and stored > 0
    ):
        return stored
    try:
        return int(weight) if weight and weight.strip().isdigit() else _DEFAULT_WEIGHT_GRAMS
    except Exception:
        return _DEFAULT_WEIGHT_GRAMS


def _validate_product(product: Product | None) -> Product:
    if product is None or not product.active:
        raise checkout.ProductUnavailableError("Product is unavailable or inactive")
    if not product.is_canonical and product.stock_grams <= 0:
        raise checkout.ProductUnavailableError("Product is an unconfigured legacy product")
    if not isinstance(product.available_grams, int) or product.available_grams < 0:
        raise checkout.ProductUnavailableError("Product stock is invalid")
    return product


def _validate_qty(qty: int) -> None:
    if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
        raise ValueError("Item quantity must be a positive integer")


def _check_stock(product: Product, weight_grams: int, quantity: int) -> None:
    _validate_qty(quantity)
    required = weight_grams * quantity
    if required > product.available_grams:
        error = checkout.InsufficientStockError(
            f"Insufficient stock for product '{product.name}': "
            f"required {required}g, available {product.available_grams}g"
        )
        error.available_packages = product.available_grams // weight_grams
        raise error


async def add_or_bump(
    session: AsyncSession,
    *,
    user_id: int,
    product_id: int,
    weight: str | None,
    qty: int,
    grind_key: str | None = None,  # Legacy parameter (ignored for new items)
) -> CartItem:
    _validate_qty(qty)
    product = _validate_product(await session.get(Product, product_id))
    existing = await session.scalar(
        select(CartItem).where(
            CartItem.user_id == user_id,
            CartItem.product_id == product_id,
            CartItem.weight == weight,
            CartItem.grind.is_(None),
        )
    )
    weight_grams = _product_weight(product, weight, existing.weight_grams if existing else None)
    resulting_qty = (existing.qty if existing is not None else 0) + qty
    _check_stock(product, weight_grams, resulting_qty)
    if existing is not None:
        existing.qty = resulting_qty
        existing.weight_grams = weight_grams
        await session.commit()
        return existing
    item = CartItem(
        user_id=user_id,
        product_id=product_id,
        weight=weight,
        weight_grams=weight_grams,
        grind=None,
        qty=qty,
    )
    session.add(item)
    await session.commit()
    return item


def _grind_label(gkey: str | None) -> str | None:
    if gkey == "g":
        return "ground"
    if gkey == "w":
        return "whole"
    return None


async def inc(session: AsyncSession, cart_item_id: int, user_id: int) -> None:
    item = await session.scalar(
        select(CartItem).where(CartItem.id == cart_item_id, CartItem.user_id == user_id)
    )
    if item is None:
        return
    product = _validate_product(await session.get(Product, item.product_id))
    weight_grams = _product_weight(product, item.weight, item.weight_grams)
    _check_stock(product, weight_grams, item.qty + 1)
    item.qty += 1
    item.weight_grams = weight_grams
    await session.commit()


async def dec(session: AsyncSession, cart_item_id: int, user_id: int) -> None:
    """Decrement; drop the line at qty <= 0."""
    item = await session.scalar(
        select(CartItem).where(CartItem.id == cart_item_id, CartItem.user_id == user_id)
    )
    if item is None:
        return
    if item.qty <= 1:
        await session.delete(item)
    else:
        item.qty -= 1
    await session.commit()


async def remove(session: AsyncSession, cart_item_id: int, user_id: int) -> None:
    await session.execute(
        delete(CartItem).where(CartItem.id == cart_item_id, CartItem.user_id == user_id)
    )
    await session.commit()


async def clear(session: AsyncSession, user_id: int) -> None:
    await session.execute(delete(CartItem).where(CartItem.user_id == user_id))
    await session.commit()


async def list_items(session: AsyncSession, user_id: int) -> tuple[list[dict[str, Any]], int]:
    """Return (vi, total_rial). Each item carries product name/price snapshot."""
    rows = await session.execute(
        select(CartItem, Product)
        .join(Product, Product.id == CartItem.product_id)
        .where(CartItem.user_id == user_id)
        .order_by(CartItem.id)
    )
    items = []
    total = 0
    for item, product in rows:
        w_grams = item.weight_grams
        if not w_grams or w_grams <= 0:
            try:
                w_grams = int(item.weight) if item.weight and item.weight.strip().isdigit() else 250
            except Exception:
                w_grams = 250
        if product.base_price_per_kg > 0:
            markup = product.get_markup(w_grams)
            unit_price = calculate_package_price(
                product.base_price_per_kg, w_grams, markup_percent=markup
            )
        else:
            unit_price = product.price

        line_total = unit_price * item.qty
        total += line_total
        items.append(
            {
                "id": item.id,
                "product_id": product.id,
                "name": product.name,
                "price": unit_price,
                "weight": item.weight,
                "weight_grams": w_grams,
                "grind": item.grind,
                "grind_key": _grind_key(item.grind),
                "qty": item.qty,
                "line_total": line_total,
            }
        )
    return items, total


def _grind_key(label: str | None) -> str | None:
    if label == "ground":
        return "g"
    if label == "whole":
        return "w"
    return None
