"""Unit tests for the direct Bale API client."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.bale_client import (
    BaleAPIError,
    BaleClient,
    BaleTransportError,
    close_client,
    get_client,
)


class TestBaleAPIError:
    def test_fields(self) -> None:
        err = BaleAPIError(400, "Bad Request", retry_after=5)
        assert err.error_code == 400
        assert err.description == "Bad Request"
        assert err.retry_after == 5
        assert "400" in str(err)

    def test_no_retry_after(self) -> None:
        err = BaleAPIError(403, "Forbidden")
        assert err.retry_after is None


class TestBaleTransportError:
    def test_sanitized(self) -> None:
        err = BaleTransportError("sendInvoice", "TimeoutError")
        assert err.method == "sendInvoice"
        assert "sendInvoice" in str(err)
        assert "token" not in str(err).lower()
        assert "https" not in str(err).lower()


class TestBaleClient:
    def test_init_reads_settings(self) -> None:
        with patch(
            "app.services.bale_client.get_settings",
            return_value=SimpleNamespace(
                bale_api_base="https://tapi.bale.ai",
                bale_bot_token="123:ABC",
            ),
        ):
            client = BaleClient()
            assert client._base == "https://tapi.bale.ai"
            assert client._token == "123:ABC"

    def test_init_explicit_overrides(self) -> None:
        client = BaleClient(token="tok", api_base="https://custom.api/bot")
        assert client._base == "https://custom.api/bot"
        assert client._token == "tok"

    def test_base_trailing_slash_stripped(self) -> None:
        client = BaleClient(token="tok", api_base="https://api.test/")
        assert client._base == "https://api.test"

    @pytest.mark.asyncio
    async def test_close_idempotent(self) -> None:
        client = BaleClient(token="tok", api_base="https://api.test")
        assert client._closed is False
        await client.close()
        assert client._closed is True
        # Second close is safe
        await client.close()
        assert client._closed is True


class TestSingleton:
    def test_get_client_returns_same_instance(self) -> None:
        # Reset singleton for test isolation
        import app.services.bale_client as mod

        mod._client = None
        c1 = get_client()
        c2 = get_client()
        assert c1 is c2
        mod._client = None

    @pytest.mark.asyncio
    async def test_close_client_resets_singleton(self) -> None:
        import app.services.bale_client as mod

        mod._client = None
        c1 = get_client()
        await close_client()
        assert mod._client is None
        c2 = get_client()
        assert c1 is not c2
        await close_client()


class TestBaleClientGateway:
    @pytest.mark.asyncio
    async def test_inquire_maps_fields(self) -> None:
        from app.services.bale_payment import BaleClientGateway, BaleInquiry

        mock_client = AsyncMock()
        mock_client.inquire_transaction.return_value = {
            "id": "tx-123",
            "status": "paid",
            "userID": "42",
            "amount": 500000,
            "currency": "IRR",
        }

        with patch("app.services.bale_client._client", mock_client):
            gateway = BaleClientGateway()
            inquiry = await gateway.inquire("tx-123")

        assert isinstance(inquiry, BaleInquiry)
        assert inquiry.transaction_id == "tx-123"
        assert inquiry.status == "paid"
        assert inquiry.user_id == 42
        assert inquiry.amount == 500000
        assert inquiry.currency == "IRR"

    @pytest.mark.asyncio
    async def test_inquiry_defaults_for_missing_fields(self) -> None:
        from app.services.bale_payment import BaleClientGateway

        mock_client = AsyncMock()
        mock_client.inquire_transaction.return_value = {
            "id": "tx-456",
            "status": "pending",
        }

        with patch("app.services.bale_client._client", mock_client):
            gateway = BaleClientGateway()
            inquiry = await gateway.inquire("tx-456")

        assert inquiry.user_id == 0
        assert inquiry.amount == 0
        assert inquiry.currency == "IRR"
