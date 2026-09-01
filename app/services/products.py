"""Product admin CRUD repository."""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Product

ADMIN_PAGE_SIZE = 8  # keep within Telegram's 8-row inline-keyboard budget


async def list_all(session: AsyncSession) -> list[Product]:
    rows = (
        await session.execute(select(Product).order_by(Product.sort_order, Product.id))
    ).scalars()
    return list(rows)


async def list_paged(
    session: AsyncSession, page: int, page_size: int = ADMIN_PAGE_SIZE
) -> tuple[list[Product], int, int]:
    """Admin product list with paging — returns (products, page, total_pages)."""
    total = await session.scalar(select(func.count(Product.id)))
    total = int(total or 0)
    total_pages = max(1, math.ceil(total / page_size)) if total else 1
    page = max(1, min(page, total_pages))
    objs = (
        (
            await session.execute(
                select(Product)
                .order_by(Product.sort_order, Product.id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        .scalars()
        .all()
    )
    return list(objs), page, total_pages


async def get(session: AsyncSession, product_id: int) -> Product | None:
    return await session.get(Product, product_id)


async def create(
    session: AsyncSession,
    *,
    name: str,
    description: str | None = None,
    base_price_per_kg: int = 1_000_000,
    price: int = 0,
    stock_grams: int = 0,
    admin_held_grams: int = 0,
    weights: list[int] | None = None,
    package_markups: dict[Any, Any] | None = None,
    grind: bool = False,
    image_url: str | None = None,
) -> Product:
    markups_dict = {str(k): int(v) for k, v in (package_markups or {}).items()}
    product = Product(
        name=name,
        description=description,
        base_price_per_kg=base_price_per_kg,
        price=price,
        stock_grams=stock_grams,
        admin_held_grams=admin_held_grams,
        order_reserved_grams=0,
        sold_grams=0,
        weight_variants=weights or [],
        package_markups=markups_dict,
        grind_option=grind,
        image_url=image_url,
        is_canonical=True,
        active=True,
        sort_order=0,
    )
    session.add(product)
    await session.commit()
    return product


async def set_active(session: AsyncSession, product_id: int, active: bool) -> Product | None:
    obj = await session.get(Product, product_id)
    if obj is None:
        return None
    obj.active = active
    await session.commit()
    return obj


async def delete(session: AsyncSession, product_id: int) -> bool:
    """Soft-delete: hide from the public catalog but keep the row so order-item
    snapshots and admin history survive."""
    obj = await session.get(Product, product_id)
    if obj is None:
        return False
    obj.active = False
    await session.commit()
    return True
