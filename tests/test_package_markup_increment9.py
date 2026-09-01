"""Tests for Increment 9: Package-Specific Retail Markup & Pricing Alignment.

Covers:
- Formula and integer half-up rounding for package markup
- Markup input parsing (Persian/Arabic digits, %, /skip, bounds 0..500%, negatives, non-numeric)
- Product markup storage per variant in DB
- Admin ProductAdd and ProductEdit FSM markup step
- Admin confirmation / detail preview showing markup, final price, and availability
- Catalog card price display alignment
- Cart calculation and item snapshot alignment
- Checkout commit order snapshotting (unit_price, weight_grams, markup_percent)
- Backward compatibility with legacy products and 0% markup
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy import select

from app.db.models import OrderItem, Product
from app.handlers import customer as customer_mod
from app.handlers import manager as manager_mod
from app.services import accounts, cart, catalog, checkout, products
from app.states import ProductAdd, ProductEdit
from app.validation import (
    calculate_package_price,
    parse_markup_percent,
    parse_package_markups,
)


@dataclass
class _Message:
    text: str = ""
    user_id: int = 111
    photo: list = field(default_factory=list)
    bot: object = None

    def __post_init__(self) -> None:
        self.from_user = SimpleNamespace(id=self.user_id, full_name="Admin", username="admin")
        self.sent: list[tuple[str, dict]] = []

    async def answer(self, text: str, **kwargs: object) -> None:
        self.sent.append((text, kwargs))


class _Call:
    def __init__(self, data: str, user_id: int = 111, bot: object = None) -> None:
        self.data = data
        self.user_id = user_id
        self.bot = bot
        self.from_user = SimpleNamespace(id=self.user_id, full_name="User", username="user")
        self.alerts: list[tuple[tuple, dict]] = []
        self.edited: list[tuple[str, dict]] = []
        self.id = "query_123"
        self.chat_instance = "chat_instance_1"

    async def answer(self, *args: object, **kwargs: object) -> None:
        self.alerts.append((args, kwargs))


def _ctx(user_id: int = 111) -> FSMContext:
    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    return FSMContext(storage=storage, key=key)


class _FakeSettings:
    admin_ids = {111, 222}
    admin_contact_label = "@adminfoo"

    def is_admin(self, user_id: int) -> bool:
        return user_id in self.admin_ids


@pytest.fixture(autouse=True)
def _patch_admin_settings_and_edit_text(monkeypatch):
    fake = _FakeSettings()
    monkeypatch.setattr("app.handlers.manager.get_settings", lambda: fake)
    monkeypatch.setattr("app.config.get_settings", lambda: fake)

    async def _fake_edit_text(call: _Call, text: str, kb: object = None, **kwargs: object) -> None:
        call.edited.append((text, {"reply_markup": kb, **kwargs}))

    monkeypatch.setattr("app.handlers.manager.edit_text", _fake_edit_text)
    monkeypatch.setattr("app.handlers.customer.edit_text", _fake_edit_text)


# ============================================================================
# 1. Pure Pricing & Markup Domain Tests
# ============================================================================


def test_calculate_package_price_deterministic_rounding():
    # 1,000,000 Rial/kg, 250g -> base 250,000
    assert calculate_package_price(1_000_000, 250, markup_percent=0) == 250_000
    assert calculate_package_price(1_000_000, 250, markup_percent=10) == 275_000
    assert calculate_package_price(1_000_000, 250, markup_percent=15) == 287_500

    # 1,234,567 Rial/kg, 500g, 5% markup
    # base pkg = (1,234,567 * 500 + 500) // 1000 = 617,284
    # with 5%: (617,284 * 105 + 50) // 100 = 648,148
    assert calculate_package_price(1_234_567, 500, markup_percent=5) == 648_148


def test_parse_markup_percent_inputs():
    assert parse_markup_percent("0") == 0
    assert parse_markup_percent("10") == 10
    assert parse_markup_percent("۱۵") == 15
    assert parse_markup_percent(" 20 % ") == 20
    assert parse_markup_percent("٪۲۵") == 25
    assert parse_markup_percent("/skip") == 0
    assert parse_markup_percent("ندارد") == 0

    with pytest.raises(ValueError):
        parse_markup_percent("-5")

    with pytest.raises(ValueError):
        parse_markup_percent("501")  # max 500%

    with pytest.raises(ValueError):
        parse_markup_percent("invalid")


def test_parse_package_markups_mapping():
    # weights: [250, 500, 1000]
    # Single value applies to all
    assert parse_package_markups("10", [250, 500, 1000]) == {250: 10, 500: 10, 1000: 10}

    # Per weight comma-separated
    assert parse_package_markups("15, 10, 0", [250, 500, 1000]) == {250: 15, 500: 10, 1000: 0}
    assert parse_package_markups("۱۵، ۱۰، ۰", [250, 500, 1000]) == {250: 15, 500: 10, 1000: 0}
    assert parse_package_markups("/skip", [250, 500]) == {250: 0, 500: 0}

    with pytest.raises(ValueError):
        parse_package_markups("10, 20", [250, 500, 1000])  # length mismatch


# ============================================================================
# 2. Cart & Catalog Alignment with Package Markup Tests
# ============================================================================


async def test_cart_and_catalog_pricing_aligned_with_markup(seeded):
    async with seeded.session() as session:
        # Create product with base 1,000,000 Rial/kg and markups: 250g -> 15%, 500g -> 10%
        p = await products.create(
            session,
            name="Specialty Blend",
            description="ترکیب ویژه",
            base_price_per_kg=1_000_000,
            stock_grams=10_000,
            weights=[250, 500],
            package_markups={250: 15, 500: 10},
        )
        pid = p.id

    # Check catalog caption
    async with seeded.session() as session:
        prod = await catalog.public_product(session, pid)
        caption_250 = customer_mod._product_caption(prod, "250", 1)
        caption_500 = customer_mod._product_caption(prod, "500", 1)
        assert "287,500" in caption_250
        assert "550,000" in caption_500

    # Add to cart: 2 of 250g and 1 of 500g
    async with seeded.session() as session:
        await cart.add_or_bump(session, user_id=42, product_id=pid, weight="250", qty=2)
        await cart.add_or_bump(session, user_id=42, product_id=pid, weight="500", qty=1)
        items, total = await cart.list_items(session, 42)

        # 2 * 287,500 + 1 * 550,000 = 575,000 + 550,000 = 1,125,000
        assert total == 1_125_000
        assert items[0]["price"] == 287_500
        assert items[0]["line_total"] == 575_000
        assert items[1]["price"] == 550_000
        assert items[1]["line_total"] == 550_000


# ============================================================================
# 3. Checkout Snapshots (unit_price, weight_grams, markup_percent)
# ============================================================================


async def test_checkout_snapshots_markup_and_unit_price(seeded):
    async with seeded.session() as session:
        p = await products.create(
            session,
            name="Specialty Blend 2",
            base_price_per_kg=1_000_000,
            stock_grams=10_000,
            weights=[250],
            package_markups={250: 20},
        )
        pid = p.id
        await accounts.upsert_user(session, tg_id=55, username="buyer", display_name="Buyer")
        await cart.add_or_bump(session, user_id=55, product_id=pid, weight="250", qty=3)

        order = await checkout.commit_order(
            session,
            user_id=55,
            first_name="رضا",
            last_name="رضایی",
            phone="09121112233",
            postal_code="1234567890",
            address="تهران، خیابان ولیعصر",
        )
        assert order.total == 3 * 300_000  # 250,000 + 20% = 300,000 * 3 = 900,000

        item = (
            await session.scalars(select(OrderItem).where(OrderItem.order_id == order.id))
        ).one()
        assert item.unit_price == 300_000
        assert item.weight_grams == 250
        assert item.markup_percent == 20
        assert item.allocated_grams == 750


# ============================================================================
# 4. Admin Add Wizard & Edit Flow with Markup Step
# ============================================================================


async def test_admin_add_product_wizard_with_markups(seeded):
    ctx = _ctx(111)

    # 1. Start Add Product
    await manager_mod.add_product_start(_Call("admin:add_product", user_id=111), ctx)
    assert await ctx.get_state() == ProductAdd.name.state

    # 2. Name
    await manager_mod.add_product_name(_Message("قهوه ویژه جدید", user_id=111), ctx)
    assert await ctx.get_state() == ProductAdd.stock.state

    # 3. Stock
    await manager_mod.add_product_stock(_Message("5000", user_id=111), ctx)
    assert await ctx.get_state() == ProductAdd.price.state

    # 4. Base Price per kg
    await manager_mod.add_product_price(_Message("1000000", user_id=111), ctx)
    assert await ctx.get_state() == ProductAdd.weights.state

    # 5. Weights
    await manager_mod.add_product_weights(_Message("250, 500", user_id=111), ctx)
    assert await ctx.get_state() == ProductAdd.markups.state

    # 6. Markups
    await manager_mod.add_product_markups(_Message("15, 10", user_id=111), ctx)
    assert await ctx.get_state() == ProductAdd.admin_held.state
    assert (await ctx.get_data())["package_markups"] == {250: 15, 500: 10}

    # 7. Admin Held
    await manager_mod.add_product_admin_held(_Message("0", user_id=111), ctx)
    assert await ctx.get_state() == ProductAdd.image.state

    # 8. Image Skip
    msg_img = _Message("/skip", user_id=111)
    await manager_mod.add_product_image_skip(msg_img, ctx, seeded)
    assert await ctx.get_state() is None

    # Check created product in DB
    async with seeded.session() as session:
        all_p = await products.list_all(session)
        created = next(p for p in all_p if p.name == "قهوه ویژه جدید")
        assert created.get_markup(250) == 15
        assert created.get_markup(500) == 10

        # Detail preview
        body = manager_mod._product_detail_body(created)
        assert "250g" in body
        assert "287,500 ریال" in body
        assert "(مارک‌آپ: 15٪)" in body or "(مارک‌آپ: ۱۵٪)" in body
        assert "500g" in body
        assert "550,000 ریال" in body


async def test_admin_edit_product_markups(seeded):
    ctx = _ctx(111)
    async with seeded.session() as session:
        p = await products.create(
            session,
            name="Edit Markup Blend",
            base_price_per_kg=1_000_000,
            stock_grams=10_000,
            weights=[250, 500],
        )
        pid = p.id

    call = _Call(f"admin:edit:{pid}:markups", user_id=111)
    await manager_mod.admin_product_edit_start(call, ctx)
    assert await ctx.get_state() == ProductEdit.value.state

    msg = _Message("20, 10", user_id=111)
    await manager_mod.admin_product_edit_value(msg, ctx, seeded)
    assert await ctx.get_state() is None

    async with seeded.session() as session:
        updated = await products.get(session, pid)
        assert updated is not None
        assert updated.get_markup(250) == 20
        assert updated.get_markup(500) == 10


# ============================================================================
# 5. Legacy Compatibility & Edge Cases
# ============================================================================


def test_package_markup_edge_cases_and_zero_percent():
    # Fractional / zero percent / no markups
    assert calculate_package_price(1_000_000, 250) == 250_000
    assert calculate_package_price(1_000_000, 250, markup_percent=0) == 250_000

    # Negative or invalid parameters
    with pytest.raises(ValueError):
        calculate_package_price(-1000, 250, 10)
    with pytest.raises(ValueError):
        calculate_package_price(1000, -250, 10)
    with pytest.raises(ValueError):
        calculate_package_price(1000, 250, -5)
    with pytest.raises(ValueError):
        calculate_package_price(1000, 250, "10")  # type: ignore

    # Legacy product with empty package_markups dict
    p = Product(
        name="Legacy",
        base_price_per_kg=1_000_000,
        package_markups={},
    )
    assert p.get_markup(250) == 0
    assert p.get_markup(500) == 0

    p_none = Product(
        name="Legacy None",
        base_price_per_kg=1_000_000,
        package_markups=None,
    )
    assert p_none.get_markup(250) == 0

