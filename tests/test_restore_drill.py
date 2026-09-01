"""Tests for restore-drill.sh script execution, fail-closed handling, and safety."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_restore_drill_missing_archive(tmp_path: Path) -> None:
    """Verify restore-drill.sh fails cleanly when no backups exist."""
    script = REPO_ROOT / "restore-drill.sh"
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    receipt_file = tmp_path / "restore_drill.json"

    env = os.environ.copy()
    env["BACKUP_DIR"] = str(backup_dir)
    env["DRILL_RECEIPT_FILE"] = str(receipt_file)
    env["DRILL_LOCK_FILE"] = str(tmp_path / "lock.file")

    res = subprocess.run([str(script), "run"], capture_output=True, text=True, env=env)
    assert res.returncode != 0
    assert "No backup archive found" in res.stderr

    # Check receipt
    assert receipt_file.is_file()
    with open(receipt_file) as f:
        data = json.load(f)
    assert data["status"] == "RESTORE_DRILL_FAILED"


def test_restore_drill_blocked_by_missing_encryption_key(tmp_path: Path) -> None:
    """Verify restore-drill.sh fails closed when dump is encrypted and key is missing."""
    script = REPO_ROOT / "restore-drill.sh"
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    receipt_file = tmp_path / "restore_drill.json"

    # Create dummy encrypted backup
    enc_dump = backup_dir / "evcoffee-20260901-040000.dump.enc"
    enc_dump.write_bytes(b"dummy_encrypted_data")

    env = os.environ.copy()
    env["BACKUP_DIR"] = str(backup_dir)
    env["DRILL_RECEIPT_FILE"] = str(receipt_file)
    env["DRILL_LOCK_FILE"] = str(tmp_path / "lock.file")
    env["BACKUP_KEY_FILE"] = str(tmp_path / "non_existent.key")
    env.pop("BACKUP_ENCRYPTION_KEY", None)

    res = subprocess.run([str(script), "run"], capture_output=True, text=True, env=env)
    assert res.returncode != 0
    assert "RESTORE_DRILL_BLOCKED_ENCRYPTION_KEY" in res.stderr

    # Check receipt
    assert receipt_file.is_file()
    with open(receipt_file) as f:
        data = json.load(f)
    assert data["status"] == "RESTORE_DRILL_BLOCKED_ENCRYPTION_KEY"


def test_restore_drill_fails_on_pg_restore_failure(tmp_path: Path) -> None:
    """Finding 1: restore-drill must fail and record failure if pg_restore fails."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    # Mock docker where container runs ok, pg_isready ok, but pg_restore fails with code 1
    mock_docker.write_text(
        """#!/usr/bin/env bash
if [ "$1" = "run" ] && [[ "$*" == *"pg_restore --list"* ]]; then
    echo "1; 1234 5678 TABLE DATA public users event"
    exit 0
fi
if [ "$1" = "run" ]; then
    echo "mock_container_id_123"
    exit 0
fi
if [ "$1" = "network" ] || [ "$1" = "volume" ] || [ "$1" = "rm" ]; then
    exit 0
fi
if [ "$1" = "exec" ]; then
    if [[ "$*" == *"pg_isready"* ]]; then
        exit 0
    fi
    if [[ "$*" == *"pg_restore"* ]]; then
        echo "pg_restore: error: corrupt data stream in restore" >&2
        exit 1
    fi
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    raw_dump = backup_dir / "evcoffee-20260901-040000.dump"
    raw_dump.write_bytes(b"PGDMP valid mock header")

    receipt_file = tmp_path / "restore_drill.json"

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["DRILL_RECEIPT_FILE"] = str(receipt_file)
    env["DRILL_LOCK_FILE"] = str(tmp_path / "lock.file")

    res = subprocess.run(
        [str(REPO_ROOT / "restore-drill.sh"), "run"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert res.returncode != 0
    assert "RESTORE_DRILL_FAILED" in res.stderr or "RESTORE_DRILL_FAILED" in res.stdout

    assert receipt_file.is_file()
    with open(receipt_file) as f:
        data = json.load(f)
    assert data["status"] == "RESTORE_DRILL_FAILED"
    assert data["verification_scope"]["schema_and_query_smoke_passed"] is False


def test_restore_drill_sha256_manifest_verification_and_mismatch(tmp_path: Path) -> None:
    """Finding 2: restore-drill must verify SHA256 against manifest if present; fail on mismatch."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    raw_dump = backup_dir / "evcoffee-20260901-040000.dump"
    raw_dump.write_bytes(b"actual backup contents")

    manifest_file = backup_dir / "evcoffee-20260901-040000.manifest.json"
    manifest_data = {
        "utc_timestamp": "2026-09-01T04:00:00Z",
        "sha256": "wrong_expected_sha256_hash_value_that_does_not_match",
        "local_status": "BACKUP_VALIDATED_LOCAL",
        "encryption_status": "ENCRYPTION_KEY_BLOCKED",
        "off_host_status": "OFF_HOST_BACKUP_BLOCKED_CREDENTIAL",
        "retention_status": "RETENTION_NO_PRUNE_NEEDED",
    }
    manifest_file.write_text(json.dumps(manifest_data), encoding="utf-8")
    receipt_file = tmp_path / "restore_drill.json"

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["DRILL_RECEIPT_FILE"] = str(receipt_file)
    env["DRILL_LOCK_FILE"] = str(tmp_path / "lock.file")

    res = subprocess.run(
        [str(REPO_ROOT / "restore-drill.sh"), "run"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert res.returncode != 0
    err_low = res.stderr.lower()
    assert "checksum" in err_low or "sha256" in err_low or "mismatch" in err_low

    assert receipt_file.is_file()
    with open(receipt_file) as f:
        data = json.load(f)
    assert data["status"] == "RESTORE_DRILL_FAILED"


def test_restore_drill_encrypted_sha256_verified_before_decrypt(tmp_path: Path) -> None:
    """Finding 2: For encrypted backup, verify sha256_enc against manifest before decrypting."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    enc_dump = backup_dir / "evcoffee-20260901-040000.dump.enc"
    enc_dump.write_bytes(b"tampered encrypted backup contents")

    manifest_file = backup_dir / "evcoffee-20260901-040000.manifest.json"
    manifest_data = {
        "utc_timestamp": "2026-09-01T04:00:00Z",
        "sha256_enc": "correct_original_sha256_enc_hash_that_fails",
        "local_status": "BACKUP_VALIDATED_LOCAL",
        "encryption_status": "ENCRYPTION_SUCCESS",
        "off_host_status": "OFF_HOST_BACKUP_BLOCKED_CREDENTIAL",
        "retention_status": "RETENTION_NO_PRUNE_NEEDED",
    }
    manifest_file.write_text(json.dumps(manifest_data), encoding="utf-8")
    receipt_file = tmp_path / "restore_drill.json"

    key_file = tmp_path / "backup.key"
    key_file.write_text("secretkey1234567890123456789012!", encoding="utf-8")
    key_file.chmod(stat.S_IRUSR | stat.S_IWUSR)

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["BACKUP_KEY_FILE"] = str(key_file)
    env["DRILL_RECEIPT_FILE"] = str(receipt_file)
    env["DRILL_LOCK_FILE"] = str(tmp_path / "lock.file")

    res = subprocess.run(
        [str(REPO_ROOT / "restore-drill.sh"), "run"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert res.returncode != 0
    err_low = res.stderr.lower()
    assert "checksum" in err_low or "sha256" in err_low

    assert receipt_file.is_file()
    with open(receipt_file) as f:
        data = json.load(f)
    assert data["status"] == "RESTORE_DRILL_FAILED"


def test_restore_drill_no_password_in_docker_argv(tmp_path: Path) -> None:
    """Finding 3: Do not put DB password literal in docker run/exec argv. Use mode-600 env file."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    argv_log = tmp_path / "docker_argv.log"

    mock_docker.write_text(
        f"""#!/usr/bin/env bash
echo "$@" >> "{argv_log}"
if [ "$1" = "run" ] && [[ "$*" == *"pg_restore --list"* ]]; then
    echo "1; 1234 5678 TABLE DATA public users event"
    exit 0
fi
if [ "$1" = "run" ]; then
    echo "mock_container_id_123"
    exit 0
fi
if [ "$1" = "network" ] || [ "$1" = "volume" ] || [ "$1" = "rm" ]; then
    exit 0
fi
if [ "$1" = "exec" ]; then
    if [[ "$*" == *"pg_isready"* ]]; then
        exit 0
    fi
    if [[ "$*" == *"pg_restore"* ]]; then
        exit 0
    fi
    if [[ "$*" == *"information_schema.tables"* ]]; then
        echo "3"
        exit 0
    fi
    if [[ "$*" == *"table_constraints"* ]] || [[ "$*" == *"pg_indexes"* ]]; then
        echo "5"
        exit 0
    fi
    if [[ "$*" == *"SELECT 1"* ]]; then
        echo "1"
        exit 0
    fi
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    raw_dump = backup_dir / "evcoffee-20260901-040000.dump"
    raw_dump.write_bytes(b"PGDMP valid mock header")

    receipt_file = tmp_path / "restore_drill.json"

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["DRILL_RECEIPT_FILE"] = str(receipt_file)
    env["DRILL_LOCK_FILE"] = str(tmp_path / "lock.file")

    res = subprocess.run(
        [str(REPO_ROOT / "restore-drill.sh"), "run"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert res.returncode == 0, f"drill failed: stdout={res.stdout} stderr={res.stderr}"

    assert argv_log.exists()
    logged_argv = argv_log.read_text(encoding="utf-8")
    assert "POSTGRES_PASSWORD=" not in logged_argv
    assert "PGPASSWORD=" not in logged_argv
    assert "drill_password" not in logged_argv


def test_restore_drill_receipt_write_failure_fails_drill(tmp_path: Path) -> None:
    """Finding 4: If receipt cannot be written, drill must fail and not claim PASSED."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text(
        """#!/usr/bin/env bash
if [ "$1" = "run" ] && [[ "$*" == *"pg_restore --list"* ]]; then
    echo "1; 1234 5678 TABLE DATA public users event"
    exit 0
fi
if [ "$1" = "run" ]; then
    echo "mock_container_id_123"
    exit 0
fi
if [ "$1" = "network" ] || [ "$1" = "volume" ] || [ "$1" = "rm" ]; then
    exit 0
fi
if [ "$1" = "exec" ]; then
    if [[ "$*" == *"pg_isready"* ]]; then exit 0; fi
    if [[ "$*" == *"pg_restore"* ]]; then exit 0; fi
    if [[ "$*" == *"information_schema.tables"* ]]; then echo "3"; exit 0; fi
    if [[ "$*" == *"table_constraints"* ]] || [[ "$*" == *"pg_indexes"* ]]; then
        echo "5"
        exit 0
    fi
    if [[ "$*" == *"SELECT 1"* ]]; then echo "1"; exit 0; fi
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    raw_dump = backup_dir / "evcoffee-20260901-040000.dump"
    raw_dump.write_bytes(b"PGDMP valid mock header")

    # Point receipt to a directory that cannot be created or written (e.g. file collision)
    bad_receipt_parent = tmp_path / "blocked_file"
    bad_receipt_parent.write_text("not a directory")
    receipt_file = bad_receipt_parent / "sub" / "restore_drill.json"

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["DRILL_RECEIPT_FILE"] = str(receipt_file)
    env["DRILL_LOCK_FILE"] = str(tmp_path / "lock.file")

    res = subprocess.run(
        [str(REPO_ROOT / "restore-drill.sh"), "run"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert res.returncode != 0
    err_low = (res.stderr + res.stdout).lower()
    assert "receipt" in err_low or "error" in err_low


def test_restore_drill_schema_verification_depth(tmp_path: Path) -> None:
    """Finding 7: Schema check must verify table count, constraint/index count, and SELECT 1."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    # When constraints/indexes query returns 0 (missing schema integrity), drill must fail
    mock_docker.write_text(
        """#!/usr/bin/env bash
if [ "$1" = "run" ] && [[ "$*" == *"pg_restore --list"* ]]; then
    echo "1; 1234 5678 TABLE DATA public users event"
    exit 0
fi
if [ "$1" = "run" ]; then
    echo "mock_container_id_123"
    exit 0
fi
if [ "$1" = "network" ] || [ "$1" = "volume" ] || [ "$1" = "rm" ]; then
    exit 0
fi
if [ "$1" = "exec" ]; then
    if [[ "$*" == *"pg_isready"* ]]; then exit 0; fi
    if [[ "$*" == *"pg_restore"* ]]; then exit 0; fi
    if [[ "$*" == *"information_schema.tables"* ]]; then
        echo "3"
        exit 0
    fi
    if [[ "$*" == *"table_constraints"* ]] || [[ "$*" == *"pg_indexes"* ]]; then
        # Return 0 constraints/indexes -> fail schema check
        echo "0"
        exit 0
    fi
    if [[ "$*" == *"SELECT 1"* ]]; then echo "1"; exit 0; fi
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    raw_dump = backup_dir / "evcoffee-20260901-040000.dump"
    raw_dump.write_bytes(b"PGDMP valid mock header")
    receipt_file = tmp_path / "restore_drill.json"

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["DRILL_RECEIPT_FILE"] = str(receipt_file)
    env["DRILL_LOCK_FILE"] = str(tmp_path / "lock.file")

    res = subprocess.run(
        [str(REPO_ROOT / "restore-drill.sh"), "run"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert res.returncode != 0
    assert "RESTORE_DRILL_FAILED" in res.stderr or "RESTORE_DRILL_FAILED" in res.stdout

    assert receipt_file.is_file()
    with open(receipt_file) as f:
        data = json.load(f)
    assert data["status"] == "RESTORE_DRILL_FAILED"
    assert data["verification_scope"]["schema_and_query_smoke_passed"] is False


def test_restore_drill_remote_download_fallback(tmp_path: Path) -> None:
    """When RESTORE_DRILL_FROM_REMOTE=1 and remote is unavailable, fall back to local."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text(
        """#!/usr/bin/env bash
if [ "$1" = "run" ] && [[ "$*" == *"pg_restore --list"* ]]; then
    echo "1; 1234 5678 TABLE DATA public users event"
    exit 0
fi
if [ "$1" = "run" ]; then
    echo "mock_container_id_123"
    exit 0
fi
if [ "$1" = "network" ] || [ "$1" = "volume" ] || [ "$1" = "rm" ]; then
    exit 0
fi
if [ "$1" = "exec" ]; then
    if [[ "$*" == *"pg_isready"* ]]; then exit 0; fi
    if [[ "$*" == *"pg_restore"* ]]; then exit 0; fi
    if [[ "$*" == *"information_schema.tables"* ]]; then echo "3"; exit 0; fi
    if [[ "$*" == *"table_constraints"* ]] || [[ "$*" == *"pg_indexes"* ]]; then
        echo "5"; exit 0;
    fi
    if [[ "$*" == *"SELECT 1"* ]]; then echo "1"; exit 0; fi
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    raw_dump = backup_dir / "evcoffee-20260901-040000.dump"
    raw_dump.write_bytes(b"PGDMP valid mock header")

    receipt_file = tmp_path / "restore_drill.json"

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["DRILL_RECEIPT_FILE"] = str(receipt_file)
    env["DRILL_LOCK_FILE"] = str(tmp_path / "lock.file")
    env["RESTORE_DRILL_FROM_REMOTE"] = "1"
    env["GDRIVE_TOKEN_FILE"] = str(tmp_path / "nonexistent_token.json")

    res = subprocess.run(
        [str(REPO_ROOT / "restore-drill.sh"), "run"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert res.returncode == 0
    assert (
        "Notice: Remote download failed or no remote backups found; checking local backups"
        in res.stdout
    )
    assert "RESTORE_DRILL_PASSED" in res.stdout
