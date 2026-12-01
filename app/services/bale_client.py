"""Bale Bot API transport — direct aiohttp client bypassing aiogram.

Plain aiohttp against `{base}/bot{token}/{method}`. JSON body for most calls,
multipart/form-data for file uploads (sendDocument).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, BinaryIO, cast

import aiohttp

from app.config import get_settings

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=60, connect=10, sock_read=60)


class BaleAPIError(Exception):
    def __init__(self, error_code: int, description: str, retry_after: int | None = None):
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

    async def _request(self, method: str, **params: Any) -> dict[str, Any]:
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
                return cast("dict[str, Any]", data["result"])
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
        prices: list[dict[str, Any]],
        photo_url: str | None = None,
    ) -> dict[str, Any]:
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

    async def send_message(
        self,
        chat_id: int,
        text: str,
        parse_mode: str | None = None,
        reply_markup: Any = None,
    ) -> dict[str, Any]:
        return await self._request(
            "sendMessage",
            chat_id=chat_id,
            text=text,
            parse_mode=parse_mode,
            reply_markup=reply_markup,
        )

    async def answer_pre_checkout_query(
        self, query_id: str, ok: bool, error_message: str | None = None
    ) -> bool:
        return cast(
            "bool",
            await self._request(
                "answerPreCheckoutQuery",
                pre_checkout_query_id=query_id,
                ok=ok,
                error_message=None if ok else error_message,
            ),
        )

    async def inquire_transaction(self, transaction_id: str) -> dict[str, Any]:
        return await self._request("inquireTransaction", transaction_id=transaction_id)

    # ---- file uploads (multipart/form-data) ----
    async def send_document(
        self,
        chat_id: int,
        document: Path | bytes | BinaryIO | AsyncIterator[bytes],
        filename: str = "document",
        caption: str | None = None,
    ) -> dict[str, Any]:
        """Send a document via multipart/form-data POST (Bale Bot API sendDocument)."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=REQUEST_TIMEOUT)
        base = self._base
        if not base.endswith("/bot"):
            base = f"{base}/bot"
        url = f"{base}{self._token}/sendDocument"

        # Read Path bytes once (not in loop) to avoid repeated I/O on retry.
        # ponytail: aiohttp.FormData supports file-like objects directly;
        # if documents get large, stream instead of buffering.
        doc_bytes: bytes
        if isinstance(document, Path):
            doc_bytes = await asyncio.to_thread(document.read_bytes)
        elif isinstance(document, bytes):
            doc_bytes = document
        elif isinstance(document, AsyncIterator):
            doc_bytes = b"".join([chunk async for chunk in document])
        else:
            doc_bytes = await asyncio.to_thread(document.read)

        for attempt in range(1, MAX_ATTEMPTS + 1):
            form = aiohttp.FormData()
            form.add_field("chat_id", str(chat_id))
            form.add_field(
                "document",
                doc_bytes,
                filename=filename,
                content_type="application/octet-stream",
            )
            if caption:
                form.add_field("caption", caption)

            try:
                async with self._session.post(url, data=form) as resp:
                    data = await resp.json()
            except (TimeoutError, aiohttp.ClientError) as exc:
                if attempt == MAX_ATTEMPTS:
                    raise BaleTransportError("sendDocument", type(exc).__name__) from None
                await asyncio.sleep(2**attempt)
                continue
            if data.get("ok"):
                return cast("dict[str, Any]", data["result"])
            err = data.get("error_code", 500)
            desc = data.get("description", "unknown")
            retry_after = (data.get("parameters") or {}).get("retry_after")
            if err == 429 and attempt < MAX_ATTEMPTS:
                await asyncio.sleep(retry_after or 2**attempt)
                continue
            raise BaleAPIError(err, desc, retry_after)
        raise BaleAPIError(500, "unreachable")

    async def send_photo(self, chat_id: int, photo: str) -> dict[str, Any]:
        """Send a photo by URL via multipart/form-data POST (Bale sendPhoto).

        Bale's sendPhoto accepts the photo as a string field (URL or file_id);
        sending it as plain form data avoids binary re-upload from our side.
        """
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=REQUEST_TIMEOUT)
        base = self._base
        if not base.endswith("/bot"):
            base = f"{base}/bot"
        url = f"{base}{self._token}/sendPhoto"

        for attempt in range(1, MAX_ATTEMPTS + 1):
            form = aiohttp.FormData()
            form.add_field("chat_id", str(chat_id))
            form.add_field("photo", photo, content_type="image/jpeg")

            try:
                async with self._session.post(url, data=form) as resp:
                    data = await resp.json()
            except (TimeoutError, aiohttp.ClientError) as exc:
                if attempt == MAX_ATTEMPTS:
                    raise BaleTransportError("sendPhoto", type(exc).__name__) from None
                await asyncio.sleep(2**attempt)
                continue
            if data.get("ok"):
                return cast("dict[str, Any]", data["result"])
            err = data.get("error_code", 500)
            desc = data.get("description", "unknown")
            retry_after = (data.get("parameters") or {}).get("retry_after")
            if err == 429 and attempt < MAX_ATTEMPTS:
                await asyncio.sleep(retry_after or 2**attempt)
                continue
            raise BaleAPIError(err, desc, retry_after)
        raise BaleAPIError(500, "unreachable")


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
