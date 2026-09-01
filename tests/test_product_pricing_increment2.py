"""Tests for Increment 2: Product Wizard, Canonical Pricing, and Weight Parsing.

Covers:
- Pure package price calculation with deterministic half-up integer rounding
- Weight and unit parsing (kg/g, Persian/Arabic digits, momayyez, decimal validation, bounds)
- Package weight list validation (duplicates, bounds against stock)
- Admin-held reserve parsing and bounds
- Package availability (floor count and remainder)
- ProductAdd FSM wizard exact state sequence (no grind step)
- ProductEdit persistence of canonical fields
- Legacy row compatibility and non-fabrication guarantee
- Admin access control and FSM cancellation
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from app import texts
from app.db.models import Product
from app.handlers import manager as manager_mod
from app.services import products
from app.states import ProductAdd, ProductEdit
from app.validation import (
    calculate_package_availability,
    calculate_package_price,
    parse_package_weights,
    parse_price_per_kg,
    parse_reserve_grams,
    parse_weight_grams,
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


# ============================================================================
# 1. Pure Pricing Domain Unit Tests
# ============================================================================


def test_calculate_package_price_deterministic_half_up_rounding():
    # Exact integer math: (base_price_per_kg * weight_grams + 500) // 1000
    assert calculate_package_price(1_000_000, 250) == 250_000
    assert calculate_package_price(1_200_000, 250) == 300_000
    assert calculate_package_price(1_500_000, 500) == 750_000
    assert calculate_package_price(1_000_000, 1000) == 1_000_000

    # Half-up rounding checks
    # 1555555 * 250 = 388888750 -> + 500 = 388889250 // 1000 = 388889
    assert calculate_package_price(1_555_555, 250) == 388_889
    # 1000000 * 333 = 333000000 -> + 500 = 333000500 // 1000 = 333000
    assert calculate_package_price(1_000_000, 333) == 333_000
    # 1000001 * 500 = 500000500 -> + 500 = 500001000 // 1000 = 500001
    assert calculate_package_price(1_000_001, 500) == 500_001


@pytest.mark.parametrize(
    ("price", "weight"),
    [
        (0, 250),
        (-100, 250),
        (1_000_000, 0),
        (1_000_000, -250),
        ("1000000", 250),
        (1_000_000, "250"),
        (1_000_000, 250.5),
    ],
)
def test_calculate_package_price_invalid_inputs_rejected(price, weight):
    with pytest.raises(ValueError):
        calculate_package_price(price, weight)  # type: ignore[arg-type]


# ============================================================================
# 2. Weight Parsing & Unit Normalization Tests
# ============================================================================


def test_parse_weight_grams_plain_and_persian_digits():
    assert parse_weight_grams("250") == 250
    assert parse_weight_grams("500") == 500
    assert parse_weight_grams("1000") == 1000
    assert parse_weight_grams("۲۵۰") == 250
    assert parse_weight_grams("۵۰۰") == 500
    assert parse_weight_grams("۱۰۰۰") == 1000
    assert parse_weight_grams("٢٥٠") == 250  # Arabic digits


def test_parse_weight_grams_units_grams_and_kg():
    assert parse_weight_grams("250g") == 250
    assert parse_weight_grams("250 g") == 250
    assert parse_weight_grams("250gr") == 250
    assert parse_weight_grams("250 گرم") == 250
    assert parse_weight_grams("۲۵۰ گرم") == 250

    assert parse_weight_grams("1kg") == 1000
    assert parse_weight_grams("1 kg") == 1000
    assert parse_weight_grams("1 کیلو") == 1000
    assert parse_weight_grams("1 کیلوگرم") == 1000
    assert parse_weight_grams("۱ کیلو") == 1000
    assert parse_weight_grams("5kg") == 5000
    assert parse_weight_grams("۵ کیلوگرم") == 5000


def test_parse_weight_grams_decimal_kg():
    assert parse_weight_grams("0.5kg") == 500
    assert parse_weight_grams("0.5 کیلو") == 500
    assert parse_weight_grams("1.5 kg") == 1500
    assert parse_weight_grams("1.5 کیلوگرم") == 1500
    assert parse_weight_grams("2.25kg") == 2250
    # Persian momayyez and slash
    assert parse_weight_grams("۰/۵ کیلو") == 500
    assert parse_weight_grams("۰٫۵ کیلو") == 500
    assert parse_weight_grams("۱/۵ کیلو") == 1500


def test_parse_weight_grams_rejects_invalid():
    # Zero when not allowed
    with pytest.raises(ValueError):
        parse_weight_grams("0", allow_zero=False)
    with pytest.raises(ValueError):
        parse_weight_grams("0kg", allow_zero=False)

    # Negative
    with pytest.raises(ValueError):
        parse_weight_grams("-100")
    with pytest.raises(ValueError):
        parse_weight_grams("-1 kg")

    # Non-integer fractional grams (decimal-invalid)
    with pytest.raises(ValueError):
        parse_weight_grams("0.3333 kg")  # 333.3g -> fractional
    with pytest.raises(ValueError):
        parse_weight_grams("0.5g")  # 0.5g -> fractional

    # Unknown units
    with pytest.raises(ValueError):
        parse_weight_grams("10 lb")
    with pytest.raises(ValueError):
        parse_weight_grams("500 ml")
    with pytest.raises(ValueError):
        parse_weight_grams("foo")

    # Overflow
    with pytest.raises(ValueError):
        parse_weight_grams("1000000000g", max_grams=100_000_000)


# ============================================================================
# 3. Package Weights & Reserve Parsing Tests
# ============================================================================


def test_parse_package_weights_valid():
    assert parse_package_weights("250, 500, 1000") == [250, 500, 1000]
    assert parse_package_weights("۲۵۰، ۵۰۰، ۱۰۰۰") == [250, 500, 1000]
    assert parse_package_weights("250g, 500g, 1kg") == [250, 500, 1000]
    assert parse_package_weights("250, 0.5kg, 1 کیلو") == [250, 500, 1000]


def test_parse_package_weights_rejects_duplicates_and_stock_overflow():
    # Duplicate
    with pytest.raises(ValueError, match="تکراری|duplicate|Duplicate"):
        parse_package_weights("250, 500, 250")

    # Package larger than total stock
    with pytest.raises(ValueError, match="بزرگ‌تر|exceed|Stock"):
        parse_package_weights("250, 500, 2000", max_stock_grams=1000)

    # Empty
    with pytest.raises(ValueError):
        parse_package_weights("   ,  , ")


def test_parse_reserve_grams_skip_and_bounds():
    assert parse_reserve_grams("/skip", max_stock_grams=5000) == 0
    assert parse_reserve_grams("skip", max_stock_grams=5000) == 0
    assert parse_reserve_grams("0", max_stock_grams=5000) == 0
    assert parse_reserve_grams("۰", max_stock_grams=5000) == 0
    assert parse_reserve_grams("", max_stock_grams=5000) == 0

    assert parse_reserve_grams("1000", max_stock_grams=5000) == 1000
    assert parse_reserve_grams("1kg", max_stock_grams=5000) == 1000
    assert parse_reserve_grams("۵۰۰ گرم", max_stock_grams=5000) == 500

    # Reserve > stock
    with pytest.raises(ValueError):
        parse_reserve_grams("6000", max_stock_grams=5000)

    # Negative reserve
    with pytest.raises(ValueError):
        parse_reserve_grams("-100", max_stock_grams=5000)


def test_calculate_package_availability_floor_and_remainder():
    # Available: 9000g
    assert calculate_package_availability(9000, 250) == (36, 0)
    assert calculate_package_availability(9000, 500) == (18, 0)
    assert calculate_package_availability(9000, 1000) == (9, 0)

    # Available: 2750g
    assert calculate_package_availability(2750, 500) == (5, 250)
    assert calculate_package_availability(2750, 1000) == (2, 750)

    # Available: 200g (less than package size)
    assert calculate_package_availability(200, 250) == (0, 200)


def test_parse_price_per_kg_valid_and_invalid():
    assert parse_price_per_kg("1500000") == 1_500_000
    assert parse_price_per_kg("۱۵۰۰۰۰۰") == 1_500_000
    assert parse_price_per_kg("1,500,000") == 1_500_000

    with pytest.raises(ValueError):
        parse_price_per_kg("0")
    with pytest.raises(ValueError):
        parse_price_per_kg("-1000")
    with pytest.raises(ValueError):
        parse_price_per_kg("abc")


# ============================================================================
# 4. ProductAdd FSM Wizard State Order & No-Grind Step Tests
# ============================================================================


async def test_admin_add_product_wizard_exact_state_order_no_grind(seeded):
    ctx = _ctx(111)

    # 1. Start Add Product
    call_start = _Call("admin:add_product", user_id=111)
    await manager_mod.add_product_start(call_start, ctx)
    assert await ctx.get_state() == ProductAdd.name.state

    # 2. Step 1: Name
    msg_name = _Message("قهوه کلمبیا سوپریمو", user_id=111)
    await manager_mod.add_product_name(msg_name, ctx)
    assert await ctx.get_state() == ProductAdd.stock.state
    assert (await ctx.get_data())["name"] == "قهوه کلمبیا سوپریمو"

    # 3. Step 2: Total Physical Stock (stock_grams)
    msg_stock = _Message("۱۰ کیلوگرم", user_id=111)  # 10 kg with Persian unit
    await manager_mod.add_product_stock(msg_stock, ctx)
    assert await ctx.get_state() == ProductAdd.price.state
    assert (await ctx.get_data())["stock_grams"] == 10000

    # 4. Step 3: Base Price Per Kg
    msg_price = _Message("۱۵۰۰۰۰۰", user_id=111)  # 1,500,000 Rial with Persian digits
    await manager_mod.add_product_price(msg_price, ctx)
    assert await ctx.get_state() == ProductAdd.weights.state
    assert (await ctx.get_data())["base_price_per_kg"] == 1500000

    # 5. Step 4: Package Weight Variants
    msg_weights = _Message("۲۵۰، ۵۰۰، ۱۰۰۰", user_id=111)  # Persian comma
    await manager_mod.add_product_weights(msg_weights, ctx)
    assert await ctx.get_state() == ProductAdd.markups.state
    assert (await ctx.get_data())["weights"] == [250, 500, 1000]

    # 6. Step 5: Package Markups
    msg_markups = _Message("/skip", user_id=111)
    await manager_mod.add_product_markups(msg_markups, ctx)
    assert await ctx.get_state() == ProductAdd.admin_held.state
    assert (await ctx.get_data())["package_markups"] == {250: 0, 500: 0, 1000: 0}

    # 7. Step 6: Optional Admin-Held Reserve (/skip = 0)
    msg_reserve = _Message("۱۰۰۰", user_id=111)  # 1000g reserve
    await manager_mod.add_product_admin_held(msg_reserve, ctx)
    assert await ctx.get_state() == ProductAdd.image.state
    assert (await ctx.get_data())["admin_held_grams"] == 1000

    # 8. Step 7: Image / Skip -> Final DB persistence
    msg_img = _Message("/skip", user_id=111)
    await manager_mod.add_product_image_skip(msg_img, ctx, seeded)
    assert await ctx.get_state() is None
    assert any("ایجاد شد" in sent[0] for sent in msg_img.sent)

    # Verify canonical product in DB
    async with seeded.session() as session:
        all_p = await products.list_all(session)
        created = next(p for p in all_p if p.name == "قهوه کلمبیا سوپریمو")
        assert created.stock_grams == 10000
        assert created.base_price_per_kg == 1500000
        assert created.admin_held_grams == 1000
        assert created.order_reserved_grams == 0
        assert created.sold_grams == 0
        assert created.available_grams == 9000
        assert created.canonical_weights == [250, 500, 1000]
        assert created.is_canonical is True
        assert created.active is True


async def test_admin_add_product_wizard_reserve_skip_defaults_to_zero(seeded):
    ctx = _ctx(111)
    await manager_mod.add_product_start(_Call("admin:add_product", user_id=111), ctx)

    await manager_mod.add_product_name(_Message("قهوه اتیوپی یرگاچف", user_id=111), ctx)
    await manager_mod.add_product_stock(_Message("5000", user_id=111), ctx)
    await manager_mod.add_product_price(_Message("2000000", user_id=111), ctx)
    await manager_mod.add_product_weights(_Message("250, 500", user_id=111), ctx)
    await manager_mod.add_product_markups(_Message("/skip", user_id=111), ctx)

    # Skip reserve
    msg_reserve = _Message("/skip", user_id=111)
    await manager_mod.add_product_admin_held(msg_reserve, ctx)
    assert await ctx.get_state() == ProductAdd.image.state
    assert (await ctx.get_data())["admin_held_grams"] == 0

    msg_img = _Message("/skip", user_id=111)
    await manager_mod.add_product_image_skip(msg_img, ctx, seeded)
    assert await ctx.get_state() is None

    async with seeded.session() as session:
        all_p = await products.list_all(session)
        created = next(p for p in all_p if p.name == "قهوه اتیوپی یرگاچف")
        assert created.stock_grams == 5000
        assert created.admin_held_grams == 0
        assert created.available_grams == 5000


# ============================================================================
# 5. ProductEdit Persistence & Detail Rendering Tests
# ============================================================================


async def test_admin_product_edit_canonical_fields_and_persistence(seeded):
    async with seeded.session() as session:
        p = (await products.list_all(session))[0]
        pid = p.id

    ctx = _ctx(111)

    # 1. Edit Base Price Per Kg
    call_edit_price = _Call(f"admin:edit:{pid}:price", user_id=111)
    await manager_mod.admin_product_edit_start(call_edit_price, ctx)
    assert await ctx.get_state() == ProductEdit.value.state
    msg_price = _Message("۱۸۰۰۰۰۰", user_id=111)
    await manager_mod.admin_product_edit_value(msg_price, ctx, seeded)
    assert texts.PRODUCT_UPDATED in msg_price.sent[0][0]

    # 2. Edit Stock Grams
    call_edit_stock = _Call(f"admin:edit:{pid}:stock", user_id=111)
    await manager_mod.admin_product_edit_start(call_edit_stock, ctx)
    msg_stock = _Message("8kg", user_id=111)
    await manager_mod.admin_product_edit_value(msg_stock, ctx, seeded)

    # 3. Edit Admin Held Grams
    call_edit_held = _Call(f"admin:edit:{pid}:admin_held", user_id=111)
    await manager_mod.admin_product_edit_start(call_edit_held, ctx)
    msg_held = _Message("500", user_id=111)
    await manager_mod.admin_product_edit_value(msg_held, ctx, seeded)

    # 4. Edit Package Weights
    call_edit_weights = _Call(f"admin:edit:{pid}:weights", user_id=111)
    await manager_mod.admin_product_edit_start(call_edit_weights, ctx)
    msg_weights = _Message("250, 500, 1000", user_id=111)
    await manager_mod.admin_product_edit_value(msg_weights, ctx, seeded)

    # Verify DB state
    async with seeded.session() as session:
        updated = await products.get(session, pid)
        assert updated is not None
        assert updated.base_price_per_kg == 1800000
        assert updated.stock_grams == 8000
        assert updated.admin_held_grams == 500
        assert updated.canonical_weights == [250, 500, 1000]
        assert updated.available_grams == 7500
        assert updated.is_canonical is True


async def test_admin_product_detail_displays_package_breakdown_and_available(seeded):
    async with seeded.session() as session:
        p = await products.create(
            session,
            name="کلمبیا اکسلسو",
            description="عطر شکلاتی",
            base_price_per_kg=1_200_000,
            stock_grams=10_000,
            admin_held_grams=1_000,
            weights=[250, 500, 1000],
            image_url=None,
        )
        pid = p.id

    ctx = _ctx(111)
    call_detail = _Call(f"admin:prod:{pid}:view", user_id=111)
    await manager_mod.admin_product_detail(call_detail, ctx, seeded)

    assert len(call_detail.edited) == 1
    body, _ = call_detail.edited[0]

    assert "کلمبیا اکسلسو" in body
    assert "1,200,000" in body
    assert "10,000" in body
    assert "1,000" in body
    assert "9,000" in body  # available capacity
    # Package counts breakdown
    # 250g package: (1200000*250+500)//1000 = 300,000 Rial | 9000 // 250 = 36 packages
    assert "300,000" in body
    assert "36" in body


# ============================================================================
# 6. Legacy Row Compatibility & Non-Fabrication Tests
# ============================================================================


async def test_legacy_product_not_fabricated_and_backward_compatible(seeded):
    async with seeded.session() as session:
        # Create a simulated legacy product without canonical setup
        legacy = Product(
            name="Legacy Blend",
            description="سفارش قدیمی",
            price=250_000,
            base_price_per_kg=1_000_000,  # DB default
            weight_variants=["250", "500"],  # string list
            stock_grams=0,
            admin_held_grams=0,
            order_reserved_grams=0,
            sold_grams=0,
            is_canonical=False,
            active=True,
        )
        session.add(legacy)
        await session.commit()
        legacy_id = legacy.id

    async with seeded.session() as session:
        loaded = await products.get(session, legacy_id)
        assert loaded is not None
        assert loaded.is_canonical is False
        assert loaded.price == 250_000
        # String weight_variants parsed safely as canonical_weights
        assert loaded.canonical_weights == [250, 500]
        # available_grams is 0
        assert loaded.available_grams == 0


# ============================================================================
# 7. Admin Access Control & FSM Cancellation
# ============================================================================


async def test_unauthorized_user_blocked_from_new_product_wizard(seeded):
    ctx = _ctx(999)  # Non-admin
    call_start = _Call("admin:add_product", user_id=999)
    await manager_mod.add_product_start(call_start, ctx)
    assert any(args and texts.ERROR_NOT_ADMIN in str(args[0]) for args, _ in call_start.alerts)
    assert await ctx.get_state() is None


@pytest.mark.parametrize("cancel_cmd", ["بازگشت", "انصراف", "/cancel"])
async def test_admin_cancel_during_wizard_clears_fsm(cancel_cmd):
    ctx = _ctx(111)
    await ctx.set_state(ProductAdd.stock)
    await ctx.update_data(name="Sample")

    msg = _Message(cancel_cmd, user_id=111)
    await manager_mod.admin_cancel_by_text(msg, ctx)

    assert await ctx.get_state() is None
    assert texts.FLOW_CANCELLED in msg.sent[0][0]
