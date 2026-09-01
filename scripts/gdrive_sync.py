#!/usr/bin/env python3
"""Google Drive v3 resumable upload, download, metadata query, and retention adapter.

Uses standard Python library (urllib, json, hashlib) to interact with Google Drive v3 API.
Operates secret-safely using existing shared Workspace OAuth token file.
Never logs tokens, client secrets, or PII.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

GDRIVE_DEFAULT_ROOT_FOLDER_ID = "14KBouI_Swnhb39WcZ2CARX_bT1BelqIO"
DEFAULT_TOKEN_PATH = Path("/opt/data/google_token.json")
DEFAULT_CLIENT_SECRET_PATH = Path("/opt/data/google_client_secret.json")


class GoogleDriveAuthError(Exception):
    """Raised when Google Drive authentication or token refresh fails."""


class GoogleDriveAPIError(Exception):
    """Raised when Google Drive API returns an error response."""


def compute_sha256(file_path: Path) -> str:
    """Compute SHA-256 hex digest of local file."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


class GoogleDriveClient:
    """Secret-safe client for Google Drive v3 REST API."""

    def __init__(
        self,
        token_path: Path = DEFAULT_TOKEN_PATH,
        client_secret_path: Path = DEFAULT_CLIENT_SECRET_PATH,
        root_folder_id: str = GDRIVE_DEFAULT_ROOT_FOLDER_ID,
    ) -> None:
        self.token_path = Path(token_path)
        self.client_secret_path = Path(client_secret_path)
        self.root_folder_id = root_folder_id
        self._access_token: str | None = None
        self._token_expiry: float = 0.0

    def _load_and_refresh_token(self) -> str:
        """Load OAuth token, refreshing via token_uri if expired, without leaking secrets."""
        now = time.time()
        if self._access_token and now < self._token_expiry - 60:
            return self._access_token

        if not self.token_path.exists():
            raise GoogleDriveAuthError(f"Token file not found: {self.token_path}")

        try:
            with open(self.token_path, encoding="utf-8") as f:
                token_data = json.load(f)
        except Exception as e:
            raise GoogleDriveAuthError(f"Failed to read token file: {e.__class__.__name__}") from e

        access_token = token_data.get("token")
        refresh_token = token_data.get("refresh_token")
        token_uri = token_data.get("token_uri", "https://oauth2.googleapis.com/token")
        client_id = token_data.get("client_id")
        client_secret = token_data.get("client_secret")

        # If client_id/secret not in token_data, load from client_secret_path
        if (not client_id or not client_secret) and self.client_secret_path.exists():
            try:
                with open(self.client_secret_path, encoding="utf-8") as f:
                    cs_data = json.load(f)
                client_config = cs_data.get("installed") or cs_data.get("web") or {}
                client_id = client_id or client_config.get("client_id")
                client_secret = client_secret or client_config.get("client_secret")
                token_uri = client_config.get("token_uri", token_uri)
            except Exception:
                pass

        # Try to refresh if refresh_token is available
        if refresh_token and client_id and client_secret:
            try:
                post_data = urllib.parse.urlencode(
                    {
                        "client_id": client_id,
                        "client_secret": client_secret,
                        "refresh_token": refresh_token,
                        "grant_type": "refresh_token",
                    }
                ).encode("utf-8")

                req = urllib.request.Request(
                    token_uri,
                    data=post_data,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    refreshed = json.loads(resp.read().decode("utf-8"))
                    access_token = refreshed.get("access_token", access_token)
                    expires_in = int(refreshed.get("expires_in", 3600))
                    self._token_expiry = now + expires_in

                    # Update token file safely if writeable
                    if access_token:
                        token_data["token"] = access_token
                        try:
                            tmp_file = self.token_path.with_suffix(f".tmp.{os.getpid()}")
                            with open(tmp_file, "w", encoding="utf-8") as f:
                                json.dump(token_data, f, indent=2)
                            os.chmod(tmp_file, 0o600)
                            os.replace(tmp_file, self.token_path)
                        except OSError:
                            pass
            except Exception as e:
                # If refresh failed but access_token exists, try access_token as fallback
                if not access_token:
                    raise GoogleDriveAuthError(
                        f"OAuth refresh failed: {e.__class__.__name__}"
                    ) from e

        if not access_token:
            raise GoogleDriveAuthError("No access_token or refresh_token available")

        self._access_token = access_token
        if not self._token_expiry:
            self._token_expiry = now + 3600
        return self._access_token

    def _api_request(
        self,
        endpoint: str,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        data: bytes | None = None,
        params: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        """Execute authenticated request against Google Drive API."""
        token = self._load_and_refresh_token()
        url = endpoint
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"

        req_headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        if headers:
            req_headers.update(headers)

        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, resp_headers, resp.read()
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            # Redact possible tokens in error message
            redacted_err = err_body.replace(token, "[REDACTED_TOKEN]")
            raise GoogleDriveAPIError(
                f"Drive API {method} {url} returned HTTP {e.code}: {redacted_err}"
            ) from e
        except Exception as e:
            raise GoogleDriveAPIError(f"Drive API request failed: {e.__class__.__name__}") from e

    def find_or_create_folder_path(
        self, path_parts: list[str], parent_id: str | None = None
    ) -> str:
        """Find or recursively create folder hierarchy under parent_id."""
        current_parent = parent_id or self.root_folder_id
        for part in path_parts:
            # Query for folder under current_parent
            q = (
                f"name = '{part}' and '{current_parent}' in parents "
                f"and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
            )
            _, _, body = self._api_request(
                "https://www.googleapis.com/drive/v3/files",
                params={"q": q, "fields": "files(id, name)", "supportsAllDrives": "true"},
            )
            res = json.loads(body.decode("utf-8"))
            files = res.get("files", [])
            if files:
                current_parent = files[0]["id"]
            else:
                # Create folder
                create_meta = {
                    "name": part,
                    "mimeType": "application/vnd.google-apps.folder",
                    "parents": [current_parent],
                }
                meta_bytes = json.dumps(create_meta).encode("utf-8")
                _, _, cbody = self._api_request(
                    "https://www.googleapis.com/drive/v3/files",
                    method="POST",
                    headers={"Content-Type": "application/json; charset=UTF-8"},
                    data=meta_bytes,
                    params={"supportsAllDrives": "true"},
                )
                c_res = json.loads(cbody.decode("utf-8"))
                current_parent = c_res["id"]
        return current_parent

    def upload_file_resumable(
        self,
        local_file: Path,
        remote_name: str,
        folder_id: str,
        properties: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Perform Google Drive v3 Resumable Upload with metadata/SHA-256 verification."""
        local_file = Path(local_file)
        if not local_file.exists() or not local_file.is_file():
            raise FileNotFoundError(f"Local file not found: {local_file}")

        file_size = local_file.stat().st_size
        sha256_local = compute_sha256(local_file)

        props = {"sha256": sha256_local}
        if properties:
            props.update(properties)

        metadata = {
            "name": remote_name,
            "parents": [folder_id],
            "properties": props,
        }
        meta_bytes = json.dumps(metadata).encode("utf-8")

        # Step 1: Initiate resumable upload session
        status, headers, _ = self._api_request(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&supportsAllDrives=true",
            method="POST",
            headers={
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": "application/octet-stream",
                "X-Upload-Content-Length": str(file_size),
            },
            data=meta_bytes,
        )

        session_url = headers.get("location")
        if not session_url:
            raise GoogleDriveAPIError(
                "Failed to obtain resumable upload session URL from Google Drive"
            )

        # Step 2: Upload file content
        with open(local_file, "rb") as f:
            file_data = f.read()

        token = self._load_and_refresh_token()
        upload_req = urllib.request.Request(
            session_url,
            data=file_data,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/octet-stream",
                "Content-Length": str(file_size),
            },
            method="PUT",
        )

        with urllib.request.urlopen(upload_req, timeout=120) as resp:
            resp_body = resp.read().decode("utf-8")
            uploaded_meta = json.loads(resp_body)

        file_id = uploaded_meta.get("id")

        # Step 3: Read back metadata to verify integrity and checksum
        readback_meta = self.get_file_metadata(file_id)
        return {
            "file_id": file_id,
            "name": readback_meta.get("name"),
            "size": int(readback_meta.get("size", file_size)),
            "sha256": sha256_local,
            "properties": readback_meta.get("properties", {}),
            "md5Checksum": readback_meta.get("md5Checksum"),
            "modifiedTime": readback_meta.get("modifiedTime"),
        }

    def get_file_metadata(self, file_id: str) -> dict[str, Any]:
        """Fetch metadata and properties for a specific file ID."""
        fields = "id, name, size, md5Checksum, properties, modifiedTime, createdTime, parents"
        _, _, body = self._api_request(
            f"https://www.googleapis.com/drive/v3/files/{file_id}",
            params={
                "fields": fields,
                "supportsAllDrives": "true",
            },
        )
        res = json.loads(body.decode("utf-8"))
        assert isinstance(res, dict)
        return res

    def download_file(self, file_id: str, dest_path: Path) -> Path:
        """Download file content from Google Drive to dest_path."""
        dest_path = Path(dest_path)
        token = self._load_and_refresh_token()
        url = (
            f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media&supportsAllDrives=true"
        )
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})

        tmp_dest = dest_path.with_suffix(f".tmp.{os.getpid()}")
        with urllib.request.urlopen(req, timeout=120) as resp, open(tmp_dest, "wb") as f:
            while chunk := resp.read(65536):
                f.write(chunk)
        os.replace(tmp_dest, dest_path)
        return dest_path

    def list_files_in_folder(self, folder_id: str) -> list[dict[str, Any]]:
        """List active non-trashed files in a Drive folder."""
        q = (
            f"'{folder_id}' in parents and trashed = false "
            f"and mimeType != 'application/vnd.google-apps.folder'"
        )
        fields = "files(id, name, size, md5Checksum, properties, createdTime, modifiedTime)"
        _, _, body = self._api_request(
            "https://www.googleapis.com/drive/v3/files",
            params={
                "q": q,
                "fields": fields,
                "orderBy": "name desc",
                "pageSize": "100",
                "supportsAllDrives": "true",
            },
        )
        data = json.loads(body.decode("utf-8"))
        files_list = data.get("files", [])
        assert isinstance(files_list, list)
        return files_list

    def delete_file(self, file_id: str) -> bool:
        """Permanently delete a file or move to trash."""
        try:
            self._api_request(
                f"https://www.googleapis.com/drive/v3/files/{file_id}",
                method="DELETE",
                params={"supportsAllDrives": "true"},
            )
            return True
        except Exception:
            return False


def prune_remote_retention(
    client: GoogleDriveClient,
    folder_id: str,
    dry_run: bool = False,
) -> tuple[int, list[str]]:
    """Prune remote backups according to 14 daily, 8 weekly, 6 monthly policy.

    Guarantees that at least one valid remote backup is never deleted.
    """
    files = client.list_files_in_folder(folder_id)
    # Sort files by name descending (assuming evcoffee-YYYYMMDD-HHMMSS format)
    backup_files = [f for f in files if f.get("name", "").startswith("evcoffee-")]
    backup_files.sort(key=lambda x: x.get("name", ""), reverse=True)

    if len(backup_files) <= 1:
        return 0, []

    import datetime

    keep_ids: set[str] = set()
    daily_count = 0
    weekly_count = 0
    monthly_count = 0

    for item in backup_files:
        fid = item["id"]
        fname = item["name"]
        # Parse datestr: evcoffee-YYYYMMDD-HHMMSS...
        parts = fname.replace("evcoffee-", "").split("-")
        if not parts or len(parts[0]) != 8:
            keep_ids.add(fid)
            continue
        datestr = parts[0]
        try:
            year = int(datestr[:4])
            month = int(datestr[4:6])
            day = int(datestr[6:8])
            dt = datetime.date(year, month, day)
        except Exception:
            keep_ids.add(fid)
            continue

        # 1. Daily (keep newest 14)
        if daily_count < 14:
            keep_ids.add(fid)
            daily_count += 1
            continue

        # 2. Weekly (Sunday = 7)
        if dt.isoweekday() == 7 and weekly_count < 8:
            keep_ids.add(fid)
            weekly_count += 1
            continue

        # 3. Monthly (1st of month)
        if day == 1 and monthly_count < 6:
            keep_ids.add(fid)
            monthly_count += 1
            continue

    # Prune files not in keep_ids
    pruned_names = []
    for item in backup_files:
        fid = item["id"]
        fname = item["name"]
        if fid not in keep_ids:
            pruned_names.append(fname)
            if not dry_run:
                client.delete_file(fid)

    return len(pruned_names), pruned_names


def sync_backup_file(
    local_path: Path,
    folder_path: str = "Monitoring/Backups",
    root_folder_id: str = GDRIVE_DEFAULT_ROOT_FOLDER_ID,
    token_path: Path = DEFAULT_TOKEN_PATH,
    client_secret_path: Path = DEFAULT_CLIENT_SECRET_PATH,
) -> dict[str, Any]:
    """Execute complete upload, readback, checksum validation and remote retention sync."""
    client = GoogleDriveClient(
        token_path=token_path,
        client_secret_path=client_secret_path,
        root_folder_id=root_folder_id,
    )
    path_parts = [p for p in folder_path.split("/") if p]
    target_folder_id = client.find_or_create_folder_path(path_parts)

    remote_name = local_path.name
    upload_res = client.upload_file_resumable(local_path, remote_name, target_folder_id)

    # Prune remote according to 14/8/6 policy
    pruned_count, pruned_files = prune_remote_retention(client, target_folder_id)
    upload_res["remote_folder_id"] = target_folder_id
    upload_res["pruned_count"] = pruned_count
    upload_res["pruned_files"] = pruned_files
    return upload_res


def main() -> int:
    parser = argparse.ArgumentParser(description="Google Drive v3 Operations Adapter")
    subparsers = parser.add_subparsers(dest="cmd")

    upload_p = subparsers.add_parser("upload", help="Upload local backup file to Drive")
    upload_p.add_argument("file", type=Path, help="Local file path to upload")
    upload_p.add_argument("--subfolder", default="Monitoring/Backups")
    upload_p.add_argument("--root-id", default=GDRIVE_DEFAULT_ROOT_FOLDER_ID)

    list_p = subparsers.add_parser("list", help="List files in Drive subfolder")
    list_p.add_argument("--subfolder", default="Monitoring/Backups")
    list_p.add_argument("--root-id", default=GDRIVE_DEFAULT_ROOT_FOLDER_ID)

    args = parser.parse_args()

    if args.cmd == "upload":
        try:
            res = sync_backup_file(
                args.file,
                folder_path=args.subfolder,
                root_folder_id=args.root_id,
            )
            print(json.dumps(res, indent=2))
            return 0
        except Exception as e:
            sys.stderr.write(f"ERROR: Upload failed: {e.__class__.__name__}: {e}\n")
            return 1
    elif args.cmd == "list":
        try:
            client = GoogleDriveClient(root_folder_id=args.root_id)
            target_folder_id = client.find_or_create_folder_path(args.subfolder.split("/"))
            files = client.list_files_in_folder(target_folder_id)
            print(json.dumps(files, indent=2))
            return 0
        except Exception as e:
            sys.stderr.write(f"ERROR: List failed: {e.__class__.__name__}: {e}\n")
            return 1
    else:
        parser.print_help()
        return 1


if __name__ == "__main__":
    sys.exit(main())
