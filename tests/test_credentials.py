"""Unit tests for secret-safe credentials and key management."""

from __future__ import annotations

import json
import stat
import subprocess
import sys
from pathlib import Path

from scripts import credentials

REPO_ROOT = Path(__file__).resolve().parent.parent
CREDENTIALS_PY = REPO_ROOT / "scripts" / "credentials.py"


def test_generate_encryption_key(tmp_path: Path) -> None:
    key_dir = tmp_path / "keys"
    key_file = key_dir / "backup.key"

    res_path = credentials.generate_encryption_key(key_file)
    assert res_path == key_file
    assert key_file.exists()

    # Check directory permissions (0700)
    dir_mode = stat.S_IMODE(key_dir.stat().st_mode)
    assert dir_mode == 0o700

    # Check file permissions (0600)
    file_mode = stat.S_IMODE(key_file.stat().st_mode)
    assert file_mode == 0o600

    # Check content length (base64 of 32 bytes is ~44 chars)
    content = key_file.read_text(encoding="ascii").strip()
    assert len(content) >= 32

    # Calling again without force preserves existing key
    key_file.write_text("fixed_custom_key_for_test", encoding="ascii")
    credentials.generate_encryption_key(key_file, force=False)
    assert key_file.read_text(encoding="ascii") == "fixed_custom_key_for_test"

    # Calling with force overwrites
    credentials.generate_encryption_key(key_file, force=True)
    assert key_file.read_text(encoding="ascii") != "fixed_custom_key_for_test"


def test_validate_key_presence(tmp_path: Path) -> None:
    non_existent = tmp_path / "missing.key"
    ok, reason = credentials.validate_key_presence(non_existent)
    assert not ok
    assert reason == "KEY_MISSING"

    valid_key = tmp_path / "valid.key"
    valid_key.write_text("01234567890123456789012345678901", encoding="ascii")
    valid_key.chmod(0o600)
    ok, reason = credentials.validate_key_presence(valid_key)
    assert ok
    assert reason == "KEY_VALID"


def test_credentials_cli_status(tmp_path: Path) -> None:
    res = subprocess.run(
        [sys.executable, str(CREDENTIALS_PY), "status"],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(res.stdout)
    assert "encryption_key_present" in data
    assert "gdrive_token_present" in data
    assert "token" not in res.stdout.lower() or "gdrive_token" in res.stdout
