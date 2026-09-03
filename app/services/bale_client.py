"""Bale Bot API transport — direct aiohttp client bypassing aiogram.

Plain aiohttp against `{base}/bot{token}/{method}`. JSON body,
`{ok, result, description, error_code, parameters.retry_after}`.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from app.config import get_settings

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=60, connect=10, sock_read=60)


class BaleAPIError(Exception):
    def __init__(
        self, error_code: int, description: str, retry_after: int | None = None
    ):
        self.error_code = error_code
        self.description = description
        self.retry_after = retry_after
        super().__init__(f"{error_code}: {description}")


class BaleTransportError(Exception):
    """Sanitized transport failure — never contains token, full URL, or credentials."""

    def __init__(self, method: str, cause: str) -> None:
        self.method = method
        super().__init__(f"Bale transport error ({method}): {cause}")


class BaleClient:
    """One client per process; create via get_client() after settings load."""

    def __init__(self, token: str | None = None, api_base: str | None = None):
        s = get_settings()
        self._base = (api_base or s.bale_api_base).rstrip("/")
        self._token = token or s.bale_bot_token
        self._session: aiohttp.ClientSession | None = None
        self._closed: bool = False

    async def _request(self, method: str, **params: Any) -> Any:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=REQUEST_TIMEOUT)
        base = self._base
        if not base.endswith("/bot"):
            base = f"{base}/bot"
        url = f"{base}{self._token}/{method}"
        payload = {k: v for k, v in params.items() if v is not None}
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                async with self._session.post(url, json=payload) as resp:
                    data = await resp.json()
            except (TimeoutError, aiohttp.ClientError) as exc:
                if attempt == MAX_ATTEMPTS:
                    raise BaleTransportError(method, type(exc).__name__) from None
                await asyncio.sleep(2**attempt)
                continue
            if data.get("ok"):
                return data["result"]
            err = data.get("error_code", 500)
            desc = data.get("description", "unknown")
            retry_after = (data.get("parameters") or {}).get("retry_after")
            if err == 429 and attempt < MAX_ATTEMPTS:
                await asyncio.sleep(retry_after or 2**attempt)
                continue
            raise BaleAPIError(err, desc, retry_after)
        raise BaleAPIError(500, "unreachable")

    async def close(self) -> None:
        """Idempotent close — safe to call multiple times."""
        if self._closed:
            return
        self._closed = True
        if self._session is not None and not self._session.closed:
            await self._session.close()

    # ---- payments ----
    async def send_invoice(
        self,
        chat_id: int,
        title: str,
        description: str,
        payload: str,
        provider_token: str,
        prices: list[dict],
        photo_url: str | None = None,
    ) -> dict:
        return await self._request(
            "sendInvoice",
            chat_id=chat_id,
            title=title[:32],
            description=description[:255],
            payload=payload,
            provider_token=provider_token,
            prices=prices,
            photo_url=photo_url,
        )

    async def answer_pre_checkout_query(
        self, query_id: str, ok: bool, error_message: str | None = None
    ) -> bool:
        return await self._request(
            "answerPreCheckoutQuery",
            pre_checkout_query_id=query_id,
            ok=ok,
            error_message=None if ok else error_message,
        )

    async def inquire_transaction(self, transaction_id: str) -> dict:
        return await self._request("inquireTransaction", transaction_id=transaction_id)


_client: BaleClient | None = None


def get_client() -> BaleClient:
    global _client
    if _client is None:
        _client = BaleClient()
    return _client


async def close_client() -> None:
    """Close the singleton client if one was created. Idempotent."""
    global _client
    if _client is not None:
        await _client.close()
        _client = None
