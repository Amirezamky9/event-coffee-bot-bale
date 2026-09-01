"""Catalog visibility (active only, paging) and admin product CRUD."""

from __future__ import annotations

from app.services import catalog, products


async def test_public_page_returns_only_active(seeded):
    async with seeded.session() as session:
        objs, page, total_pages = await catalog.public_page(session, 1)
        assert len(objs) == 2  # inactive one is hidden
        assert page == 1
        assert total_pages == 1


async def test_public_product_hides_inactive(seeded):
    async with seeded.session() as session:
        all_products = await products.list_all(session)
        inactive = [p for p in all_products if not p.active][0]
        assert await catalog.public_product(session, inactive.id) is None


async def test_deactivate_and_reactivate(seeded):
    async with seeded.session() as session:
        p = (await products.list_all(session))[0]
        await products.set_active(session, p.id, False)
        assert await catalog.public_product(session, p.id) is None
        await products.set_active(session, p.id, True)
        assert (await catalog.public_product(session, p.id)).id == p.id


async def test_soft_delete_hides_but_keeps_row(seeded):
    """products.delete soft-deletes: hidden from public, row still in DB."""
    async with seeded.session() as session:
        all_products = await products.list_all(session)
        target = all_products[0]
        deleted = await products.delete(session, target.id)
        assert deleted is True
        visible = await catalog.public_page(session, 1)
        assert all(p.id != target.id for p in visible[0])
        # row still present (active=False), public_product hides it
        row = await products.get(session, target.id)
        assert row is not None and row.active is False
        assert await catalog.public_product(session, target.id) is None


async def test_paging(seeded):
    # add 8 more so total = 10 active products, PAGE_SIZE=5 → 2 pages
    async with seeded.session() as session:
        for i in range(8):
            await products.create(
                session,
                name=f"Bean {i}",
                description=None,
                price=100_000,
                weights=["250"],
                grind=False,
                image_url=None,
            )
        _, page, total_pages = await catalog.public_page(session, 1)
        assert page == 1
        assert total_pages == 2
        page2_objs, page2, total_pages2 = await catalog.public_page(session, 2)
        assert page2 == 2
        assert len(page2_objs) == 5
        # out-of-range clamps back
        _, clamped, _ = await catalog.public_page(session, 99)
        assert clamped == total_pages


async def test_admin_list_returns_inactive_too(seeded):
    async with seeded.session() as session:
        all_products = await products.list_all(session)
        assert len(all_products) == 3
        assert any(not p.active for p in all_products)


async def test_product_add_persists_after_session_close(seeded):
    """Regression: products.create commits, so a row written in one session is
    visible from a brand-new session."""
    async with seeded.session() as session:
        await products.create(
            session,
            name="Colombia",
            description="تازه",
            price=300_000,
            weights=["250"],
            grind=True,
            image_url=None,
        )

    async with seeded.session() as session:
        all_products = await products.list_all(session)
        names = [p.name for p in all_products]
        assert "Colombia" in names
