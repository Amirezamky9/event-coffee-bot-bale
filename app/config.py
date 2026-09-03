"""Application configuration, loaded from environment / `.env`."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _parse_id_list(value: str) -> list[int]:
    raw = value.replace(",", " ").strip()
    if not raw:
        return []
    if value.strip().startswith("["):
        # Accept "[]" or "[1,2,3]" as-is.
        import ast

        parsed = ast.literal_eval(value.strip())
        if isinstance(parsed, list):
            return [int(x) for x in parsed]
    return [int(part) for part in raw.split() if part]


class Settings(BaseSettings):
    """Env-driven settings. A value is only used at runtime by callers."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    log_level: str = Field(default="INFO")

    bale_bot_token: str = ""
    bale_provider_token: str = "WALLET-TEST-1111111111111111"
    bale_payment_sandbox: bool = False
    bale_api_base: str = "https://tapi.bale.ai"
    bale_admin_ids: str = ""
    bale_admin_candidate_ids: str = ""

    # Optional username used on the «پشتیبانی/ادمین» line shown to customers.
    # Omit to fall back to the first admin id from BALE_ADMIN_IDS.
    admin_contact: str = ""

    database_url: str = ""
    test_database_url: str = ""

    # Health & Heartbeat internal server settings
    health_host: str = "127.0.0.1"
    health_port: int = 8081
    health_probe_enabled: bool = True

    card_number: str = ""
    card_holder: str = ""

    @field_validator("bale_bot_token")
    @classmethod
    def _token_well_formed(cls, v: str) -> str:
        if v and ":" not in v:
            raise ValueError("bot token appears malformed (expected '<digits>:<secret>')")
        return v

    @property
    def admin_ids(self) -> set[int]:
        return set(_parse_id_list(self.bale_admin_ids))

    @property
    def admin_candidate_ids(self) -> set[int]:
        return set(_parse_id_list(self.bale_admin_candidate_ids))

    def is_admin(self, user_id: int) -> bool:
        return user_id in self.admin_ids

    @property
    def admin_contact_label(self) -> str:
        """Human-readable support contact for customers: the configured
        username when present, else the first admin's numeric id."""
        if self.admin_contact.strip():
            return self.admin_contact.strip()
        ids = sorted(self.admin_ids)
        if ids:
            return str(ids[0])
        return ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
