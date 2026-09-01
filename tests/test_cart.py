"""Cart repository: add/bump, inc/dec, remove, clear, totals."""

from __future__ import annotations

from app.services import cart, catalog


async def _add(session, user_id, pid, weight="250", qty=1):
    return await cart.add_or_bump(
        session, user_id=user_id, product_id=pid, weight=weight, qty=qty
    )


async def test_add_bump_same_choice(seeded):
    async with seeded.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        pid = products[0].id
        await cart.add_or_bump(
            session, user_id=1, product_id=pid, weight="250", qty=1
        )
        await cart.add_or_bump(
            session, user_id=1, product_id=pid, weight="250", qty=2
        )
        items, total = await cart.list_items(session, 1)
    assert len(items) == 1
    assert items[0]["qty"] == 3
    assert items[0]["weight"] == "250"
    assert items[0]["grind"] is None
    assert total == 3 * products[0].price


async def test_different_variants_are_separate_lines(seeded):
    async with seeded.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        pid1 = products[0].id
        pid2 = products[1].id
        await _add(session, 1, pid1, weight="250")
        await _add(session, 1, pid1, weight="500")
        await _add(session, 1, pid2, weight="250")
        items, _ = await cart.list_items(session, 1)
    assert len(items) == 3


async def test_inc_and_dec(seeded):
    async with seeded.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        pid = products[0].id
        item = await cart.add_or_bump(
            session, user_id=1, product_id=pid, weight="250", qty=1
        )
        await cart.inc(session, item.id, 1)
        await cart.inc(session, item.id, 1)
        items, _ = await cart.list_items(session, 1)
        assert items[0]["qty"] == 3

        await cart.dec(session, item.id, 1)
        items, _ = await cart.list_items(session, 1)
        assert items[0]["qty"] == 2

        # dec below 1 drops the line
        await cart.dec(session, item.id, 1)
        await cart.dec(session, item.id, 1)
        items, _ = await cart.list_items(session, 1)
        assert items == []


async def test_dec_does_not_touch_other_users(seeded):
    async with seeded.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        pid = products[0].id
        item = await cart.add_or_bump(
            session, user_id=1, product_id=pid, weight="250", qty=1
        )
        await cart.dec(session, item.id, 999)  # wrong user: no-op
        items, _ = await cart.list_items(session, 1)
        assert len(items) == 1
        assert items[0]["qty"] == 1


async def test_remove_and_clear(seeded):
    async with seeded.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        pid = products[0].id
        a = await _add(session, 1, pid, weight="250")
        b = await _add(session, 1, pid, weight="500", qty=2)

        await cart.remove(session, a.id, 1)
        items, total = await cart.list_items(session, 1)
        assert len(items) == 1
        assert items[0]["id"] == b.id

        await cart.clear(session, 1)
        items, total = await cart.list_items(session, 1)
        assert items == []
        assert total == 0


async def test_cart_totals(seeded):
    async with seeded.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        p1, p2 = products[0], products[1]
        await _add(session, 7, p1.id, qty=2)
        await _add(session, 7, p2.id, weight="1000")
        items, total = await cart.list_items(session, 7)
    assert total == 2 * p1.price + p2.price
    assert items[0]["line_total"] == 2 * p1.price


async def test_cart_persists_after_session_close(seeded):
    """Regression: mutating cart ops COMMIT, so a row written in one session
    is visible from a brand-new session (handlers open a fresh session per
    callback — flush-only previously rolled the write back on close)."""
    async with seeded.session() as session:
        products, _, _ = await catalog.public_page(session, 1)
        pid = products[0].id
        item = await cart.add_or_bump(
            session, user_id=11, product_id=pid, weight="250", grind_key="w", qty=2
        )
        item_id = item.id
        await cart.inc(session, item_id, 11)
        await cart.dec(session, item_id, 11)

    # brand-new session must see the committed row
    async with seeded.session() as session:
        items, total = await cart.list_items(session, 11)
        assert len(items) == 1
        assert items[0]["qty"] == 2
        assert total == 2 * items[0]["price"]
