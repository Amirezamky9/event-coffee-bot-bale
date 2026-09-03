"""Checkout persistence — the ONLY place orders are written.

Guarantees:
- ``commit_order`` is called solely from the "confirm order" button handler.
  Field collection in the FSM never touches the DB.
- The order, its snapshot items, the initial audit event, and the customer's
  contact details commit in ONE transaction.
- Money is integer Rial; totals are derived from the live cart snapshot using
  deterministic integer half-up rounding on base_price_per_kg.
- Atomically reserves inventory (Product.order_reserved_grams) and snapshots
  allocated_grams on Order and OrderItem. If stock is insufficient or product
  is inactive/unconfigured, the cart is preserved and no order is written.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from contextlib import AsyncExitStack

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import CartItem, Order, OrderEvent, OrderItem, Product
from app.services.accounts import update_contact
from app.validation import calculate_package_price

_USER_CHECKOUT_LOCKS: dict[tuple[asyncio.AbstractEventLoop, int], asyncio.Lock] = {}
_PRODUCT_LOCKS: dict[tuple[asyncio.AbstractEventLoop, int], asyncio.Lock] = {}


def _get_product_lock(pid: int) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    key = (loop, pid)
    if key not in _PRODUCT_LOCKS:
        _PRODUCT_LOCKS[key] = asyncio.Lock()
    return _PRODUCT_LOCKS[key]


def _get_user_checkout_lock(uid: int) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    key = (loop, uid)
    if key not in _USER_CHECKOUT_LOCKS:
        _USER_CHECKOUT_LOCKS[key] = asyncio.Lock()
    return _USER_CHECKOUT_LOCKS[key]


class CartEmptyError(Exception):
    pass


class MissingCartError(Exception):
    pass


class ProductUnavailableError(Exception):
    """Raised when one or more products in the cart are inactive, missing, or unconfigured."""


class InsufficientStockError(Exception):
    """Raised when requested package quantity exceeds available stock."""


async def commit_order(
    session: AsyncSession,
    *,
    user_id: int,
    first_name: str,
    last_name: str,
    phone: str,
    postal_code: str,
    address: str,
) -> Order:
    """Create a paid-pending order from the user's current cart.

    Raises :class:`CartEmptyError` if the cart has no items or was already
    consumed by a concurrent checkout request.
    Raises :class:`ProductUnavailableError` if any item in the cart is
    inactive, missing, or unconfigured.
    Raises :class:`InsufficientStockError` if any product has insufficient
    available_grams for the checkout request.
    """
    async with _get_user_checkout_lock(user_id):
        try:
            cart_rows = (
                await session.scalars(
                    select(CartItem).where(CartItem.user_id == user_id).order_by(CartItem.id)
                )
            ).all()
            if not cart_rows:
                raise CartEmptyError("cart is empty")

            product_ids = sorted({it.product_id for it in cart_rows})

            # Acquire locks in sorted product order for deterministic concurrency across commit
            # ponytail: _PRODUCT_LOCKS serializes in-process SQLite tests; Postgres gets FOR UPDATE
            async with AsyncExitStack() as stack:
                for pid in product_ids:
                    await stack.enter_async_context(_get_product_lock(pid))

                # Load products with row-level locks if supported
                stmt = select(Product).where(Product.id.in_(product_ids)).order_by(Product.id)
                if session.bind and session.bind.dialect.name == "postgresql":
                    stmt = stmt.with_for_update()

                products = (await session.scalars(stmt)).all()
                product_map = {p.id: p for p in products}

                # Validate product existence, active status, and canonical configuration
                product_req_grams: dict[int, int] = defaultdict(int)

                for it in cart_rows:
                    product = product_map.get(it.product_id)
                    if product is None or not product.active:
                        raise ProductUnavailableError(
                            f"Product {it.product_id} is unavailable or inactive"
                        )
                    # Legacy unconfigured product (is_canonical=False with stock=0) fails closed
                    if not product.is_canonical and product.stock_grams <= 0:
                        raise ProductUnavailableError(
                            f"Product {it.product_id} is unconfigured legacy product"
                        )

                    # Determine item weight in grams
                    w_grams = it.weight_grams
                    if not w_grams or w_grams <= 0:
                        try:
                            w_grams = (
                                int(it.weight) if it.weight and it.weight.strip().isdigit() else 250
                            )
                        except Exception:
                            w_grams = 250
                    if it.qty <= 0:
                        raise ValueError("Item quantity must be positive")
                    if product.canonical_weights and w_grams not in product.canonical_weights:
                        raise ProductUnavailableError(
                            f"Package {w_grams}g is no longer available for product {product.id}"
                        )

                    product_req_grams[it.product_id] += it.qty * w_grams

                # Check stock availability for all products before mutating
                for pid, req_grams in product_req_grams.items():
                    product = product_map[pid]
                    if product.available_grams < req_grams:
                        error = InsufficientStockError(
                            f"Insufficient stock for product '{product.name}': "
                            f"required {req_grams}g, available {product.available_grams}g"
                        )
                        weights = [
                            it.weight_grams or 250
                            for it in cart_rows
                            if it.product_id == pid
                        ]
                        if len(set(weights)) == 1:
                            error.available_packages = product.available_grams // weights[0]
                        raise error

                # Drain cart atomically
                deleted_cart_rows = (
                    await session.scalars(
                        delete(CartItem).where(CartItem.user_id == user_id).returning(CartItem)
                    )
                ).all()
                if not deleted_cart_rows:
                    raise CartEmptyError("cart is empty")

                # Reserve inventory and build order items snapshot
                for pid, req_grams in product_req_grams.items():
                    product = product_map[pid]
                    product.order_reserved_grams += req_grams

                items = []
                total = 0
                total_allocated_grams = 0

                for it in deleted_cart_rows:
                    product = product_map[it.product_id]
                    w_grams = it.weight_grams
                    if not w_grams or w_grams <= 0:
                        try:
                            w_grams = (
                                int(it.weight) if it.weight and it.weight.strip().isdigit() else 250
                            )
                        except Exception:
                            w_grams = 250

                    item_allocated_grams = it.qty * w_grams
                    total_allocated_grams += item_allocated_grams

                    # Unit price calculation using base_price_per_kg and markup
                    markup = 0
                    if product.base_price_per_kg > 0:
                        markup = product.get_markup(w_grams)
                        unit_price = calculate_package_price(
                            product.base_price_per_kg, w_grams, markup_percent=markup
                        )
                    else:
                        unit_price = product.price

                    line_total = unit_price * it.qty
                    total += line_total

                    items.append(
                        {
                            "product_id": product.id,
                            "name": product.name,
                            "price": product.price,  # legacy snapshot
                            "unit_price": unit_price,
                            "markup_percent": markup,
                            "weight": it.weight,
                            "weight_grams": w_grams,
                            "allocated_grams": item_allocated_grams,
                            "grind": it.grind,
                            "qty": it.qty,
                            "line_total": line_total,
                        }
                    )

                order = Order(
                    user_id=user_id,
                    status="new",
                    total=total,
                    allocated_grams=total_allocated_grams,
                    shipping={
                        "first_name": first_name,
                        "last_name": last_name,
                        "phone": phone,
                        "postal_code": postal_code,
                        "address": address,
                    },
                )
                session.add(order)
                await session.flush()  # assigns order.id

                for it_dict in items:
                    session.add(
                        OrderItem(
                            order_id=order.id,
                            product_id=it_dict["product_id"],
                            name=it_dict["name"],
                            price=it_dict["price"],
                            unit_price=it_dict["unit_price"],
                            markup_percent=it_dict.get("markup_percent", 0),
                            weight=it_dict["weight"],
                            weight_grams=it_dict["weight_grams"],
                            allocated_grams=it_dict["allocated_grams"],
                            grind=it_dict["grind"],
                            qty=it_dict["qty"],
                        )
                    )

                session.add(
                    OrderEvent(
                        order_id=order.id,
                        event="created",
                        actor_type="customer",
                        actor_id=user_id,
                        delta_grams=total_allocated_grams,
                        note="order created",
                    )
                )
                await update_contact(
                    session,
                    user_id,
                    first_name=first_name,
                    last_name=last_name,
                    phone=phone,
                    postal_code=postal_code,
                    address=address,
                )
                await session.commit()
                return order
        except Exception:
            await session.rollback()
            raise
