"""Catalog repository: active products, paging, detail."""

from __future__ import annotations

import math

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Product
from app.keyboards import PAGE_SIZE


async def public_page(session: AsyncSession, page: int) -> tuple[list[Product], int, int]:
    """Return (products, page, total_pages) for the active catalog."""
    total = await session.scalar(select(func.count(Product.id)).where(Product.active.is_(True)))
    total = int(total or 0)
    total_pages = max(1, math.ceil(total / PAGE_SIZE)) if total else 1
    page = max(1, min(page, total_pages))
    objs = (
        (
            await session.execute(
                select(Product)
                .where(Product.active.is_(True))
                .order_by(Product.sort_order, Product.id)
                .offset((page - 1) * PAGE_SIZE)
                .limit(PAGE_SIZE)
            )
        )
        .scalars()
        .all()
    )
    return list(objs), page, total_pages


async def public_product(session: AsyncSession, product_id: int) -> Product | None:
    obj = await session.get(Product, product_id)
    if obj is None or not obj.active:
        return None
    return obj
