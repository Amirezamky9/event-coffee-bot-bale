"""Tests for Google Drive v3 adapter, resumable upload, checksum verification, and retention."""

from __future__ import annotations

import json
from datetime import UTC
from pathlib import Path

import pytest

from scripts import gdrive_sync

REPO_ROOT = Path(__file__).resolve().parent.parent


class MockHTTPResponse:
    def __init__(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.status = status
        self.headers = headers
        self._body = body

    def read(self, amt: int | None = None) -> bytes:
        if amt is None:
            b = self._body
            self._body = b""
            return b
        b = self._body[:amt]
        self._body = self._body[amt:]
        return b

    def __enter__(self) -> MockHTTPResponse:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        pass


def test_gdrive_auth_missing_token(tmp_path: Path) -> None:
    client = gdrive_sync.GoogleDriveClient(
        token_path=tmp_path / "missing_token.json",
        client_secret_path=tmp_path / "missing_secret.json",
    )
    with pytest.raises(gdrive_sync.GoogleDriveAuthError):
        client._load_and_refresh_token()


def test_gdrive_upload_and_readback_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token_file = tmp_path / "google_token.json"
    token_file.write_text(
        json.dumps(
            {
                "token": "mock-access-token-12345",
                "refresh_token": "mock-refresh-token-67890",
                "token_uri": "https://oauth2.googleapis.com/token",
                "client_id": "mock-client-id",
                "client_secret": "mock-client-secret",
            }
        ),
        encoding="utf-8",
    )

    test_file = tmp_path / "evcoffee-20260901-030000.dump.enc"
    test_file.write_text("encrypted mock backup payload data", encoding="utf-8")
    expected_sha256 = gdrive_sync.compute_sha256(test_file)

    calls = []

    def mock_urlopen(req, timeout=30):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        method = req.get_method() if hasattr(req, "get_method") else "GET"
        data = req.data if hasattr(req, "data") else None
        calls.append({"url": url, "method": method, "data": data})

        # 1. Folder query/create
        if "https://www.googleapis.com/drive/v3/files?" in url and method == "GET":
            return MockHTTPResponse(
                200,
                {"content-type": "application/json"},
                b'{"files": [{"id": "mock-folder-id-123", "name": "Backups"}]}',
            )

        # 2. Resumable upload session start
        if (
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable" in url
            and method == "POST"
        ):
            return MockHTTPResponse(
                200,
                {
                    "location": "https://www.googleapis.com/upload/drive/v3/files?upload_id=mock_session_456"
                },
                b"",
            )

        # 3. Resumable upload chunk PUT
        if (
            "https://www.googleapis.com/upload/drive/v3/files?upload_id=mock_session_456" in url
            and method == "PUT"
        ):
            return MockHTTPResponse(
                200,
                {"content-type": "application/json"},
                b'{"id": "mock-file-id-789", "name": "evcoffee-20260901-030000.dump.enc"}',
            )

        # 4. Get metadata readback
        if "https://www.googleapis.com/drive/v3/files/mock-file-id-789" in url and method == "GET":
            meta = {
                "id": "mock-file-id-789",
                "name": "evcoffee-20260901-030000.dump.enc",
                "size": str(test_file.stat().st_size),
                "properties": {"sha256": expected_sha256},
                "md5Checksum": "mockmd5",
                "modifiedTime": "2026-09-01T03:00:00.000Z",
            }
            return MockHTTPResponse(
                200, {"content-type": "application/json"}, json.dumps(meta).encode("utf-8")
            )

        # 5. List files in folder (for retention)
        if "https://www.googleapis.com/drive/v3/files" in url and method == "GET":
            return MockHTTPResponse(200, {"content-type": "application/json"}, b'{"files": []}')

        return MockHTTPResponse(200, {}, b"{}")

    monkeypatch.setattr(gdrive_sync.urllib.request, "urlopen", mock_urlopen)

    client = gdrive_sync.GoogleDriveClient(token_path=token_file)
    folder_id = client.find_or_create_folder_path(["Monitoring", "Backups"])
    assert folder_id == "mock-folder-id-123"

    res = client.upload_file_resumable(test_file, test_file.name, folder_id)
    assert res["file_id"] == "mock-file-id-789"
    assert res["sha256"] == expected_sha256
    assert res["size"] == test_file.stat().st_size


def test_prune_remote_retention_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test remote 14 daily / 8 weekly / 6 monthly retention pruning."""
    deleted_ids = []

    class MockClient:
        def __init__(self, files):
            self._files = files

        def list_files_in_folder(self, folder_id):
            return self._files

        def delete_file(self, file_id):
            deleted_ids.append(file_id)
            return True

    from datetime import datetime, timedelta

    now = datetime(2026, 9, 1, 3, 0, 0, tzinfo=UTC)
    mock_files = []
    for i in range(40):
        dt = now - timedelta(days=i)
        ts = dt.strftime("%Y%m%d-%H%M%S")
        mock_files.append(
            {
                "id": f"fid-{i}",
                "name": f"evcoffee-{ts}.dump.enc",
                "size": "1000",
            }
        )

    client = MockClient(mock_files)
    pruned_count, pruned_names = gdrive_sync.prune_remote_retention(
        client, "mock-folder", dry_run=False
    )

    assert pruned_count > 0
    assert len(deleted_ids) == pruned_count
    # Verify at least 14 daily + some weekly/monthly retained
    retained_count = len(mock_files) - pruned_count
    assert 14 <= retained_count < 40


def test_prune_remote_retention_never_deletes_sole_backup() -> None:
    deleted_ids = []

    class MockClient:
        def list_files_in_folder(self, folder_id):
            return [{"id": "sole-id", "name": "evcoffee-20260901-030000.dump.enc"}]

        def delete_file(self, file_id):
            deleted_ids.append(file_id)
            return True

    client = MockClient()
    pruned_count, _ = gdrive_sync.prune_remote_retention(client, "mock-folder", dry_run=False)
    assert pruned_count == 0
    assert len(deleted_ids) == 0


def test_gdrive_upload_failure_injection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When Drive upload encounters an HTTP error, fail closed without crashing."""
    token_file = tmp_path / "google_token.json"
    token_file.write_text(json.dumps({"token": "mock-tok"}), encoding="utf-8")
    test_file = tmp_path / "evcoffee-20260901-030000.dump.enc"
    test_file.write_text("payload", encoding="utf-8")

    def mock_fail(req, timeout=30):
        import urllib.error

        raise urllib.error.HTTPError("https://mock", 500, "Internal Server Error", {}, None)

    monkeypatch.setattr(gdrive_sync.urllib.request, "urlopen", mock_fail)

    client = gdrive_sync.GoogleDriveClient(token_path=token_file)
    with pytest.raises(gdrive_sync.GoogleDriveAPIError):
        client.upload_file_resumable(test_file, test_file.name, "folder-id")
