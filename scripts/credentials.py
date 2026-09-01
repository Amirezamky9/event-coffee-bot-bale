#!/usr/bin/env python3
"""Project-scoped key and credential configuration management.

Provides secret-safe helper functions and CLI to initialize, validate,
and read backup encryption keys and Google Drive credentials without logging
or exposing secrets.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import secrets
import stat
import sys
from pathlib import Path

DEFAULT_KEY_DIR = Path("/opt/data/keys")
DEFAULT_KEY_FILE = DEFAULT_KEY_DIR / "backup.key"
DEFAULT_GDRIVE_CREDENTIALS_FILE = Path("/opt/data/google_token.json")
DEFAULT_GDRIVE_CLIENT_SECRET_FILE = Path("/opt/data/google_client_secret.json")


def ensure_secure_dir(path: Path) -> None:
    """Ensure directory exists with mode 0700."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Ensure mode 0700 even if already existed
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)


def generate_encryption_key(key_path: Path = DEFAULT_KEY_FILE, force: bool = False) -> Path:
    """Generate a random 32-byte (256-bit) base64 key in key_path (mode 0600)."""
    if key_path.exists() and not force:
        return key_path
    ensure_secure_dir(key_path.parent)
    key_bytes = secrets.token_bytes(32)
    import base64

    key_b64 = base64.b64encode(key_bytes).decode("ascii")

    # Write atomically with mode 0600
    tmp_file = key_path.with_suffix(f".tmp.{os.getpid()}")
    with open(tmp_file, "w", encoding="ascii") as f:
        f.write(key_b64)
    os.chmod(tmp_file, 0o600)
    os.replace(tmp_file, key_path)
    return key_path


def validate_key_presence(key_path: Path = DEFAULT_KEY_FILE) -> tuple[bool, str]:
    """Check whether encryption key is present, readable, and appropriately secured."""
    if not key_path.exists():
        return False, "KEY_MISSING"
    try:
        st = key_path.stat()
        mode = stat.S_IMODE(st.st_mode)
        # Warn if world or group readable
        if mode & 0o077:
            # Try to fix permission
            try:
                os.chmod(key_path, 0o600)
            except OSError:
                return False, "KEY_PERMISSIONS_INSECURE"
        size = st.st_size
        if size < 16:
            return False, "KEY_TOO_SHORT"
        return True, "KEY_VALID"
    except Exception as e:
        return False, f"KEY_ERROR_{e.__class__.__name__}"


def inspect_credentials_status(
    key_path: Path = DEFAULT_KEY_FILE,
    token_path: Path = DEFAULT_GDRIVE_CREDENTIALS_FILE,
    client_secret_path: Path = DEFAULT_GDRIVE_CLIENT_SECRET_FILE,
) -> dict[str, str | bool]:
    """Check presence and status of keys and credentials without exposing values."""
    key_ok, key_reason = validate_key_presence(key_path)

    has_token = token_path.exists() and token_path.is_file()
    token_valid = False
    if has_token:
        try:
            with open(token_path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and ("token" in data or "refresh_token" in data):
                token_valid = True
        except Exception:
            token_valid = False

    has_client_secret = client_secret_path.exists() and client_secret_path.is_file()
    client_secret_valid = False
    if has_client_secret:
        try:
            with open(client_secret_path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and ("installed" in data or "web" in data):
                client_secret_valid = True
        except Exception:
            client_secret_valid = False

    return {
        "encryption_key_present": key_ok,
        "encryption_key_status": key_reason,
        "gdrive_token_present": has_token,
        "gdrive_token_valid": token_valid,
        "gdrive_client_secret_present": has_client_secret,
        "gdrive_client_secret_valid": client_secret_valid,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Secret-safe credentials manager")
    subparsers = parser.add_subparsers(dest="cmd")

    subparsers.add_parser("status", help="Inspect credentials presence")

    gen_parser = subparsers.add_parser("init-key", help="Generate project backup encryption key")
    gen_parser.add_argument("--key-path", type=Path, default=DEFAULT_KEY_FILE)
    gen_parser.add_argument("--force", action="store_true")

    args = parser.parse_args()

    if args.cmd == "init-key":
        p = generate_encryption_key(args.key_path, force=args.force)
        print(f"Encryption key initialized at {p} (mode 0600)")
        return 0
    elif args.cmd == "status" or not args.cmd:
        st = inspect_credentials_status()
        print(json.dumps(st, indent=2))
        return 0
    else:
        parser.print_help()
        return 1


if __name__ == "__main__":
    sys.exit(main())
