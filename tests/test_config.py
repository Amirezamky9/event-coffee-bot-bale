"""Unit tests for Bale bot configuration."""

import re

import pytest
from pydantic import ValidationError

from app.config import Settings, _parse_id_list, get_settings


def test_parse_id_list() -> None:
    assert _parse_id_list("") == []
    assert _parse_id_list("123,456 789") == [123, 456, 789]
    assert _parse_id_list("[111, 222, 333]") == [111, 222, 333]
    assert _parse_id_list("[]") == []


def test_settings_defaults() -> None:
    settings = Settings(
        bale_bot_token="",
        bale_admin_ids="",
        bale_admin_candidate_ids="",
    )
    assert settings.health_port == 8081
    assert settings.health_host == "127.0.0.1"
    assert settings.health_probe_enabled is True
    assert settings.admin_ids == set()
    assert settings.admin_candidate_ids == set()
    assert settings.is_admin(12345678) is False
    assert settings.admin_contact_label == ""


def test_bale_token_validation() -> None:
    valid_settings = Settings(bale_bot_token="1275588422:AA_sample_secret_token")
    assert valid_settings.bale_bot_token == "1275588422:AA_sample_secret_token"

    with pytest.raises(ValidationError) as exc_info:
        Settings(bale_bot_token="malformed_token_without_colon")
    assert "token appears malformed" in str(exc_info.value)


def test_admin_ids_and_helpers() -> None:
    settings = Settings(
        bale_admin_ids="1001, 1002 1003",
        bale_admin_candidate_ids="1001, 1004",
        admin_contact="@support_bale",
    )
    assert settings.admin_ids == {1001, 1002, 1003}
    assert settings.admin_candidate_ids == {1001, 1004}
    assert settings.is_admin(1001) is True
    assert settings.is_admin(9999) is False
    assert settings.admin_contact_label == "@support_bale"


def test_admin_contact_fallback() -> None:
    settings = Settings(
        bale_admin_ids="2002, 1001",
        admin_contact="",
    )
    assert settings.admin_contact_label == "1001"


def test_get_settings_cached() -> None:
    s1 = get_settings()
    s2 = get_settings()
    assert s1 is s2


def test_env_example_has_safe_card_placeholder() -> None:
    from pathlib import Path

    env_example = Path(__file__).resolve().parent.parent / ".env.example"
    assert env_example.exists()
    content = env_example.read_text(encoding="utf-8")
    assert "CARD_NUMBER=" in content
    # Ensure placeholder is clearly non-credential and no 16-digit real card format
    assert (
        "CARD_NUMBER=0000000000000000" in content
        or "CARD_NUMBER=0000-0000-0000-0000" in content
        or "placeholder" in content
    )

    # No real 16-digit card number may appear in the template: every
    # 16-digit run must be the all-zero placeholder or fail the Luhn
    # check (e.g. Bale's test wallet token).
    def _luhn_ok(digits: str) -> bool:
        total = 0
        for i, ch in enumerate(reversed(digits)):
            d = int(ch)
            if i % 2 == 1:
                d = d * 2 - 9 if d * 2 > 9 else d * 2
            total += d
        return total % 10 == 0

    assert all(
        digits == "0" * 16 or not _luhn_ok(digits) for digits in re.findall(r"\d{16}", content)
    )
