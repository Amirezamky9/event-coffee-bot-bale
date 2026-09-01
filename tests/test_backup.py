"""Tests for Increment 3: Hardened Daily Backup, Verification & Retention Engine."""

from __future__ import annotations

import fcntl
import json
import os
import stat
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKUP_SH = REPO_ROOT / "backup.sh"


def test_backup_sh_syntax():
    """Ensure backup.sh passes bash syntax check."""
    assert BACKUP_SH.exists()
    res = subprocess.run(["bash", "-n", str(BACKUP_SH)], capture_output=True, text=True)
    assert res.returncode == 0, f"bash -n failed: {res.stderr}"


def test_backup_lock_contention(tmp_path):
    """When a lock is already held on the lock file, backup.sh dump should fail fast."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    mock_docker.chmod(0o755)

    lock_file = tmp_path / "backup.lock"
    with open(lock_file, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)

        env = os.environ.copy()
        env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
        env["DOCKER"] = str(mock_docker)
        env["BACKUP_LOCK_FILE"] = str(lock_file)
        env["BACKUP_DIR"] = str(tmp_path / "backups")
        env["POSTGRES_PASSWORD"] = "test_pg_password"

        res = subprocess.run(
            ["bash", str(BACKUP_SH), "dump"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
        )
    assert res.returncode != 0
    assert "lock" in res.stderr.lower() or "lock" in res.stdout.lower()


def test_backup_disk_preflight_failure_mb(tmp_path):
    """If free disk space (MB) is below required threshold, abort dump before pg_dump."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    mock_docker.chmod(0o755)

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(tmp_path / "backups")
    env["BACKUP_MIN_DISK_MB"] = "999999999"
    env["POSTGRES_PASSWORD"] = "test_pg_password"

    res = subprocess.run(
        ["bash", str(BACKUP_SH), "dump"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert "disk" in res.stderr.lower() or "disk" in res.stdout.lower()
    assert "BACKUP_FAILED_DISK" in res.stdout or "BACKUP_FAILED_DISK" in res.stderr


def test_backup_disk_preflight_failure_percent(tmp_path):
    """If free disk percentage is below required threshold, abort dump."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    mock_docker.chmod(0o755)

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(tmp_path / "backups")
    env["BACKUP_MIN_DISK_PERCENT"] = "100"  # impossible to have 100% free
    env["POSTGRES_PASSWORD"] = "test_pg_password"

    res = subprocess.run(
        ["bash", str(BACKUP_SH), "dump"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert "BACKUP_FAILED_DISK" in res.stdout or "BACKUP_FAILED_DISK" in res.stderr


def test_backup_dump_validation_corrupted_archive(tmp_path):
    """If pg_restore --list fails, temp file is cleaned up and no final backup created."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text(
        """#!/usr/bin/env bash
if [ "$1" = "container" ] && [ "$2" = "inspect" ]; then
    exit 0
fi
if [ "$1" = "exec" ]; then
    if [[ "$*" == *"pg_dump"* ]]; then
        echo "corrupt postgres dump header data"
        exit 0
    fi
    if [[ "$*" == *"pg_restore"* ]]; then
        echo "pg_restore: error: input file does not appear to be a valid archive" >&2
        exit 1
    fi
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["POSTGRES_PASSWORD"] = "test_pg_password"

    res = subprocess.run(
        ["bash", str(BACKUP_SH), "dump"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert "BACKUP_CORRUPTED" in res.stdout or "corrupt" in res.stderr.lower()
    dumps = list(backup_dir.glob("*.dump"))
    assert len(dumps) == 0
    tmps = list(backup_dir.glob("*.tmp*")) + list(backup_dir.glob(".*tmp*"))
    assert len(tmps) == 0


def test_backup_dump_zero_byte_fails(tmp_path):
    """If pg_dump produces a 0-byte file, fail immediately."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text(
        """#!/usr/bin/env bash
if [ "$1" = "container" ] && [ "$2" = "inspect" ]; then
    exit 0
fi
if [ "$1" = "exec" ] && [[ "$*" == *"pg_dump"* ]]; then
    exit 0
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["POSTGRES_PASSWORD"] = "test_pg_password"

    res = subprocess.run(
        ["bash", str(BACKUP_SH), "dump"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert len(list(backup_dir.glob("*.dump"))) == 0


def test_backup_dump_missing_encryption_key_retains_plaintext(tmp_path):
    """If no encryption key, retain validated plaintext dump as only copy, and block off-host."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text(
        """#!/usr/bin/env bash
if [ "$1" = "container" ] && [ "$2" = "inspect" ]; then
    exit 0
fi
if [ "$1" = "exec" ]; then
    if [[ "$*" == *"pg_dump"* ]]; then
        echo "PGDMP valid mock header"
        exit 0
    fi
    if [[ "$*" == *"pg_restore"* ]]; then
        echo "1; 1234 5678 TABLE DATA public users event"
        exit 0
    fi
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["BACKUP_KEY_FILE"] = str(tmp_path / "nonexistent.key")
    env["POSTGRES_PASSWORD"] = "test_pg_password"
    env.pop("BACKUP_ENCRYPTION_KEY", None)
    env.pop("GDRIVE_ACCESS_TOKEN", None)

    res = subprocess.run(
        ["bash", str(BACKUP_SH), "dump"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"dump failed: stdout={res.stdout} stderr={res.stderr}"
    assert "BACKUP_VALIDATED_LOCAL" in res.stdout
    assert "ENCRYPTION_KEY_BLOCKED" in res.stdout
    assert "OFF_HOST_BACKUP_BLOCKED_CREDENTIAL" in res.stdout

    # Plaintext dump must be retained since it's the only valid copy
    dumps = list(backup_dir.glob("evcoffee-*.dump"))
    assert len(dumps) == 1
    assert len(list(backup_dir.glob("*.enc"))) == 0

    manifests = list(backup_dir.glob("evcoffee-*.manifest.json"))
    assert len(manifests) == 1
    manifest_data = json.loads(manifests[0].read_text(encoding="utf-8"))
    assert manifest_data["local_status"] == "BACKUP_VALIDATED_LOCAL"
    assert manifest_data["encryption_status"] == "ENCRYPTION_KEY_BLOCKED"
    assert manifest_data["off_host_status"] == "OFF_HOST_BACKUP_BLOCKED_CREDENTIAL"
    assert manifest_data["retention_status"] == "RETENTION_DEFERRED_OFF_HOST_BLOCKED"
    assert "sha256" in manifest_data
    assert "bytes" in manifest_data
    assert "utc_timestamp" in manifest_data
    assert "bot_image_digest" in manifest_data
    assert "db_image_digest" in manifest_data

    assert manifest_data["artifacts_inventory"]["runbook_reference"] == (
        "docs/operations/EXTERNAL-MONITOR-CONTRACT.md"
    )
    assert (REPO_ROOT / manifest_data["artifacts_inventory"]["runbook_reference"]).is_file()

    manifest_str = json.dumps(manifest_data)
    assert "password" not in manifest_str.lower()
    assert "token" not in manifest_str.lower()
    assert "event_dev_pw" not in manifest_str


def test_backup_offhost_fails_closed_even_with_token_string(tmp_path):
    """A token string alone must fail closed to OFF_HOST_BACKUP_BLOCKED_CREDENTIAL."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text(
        """#!/usr/bin/env bash
if [ "$1" = "container" ] && [ "$2" = "inspect" ]; then
    exit 0
fi
if [ "$1" = "exec" ]; then
    if [[ "$*" == *"pg_dump"* ]]; then
        echo "PGDMP valid mock header"
        exit 0
    fi
    if [[ "$*" == *"pg_restore"* ]]; then
        echo "1; 1234 5678 TABLE DATA public users event"
        exit 0
    fi
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    key_file = tmp_path / "backup.key"
    key_file.write_text("secretkey1234567890123456789012!", encoding="utf-8")
    key_file.chmod(stat.S_IRUSR | stat.S_IWUSR)

    backup_dir = tmp_path / "backups"
    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["BACKUP_KEY_FILE"] = str(key_file)
    env["GDRIVE_ACCESS_TOKEN"] = "ya29.mock_token_that_is_unverified"
    env["POSTGRES_PASSWORD"] = "test_pg_password"

    res = subprocess.run(
        ["bash", str(BACKUP_SH), "dump"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    assert "OFF_HOST_BACKUP_BLOCKED_CREDENTIAL" in res.stdout
    assert "OFF_HOST_SYNCED" not in res.stdout

    manifests = list(backup_dir.glob("evcoffee-*.manifest.json"))
    assert len(manifests) == 1
    manifest_data = json.loads(manifests[0].read_text(encoding="utf-8"))
    assert manifest_data["off_host_status"] == "OFF_HOST_BACKUP_BLOCKED_CREDENTIAL"


def test_backup_dump_with_encryption_and_plaintext_cleanup(tmp_path):
    """When encryption key provided, produce .dump.enc, validate it, and remove plaintext dump."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text(
        """#!/usr/bin/env bash
if [ "$1" = "container" ] && [ "$2" = "inspect" ]; then
    exit 0
fi
if [ "$1" = "exec" ]; then
    if [[ "$*" == *"pg_dump"* ]]; then
        echo "PGDMP valid mock header content with some data"
        exit 0
    fi
    if [[ "$*" == *"pg_restore"* ]]; then
        echo "1; 1234 5678 TABLE DATA public users event"
        exit 0
    fi
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    key_file = tmp_path / "backup.key"
    key_file.write_text("test-secret-encryption-key-32-chars-long!", encoding="utf-8")
    key_file.chmod(stat.S_IRUSR | stat.S_IWUSR)

    backup_dir = tmp_path / "backups"
    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["BACKUP_KEY_FILE"] = str(key_file)
    env["POSTGRES_PASSWORD"] = "test_pg_password"

    res = subprocess.run(
        ["bash", str(BACKUP_SH), "dump"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"dump failed: stdout={res.stdout} stderr={res.stderr}"
    assert "BACKUP_VALIDATED_LOCAL" in res.stdout
    assert "ENCRYPTION_SUCCESS" in res.stdout

    enc_dumps = list(backup_dir.glob("evcoffee-*.dump.enc"))
    assert len(enc_dumps) == 1
    # Plaintext dump should be removed by default after validated encryption
    raw_dumps = list(backup_dir.glob("evcoffee-*.dump"))
    assert len(raw_dumps) == 0

    manifests = list(backup_dir.glob("evcoffee-*.manifest.json"))
    assert len(manifests) == 1
    manifest_data = json.loads(manifests[0].read_text(encoding="utf-8"))
    assert manifest_data["encryption_status"] == "ENCRYPTION_SUCCESS"
    assert "sha256_enc" in manifest_data
    assert "bytes_enc" in manifest_data
    assert manifest_data["bytes_enc"] > 0
    assert "test-secret-encryption-key" not in json.dumps(manifest_data)


def test_backup_validate_unencrypted_and_encrypted(tmp_path):
    """Validate subcommand handles both unencrypted and encrypted archives correctly."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text(
        """#!/usr/bin/env bash
if [ "$1" = "exec" ] && [[ "$*" == *"pg_restore"* ]]; then
    echo "1; 1234 5678 TABLE DATA public users event"
    echo "2; 1234 5679 TABLE DATA public orders event"
    exit 0
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    raw_file = backup_dir / "evcoffee-20260901-010000.dump"
    raw_file.write_text("PGDMP raw data", encoding="utf-8")

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["POSTGRES_PASSWORD"] = "test_pg_password"

    res_raw = subprocess.run(
        ["bash", str(BACKUP_SH), "validate"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_raw.returncode == 0
    assert "BACKUP_VALIDATED_LOCAL" in res_raw.stdout

    # Now create an encrypted dump
    key_file = tmp_path / "backup.key"
    key_file.write_text("securekey123456789012345678901234", encoding="utf-8")
    key_file.chmod(stat.S_IRUSR | stat.S_IWUSR)

    enc_file = backup_dir / "evcoffee-20260901-020000.dump.enc"
    subprocess.run(
        [
            "openssl",
            "enc",
            "-aes-256-cbc",
            "-pbkdf2",
            "-salt",
            "-in",
            str(raw_file),
            "-out",
            str(enc_file),
            "-pass",
            f"file:{key_file}",
        ],
        check=True,
    )
    raw_file.unlink()

    env["BACKUP_KEY_FILE"] = str(key_file)
    res_enc = subprocess.run(
        ["bash", str(BACKUP_SH), "validate"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_enc.returncode == 0
    assert "BACKUP_VALIDATED_LOCAL" in res_enc.stdout


def test_backup_validate_fails_without_pipe_masking(tmp_path):
    """When pg_restore fails, validate subcommand must return non-zero (no pipe masking)."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text(
        """#!/usr/bin/env bash
if [ "$1" = "exec" ] && [[ "$*" == *"pg_restore"* ]]; then
    echo "pg_restore: error: corrupt header" >&2
    exit 1
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    raw_file = backup_dir / "evcoffee-20260901-010000.dump"
    raw_file.write_text("corrupt data", encoding="utf-8")

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["POSTGRES_PASSWORD"] = "test_pg_password"

    res = subprocess.run(
        ["bash", str(BACKUP_SH), "validate"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert "BACKUP_CORRUPTED" in res.stdout or "corrupt" in res.stderr.lower()


def test_backup_retention_prune_blocked_when_offhost_unsynced(tmp_path):
    """Pruning must be deferred when off-host is not synced; FORCE_PRUNE cannot bypass."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()

    now = datetime(2026, 9, 1, 3, 0, 0, tzinfo=UTC)
    for days_ago in range(20):
        dt = now - timedelta(days=days_ago)
        ts_str = dt.strftime("%Y%m%d-%H%M%S")
        f = backup_dir / f"evcoffee-{ts_str}.dump"
        f.write_text(f"dummy dump data for {ts_str}", encoding="utf-8")

    env = os.environ.copy()
    env["BACKUP_DIR"] = str(backup_dir)
    env["FORCE_PRUNE"] = "1"  # Production cannot bypass
    env["POSTGRES_PASSWORD"] = "test_pg_password"

    res = subprocess.run(
        ["bash", str(BACKUP_SH), "prune"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    assert "RETENTION_DEFERRED_OFF_HOST_BLOCKED" in res.stdout
    # All 20 files must be preserved because off-host is not synced
    assert len(list(backup_dir.glob("evcoffee-*.dump"))) == 20


def test_backup_retention_policy_classification_and_prune(tmp_path):
    """Test 14 daily, 8 weekly, 6 monthly retention policy math with test gate."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()

    now = datetime(2026, 9, 1, 3, 0, 0, tzinfo=UTC)
    for days_ago in range(40):
        dt = now - timedelta(days=days_ago)
        ts_str = dt.strftime("%Y%m%d-%H%M%S")
        f = backup_dir / f"evcoffee-{ts_str}.dump"
        f.write_text(f"dummy dump data for {ts_str}", encoding="utf-8")

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["TEST_ONLY_ALLOW_UNSYNCED_PRUNE"] = "1"
    env["POSTGRES_PASSWORD"] = "test_pg_password"

    res = subprocess.run(
        ["bash", str(BACKUP_SH), "prune"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"prune failed: stdout={res.stdout} stderr={res.stderr}"

    remaining_files = list(backup_dir.glob("evcoffee-*.dump"))
    assert len(remaining_files) > 0
    assert 14 <= len(remaining_files) < 40


def test_backup_never_prunes_last_remaining_backup(tmp_path):
    """Even in test prune mode, never delete if <= 1 valid backup exists."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    single_file = backup_dir / "evcoffee-20260101-030000.dump"
    single_file.write_text("sole remaining backup", encoding="utf-8")

    env = os.environ.copy()
    env["BACKUP_DIR"] = str(backup_dir)
    env["TEST_ONLY_ALLOW_UNSYNCED_PRUNE"] = "1"
    env["POSTGRES_PASSWORD"] = "test_pg_password"

    res = subprocess.run(
        ["bash", str(BACKUP_SH), "prune"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    assert single_file.exists()


def test_backup_status_and_list_commands(tmp_path):
    """backup.sh status and backup.sh list provide deterministic read-only summary."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()

    f = backup_dir / "evcoffee-20260901-030000.dump"
    f.write_text("dummy", encoding="utf-8")
    m = backup_dir / "evcoffee-20260901-030000.manifest.json"
    m.write_text(
        json.dumps(
            {
                "local_status": "BACKUP_VALIDATED_LOCAL",
                "encryption_status": "ENCRYPTION_KEY_BLOCKED",
                "off_host_status": "OFF_HOST_BACKUP_BLOCKED_CREDENTIAL",
                "sha256": "fake",
                "bytes": 5,
            }
        ),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["BACKUP_DIR"] = str(backup_dir)
    env["POSTGRES_PASSWORD"] = "test_pg_password"

    res_list = subprocess.run(
        ["bash", str(BACKUP_SH), "list"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_list.returncode == 0
    assert "evcoffee-20260901-030000.dump" in res_list.stdout

    res_status = subprocess.run(
        ["bash", str(BACKUP_SH), "status"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_status.returncode == 0
    assert "BACKUP_VALIDATED_LOCAL" in res_status.stdout


def test_backup_pgpassword_not_in_docker_exec_argv(tmp_path):
    """Ensure backup.sh does not pass PGPASSWORD via docker exec process arguments."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    argv_log = tmp_path / "docker_argv.log"

    mock_docker.write_text(
        f"""#!/usr/bin/env bash
echo "$@" >> "{argv_log}"
if [ "$1" = "container" ] && [ "$2" = "inspect" ]; then
    exit 0
fi
if [ "$1" = "exec" ]; then
    if [[ "$*" == *"pg_dump"* ]]; then
        echo "PGDMP valid mock header"
        exit 0
    fi
    if [[ "$*" == *"pg_restore"* ]]; then
        echo "1; 1234 5678 TABLE DATA public users event"
        exit 0
    fi
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    secret_pw = "SUPER_SECRET_PGPASSWORD_BACKUP_NO_ARGV"
    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["POSTGRES_PASSWORD"] = secret_pw

    res = subprocess.run(
        ["bash", str(BACKUP_SH), "dump"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"dump failed: stdout={res.stdout} stderr={res.stderr}"
    assert argv_log.exists()
    logged_argv = argv_log.read_text()
    assert secret_pw not in logged_argv, f"Password found in docker argv: {logged_argv}"


def test_backup_manifest_git_ignored():
    """Verify that backup manifest files are ignored by git."""
    res = subprocess.run(
        ["git", "check-ignore", "-q", "backups/evcoffee-20260901-000000.manifest.json"],
        cwd=str(REPO_ROOT),
        capture_output=True,
    )
    assert res.returncode == 0, "backups/*.manifest.json should be ignored by git"


def test_backup_and_manifest_file_permissions(tmp_path):
    """Verify that created backup dumps, encrypted archives, and manifests are mode 0600."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text(
        """#!/usr/bin/env bash
if [ "$1" = "container" ] && [ "$2" = "inspect" ]; then
    exit 0
fi
if [ "$1" = "exec" ]; then
    if [[ "$*" == *"pg_dump"* ]]; then
        echo "PGDMP valid mock header"
        exit 0
    fi
    if [[ "$*" == *"pg_restore"* ]]; then
        echo "1; 1234 5678 TABLE DATA public users event"
        exit 0
    fi
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    backup_dir = tmp_path / "backups"
    key_file = tmp_path / "backup.key"
    key_file.write_text("c29tZXJhbmRvbWtleWZvcmVuY3J5cHRpb25wdXJwb3NlczEyMw==\n", encoding="utf-8")
    key_file.chmod(0o600)

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["BACKUP_DIR"] = str(backup_dir)
    env["BACKUP_KEY_FILE"] = str(key_file)
    env["POSTGRES_PASSWORD"] = "test_pg_password"

    res = subprocess.run(
        ["bash", str(BACKUP_SH), "dump"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"dump failed: {res.stderr}"
    enc_files = list(backup_dir.glob("*.dump.enc"))
    assert len(enc_files) == 1
    import stat

    assert stat.S_IMODE(enc_files[0].stat().st_mode) == 0o600

    manifest_files = list(backup_dir.glob("*.manifest.json"))
    assert len(manifest_files) == 1
    assert stat.S_IMODE(manifest_files[0].stat().st_mode) == 0o600
