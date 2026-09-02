"""Bale-only admin authorization acceptance tests."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from app import texts
from app.config import Settings
from app.handlers import customer, manager
from app.states import ProductAdd

AUTHORIZED_BALE_ID = 66881162
LEGACY_CANDIDATE_ID = 12345678


@dataclass
class _Message:
    text: str = ""
    user_id: int = AUTHORIZED_BALE_ID
    sent: list[tuple[str, dict]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.from_user = SimpleNamespace(
            id=self.user_id, full_name="Bale Admin", username="bale_admin"
        )

    async def answer(self, text: str, **kwargs: object) -> None:
        self.sent.append((text, kwargs))


class _Call:
    def __init__(self, data: str, user_id: int) -> None:
        self.data = data
        self.from_user = SimpleNamespace(id=user_id, full_name="Bale User", username="bale_user")
        self.alerts: list[tuple[tuple, dict]] = []

    async def answer(self, *args: object, **kwargs: object) -> None:
        self.alerts.append((args, kwargs))


def _ctx(user_id: int) -> FSMContext:
    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    return FSMContext(storage=storage, key=key)


def test_bale_settings_authorize_only_explicit_admin_and_ignore_candidates() -> None:
    settings = Settings(
        bale_admin_ids=str(AUTHORIZED_BALE_ID),
        bale_admin_candidate_ids=str(LEGACY_CANDIDATE_ID),
    )

    assert settings.admin_ids == {AUTHORIZED_BALE_ID}
    assert settings.is_admin(AUTHORIZED_BALE_ID)
    assert not settings.is_admin(24681357)
    assert not settings.is_admin(LEGACY_CANDIDATE_ID)


async def test_authorized_bale_admin_enters_panel_and_starts_product_add(monkeypatch) -> None:
    settings = Settings(bale_admin_ids=str(AUTHORIZED_BALE_ID))
    monkeypatch.setattr(manager, "get_settings", lambda: settings)

    message = _Message(user_id=AUTHORIZED_BALE_ID)
    await manager.admin_entry(message)
    assert texts.ADMIN_MENU in message.sent[0][0]

    state = _ctx(AUTHORIZED_BALE_ID)
    call = _Call("admin:add_product", AUTHORIZED_BALE_ID)
    monkeypatch.setattr(manager, "edit_text", _fake_edit_text)
    await manager.add_product_start(call, state)
    assert await state.get_state() == ProductAdd.name.state


async def test_other_bale_user_and_legacy_candidate_are_denied(monkeypatch) -> None:
    settings = Settings(bale_admin_ids=str(AUTHORIZED_BALE_ID))
    monkeypatch.setattr(manager, "get_settings", lambda: settings)

    for user_id in (24681357, LEGACY_CANDIDATE_ID):
        message = _Message(user_id=user_id)
        await manager.admin_entry(message)
        assert texts.ERROR_NOT_ADMIN in message.sent[0][0]

        call = _Call("admin:menu", user_id)
        await manager.admin_menu(call)
        assert any(texts.ERROR_NOT_ADMIN in str(args[0]) for args, _ in call.alerts)


async def test_admin_fsm_does_not_enroll_or_advance_unauthorized_user(monkeypatch) -> None:
    settings = Settings(bale_admin_ids=str(AUTHORIZED_BALE_ID))
    monkeypatch.setattr(manager, "get_settings", lambda: settings)
    state = _ctx(LEGACY_CANDIDATE_ID)
    await state.set_state(ProductAdd.name)

    message = _Message("Injected product", user_id=LEGACY_CANDIDATE_ID)
    await manager.add_product_name(message, state)
    assert message.sent == []
    assert await state.get_state() == ProductAdd.name.state


async def test_customer_start_and_catalog_remain_available(seeded, monkeypatch) -> None:
    monkeypatch.setattr(customer, "edit_text", _fake_edit_text)
    message = _Message(user_id=24681357)
    state = _ctx(24681357)
    await customer.on_start(message, state, seeded)
    assert texts.WELCOME in message.sent[0][0]
    markup = message.sent[0][1]["reply_markup"]
    assert any(
        button.callback_data == "menu:catalog" for row in markup.inline_keyboard for button in row
    )

    call = _Call("menu:catalog", 24681357)
    await customer.show_catalog(call, seeded)
    assert texts.CATALOG_TITLE in call.edited[0]


async def test_authorized_bale_user_start_gets_welcome_and_menu_callbacks(seeded) -> None:
    message = _Message(user_id=AUTHORIZED_BALE_ID)
    state = _ctx(AUTHORIZED_BALE_ID)

    await customer.on_start(message, state, seeded)

    assert len(message.sent) == 1
    assert texts.WELCOME in message.sent[0][0]
    markup = message.sent[0][1]["reply_markup"]
    callbacks = {button.callback_data for row in markup.inline_keyboard for button in row}
    assert {"menu:catalog", "menu:cart", "menu:help", "menu:orders"} <= callbacks


def test_bale_example_has_no_effective_or_candidate_admin_id() -> None:
    content = (Path(__file__).resolve().parents[1] / ".env.example").read_text()
    assert "BALE_ADMIN_IDS=12345678" not in content
    assert "BALE_ADMIN_CANDIDATE_IDS=12345678" not in content
    assert "BALE_ADMIN_IDS=66881162" not in content


async def _fake_edit_text(call: _Call, text: str, kb: object = None, **kwargs: object) -> None:
    call.edited = (text, kb, kwargs)
