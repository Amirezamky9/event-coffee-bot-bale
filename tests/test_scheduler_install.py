"""Tests for scheduler installation, uninstallation, preflight, status, and systemd units."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_SH = REPO_ROOT / "install-operations.sh"
UNINSTALL_SH = REPO_ROOT / "uninstall-operations.sh"
STATUS_SH = REPO_ROOT / "operations-status.sh"
SYSTEMD_DIR = REPO_ROOT / "systemd"


def test_systemd_templates_exist_and_valid() -> None:
    """Verify systemd template unit files exist and contain required directives."""
    expected_units = [
        "evcoffee-watchdog.service",
        "evcoffee-watchdog.timer",
        "evcoffee-backup.service",
        "evcoffee-backup.timer",
        "evcoffee-restore-drill.service",
        "evcoffee-restore-drill.timer",
    ]
    for unit in expected_units:
        unit_file = SYSTEMD_DIR / unit
        assert unit_file.is_file(), f"Missing systemd unit: {unit}"
        content = unit_file.read_text(encoding="utf-8")
        assert "[Unit]" in content
        if unit.endswith(".timer"):
            assert "[Timer]" in content
            timer_triggers = ("OnCalendar=", "OnUnitActiveSec=", "OnBootSec=")
            assert any(trig in content for trig in timer_triggers)
        elif unit.endswith(".service"):
            assert "[Service]" in content
            assert "ExecStart=" in content


def test_preflight_checks_fail_closed_on_missing_prerequisites(tmp_path: Path) -> None:
    """Preflight must fail closed if docker is missing or project directory is invalid."""
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    bash_path = shutil.which("bash") or "/bin/bash"
    (mock_bin / "bash").symlink_to(bash_path)

    env = {"PATH": f"{mock_bin}:/usr/bin:/bin", "HOME": str(tmp_path)}

    res = subprocess.run(
        [bash_path, str(INSTALL_SH), "preflight"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    err_lower = res.stderr.lower()
    assert "docker" in err_lower or "fail" in err_lower or "missing" in err_lower


def test_dry_run_systemd_and_cron(tmp_path: Path) -> None:
    """Dry run should display target plan without mutating anything."""
    res_systemd = subprocess.run(
        ["bash", str(INSTALL_SH), "dry-run", "--mode", "systemd"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert res_systemd.returncode == 0
    assert "evcoffee-watchdog.service" in res_systemd.stdout
    assert "SCHEDULER_INSTALL_PENDING" in res_systemd.stdout

    res_cron = subprocess.run(
        ["bash", str(INSTALL_SH), "dry-run", "--mode", "user-cron"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert res_cron.returncode == 0
    assert "EVCOFFEE-OPERATIONS-START" in res_cron.stdout


def test_install_and_uninstall_user_crontab_isolation(tmp_path: Path) -> None:
    """Ensure installer isolates into marker block and preserves unrelated crontab entries."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir(parents=True, exist_ok=True)
    crontab_storage = tmp_path / "current_user_crontab"

    mock_crontab = mock_bin_dir / "crontab"
    mock_crontab.write_text(
        f"""#!/usr/bin/env bash
STORAGE="{crontab_storage}"
if [ "$1" = "-l" ]; then
    if [ -f "$STORAGE" ]; then
        cat "$STORAGE"
        exit 0
    else
        exit 1
    fi
elif [ "$1" = "-r" ]; then
    rm -f "$STORAGE"
    exit 0
elif [ -f "$1" ]; then
    cat "$1" > "$STORAGE"
    exit 0
fi
exit 1
""",
        encoding="utf-8",
    )
    mock_crontab.chmod(0o755)

    # Populate initial crontab with unrelated job
    crontab_storage.write_text(
        "0 12 * * * /usr/bin/some-unrelated-daily-job.sh\n", encoding="utf-8"
    )

    # Valid dummy credentials and key for successful install harness
    key_dir = tmp_path / "keys"
    key_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    key_file = key_dir / "backup.key"
    key_file.write_text("a" * 32, encoding="utf-8")
    key_file.chmod(0o600)

    drive_token = tmp_path / "google_token.json"
    drive_token.write_text('{"token": "dummy_token"}', encoding="utf-8")
    drive_token.chmod(0o600)

    drive_client_secret = tmp_path / "google_client_secret.json"
    drive_client_secret.write_text('{"installed": {"client_id": "dummy"}}', encoding="utf-8")
    drive_client_secret.chmod(0o600)

    state_dir = tmp_path / "state"

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["HOME"] = str(tmp_path)
    env["BACKUP_KEY_FILE"] = str(key_file)
    env["GDRIVE_TOKEN_FILE"] = str(drive_token)
    env["GDRIVE_CLIENT_SECRET_FILE"] = str(drive_client_secret)
    env["OPERATIONS_STATE_DIR"] = str(state_dir)

    # Run installation in user-cron mode
    res_inst = subprocess.run(
        ["bash", str(INSTALL_SH), "install", "--mode", "user-cron"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_inst.returncode == 0, f"install failed: {res_inst.stderr}"
    assert "SCHEDULER_INSTALLED" in res_inst.stdout

    installed_content = crontab_storage.read_text(encoding="utf-8")
    assert "some-unrelated-daily-job.sh" in installed_content
    assert "# >>> EVCOFFEE-OPERATIONS-START >>>" in installed_content
    assert "watchdog.sh" in installed_content
    assert "backup.sh dump" in installed_content
    assert "restore-drill.sh run" in installed_content
    assert "# <<< EVCOFFEE-OPERATIONS-END <<<" in installed_content

    # Re-running install is idempotent and does not duplicate entries
    res_inst2 = subprocess.run(
        ["bash", str(INSTALL_SH), "install", "--mode", "user-cron"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_inst2.returncode == 0
    content2 = crontab_storage.read_text(encoding="utf-8")
    assert content2.count("EVCOFFEE-OPERATIONS-START") == 1

    # Check status subcommand
    res_stat = subprocess.run(
        ["bash", str(INSTALL_SH), "status"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert "Status: SCHEDULER_INSTALLED" in res_stat.stdout

    # Run manual run dispatcher
    res_run = subprocess.run(
        ["bash", str(INSTALL_SH), "run", "status"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_run.returncode == 0

    # Run uninstall
    res_uninst = subprocess.run(
        ["bash", str(UNINSTALL_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_uninst.returncode == 0

    uninstalled_content = crontab_storage.read_text(encoding="utf-8")
    assert "some-unrelated-daily-job.sh" in uninstalled_content
    assert "EVCOFFEE-OPERATIONS-START" not in uninstalled_content
    assert "watchdog.sh" not in uninstalled_content


def test_cron_target_lifecycle_uses_bale_target_and_preserves_unrelated_crontab(
    tmp_path: Path,
) -> None:
    """Install, read back, and remove the Bale cron target without touching other jobs."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir(parents=True)
    target_dir = tmp_path / "cron.d"
    target_dir.mkdir()
    crontab_storage = tmp_path / "current_user_crontab"
    crontab_storage.write_text("15 6 * * * /usr/bin/unrelated-job.sh\n", encoding="utf-8")

    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text(
        '#!/bin/sh\nif [ "$1" = "info" ]; then exit 0; fi\nexit 0\n', encoding="utf-8"
    )
    mock_docker.chmod(0o755)
    mock_crontab = mock_bin_dir / "crontab"
    mock_crontab.write_text(
        f'''#!/usr/bin/env bash
STORAGE="{crontab_storage}"
if [ "${{1:-}}" = "-l" ]; then
    cat "$STORAGE"
    exit 0
elif [ "${{1:-}}" = "-r" ]; then
    rm -f "$STORAGE"
    exit 0
elif [ -f "${{1:-}}" ]; then
    cat "$1" > "$STORAGE"
    exit 0
fi
exit 1
''',
        encoding="utf-8",
    )
    mock_crontab.chmod(0o755)

    key_file = tmp_path / "backup.key"
    key_file.write_text("k" * 32, encoding="utf-8")
    key_file.chmod(0o600)
    token_file = tmp_path / "google_token.json"
    token_file.write_text("{}", encoding="utf-8")
    token_file.chmod(0o600)
    secret_file = tmp_path / "google_client_secret.json"
    secret_file.write_text("{}", encoding="utf-8")
    secret_file.chmod(0o600)

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{mock_bin_dir}:{env['PATH']}",
            "HOME": str(tmp_path),
            "CRON_D_TARGET": str(target_dir / "evcoffee-bale-operations"),
            "BACKUP_KEY_FILE": str(key_file),
            "GDRIVE_TOKEN_FILE": str(token_file),
            "GDRIVE_CLIENT_SECRET_FILE": str(secret_file),
            "OPERATIONS_STATE_DIR": str(tmp_path / "state"),
            "SCHEDULER_OWNER_DECISION_FILE": str(tmp_path / "missing-decision"),
        }
    )

    install = subprocess.run(
        ["bash", str(INSTALL_SH), "install", "--mode", "crond"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert install.returncode == 0, install.stderr
    target = Path(env["CRON_D_TARGET"])
    assert target.is_file()
    assert "evcoffee-bale-operations" in install.stdout
    assert crontab_storage.read_text(encoding="utf-8") == "15 6 * * * /usr/bin/unrelated-job.sh\n"

    status = subprocess.run(
        ["bash", str(STATUS_SH)], cwd=str(REPO_ROOT), env=env, capture_output=True, text=True
    )
    assert status.returncode == 0
    scheduler_section = status.stdout.split("[5] Operations Scheduler Status:")[1].split("[6]")[0]
    assert "SCHEDULER_INSTALLED" in scheduler_section
    assert env["CRON_D_TARGET"] in scheduler_section

    dry_run = subprocess.run(
        ["bash", str(UNINSTALL_SH), "--dry-run"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert dry_run.returncode == 0
    assert env["CRON_D_TARGET"] in dry_run.stdout

    uninstall = subprocess.run(
        ["bash", str(UNINSTALL_SH)], cwd=str(REPO_ROOT), env=env, capture_output=True, text=True
    )
    assert uninstall.returncode == 0, uninstall.stderr
    assert not target.exists()
    assert crontab_storage.read_text(encoding="utf-8") == "15 6 * * * /usr/bin/unrelated-job.sh\n"


def test_operations_status_prioritizes_owner_decision_over_active_scheduler(
    tmp_path: Path,
) -> None:
    """operations-status.sh must report NOT_INSTALLED_BY_OWNER_DECISION when present."""
    decision_file = tmp_path / "owner-decision.md"
    decision_file.write_text("Owner decision: No scheduler on this host.", encoding="utf-8")

    # Even if mock systemd or crontab exists, owner decision takes absolute priority
    env = os.environ.copy()
    env["SCHEDULER_OWNER_DECISION_FILE"] = str(decision_file)
    env["SCHEDULER_OWNER_DECISION"] = "1"

    res = subprocess.run(
        ["bash", str(STATUS_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    assert "NOT_INSTALLED_BY_OWNER_DECISION" in res.stdout
    # Ensure Subsystem 5 specifically reports NOT_INSTALLED_BY_OWNER_DECISION
    subsys5_section = res.stdout.split("[5] Operations Scheduler Status:")[1].split("[6]")[0]
    assert "NOT_INSTALLED_BY_OWNER_DECISION" in subsys5_section
    assert "SCHEDULER_INSTALLED" not in subsys5_section


def test_install_fails_closed_if_preflight_fails(tmp_path: Path) -> None:
    """install subcommand must run preflight first and fail closed without mutating system."""
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    bash_path = shutil.which("bash") or "/bin/bash"
    (mock_bin / "bash").symlink_to(bash_path)

    # Missing docker
    env = {"PATH": f"{mock_bin}:/usr/bin:/bin", "HOME": str(tmp_path)}

    res = subprocess.run(
        [bash_path, str(INSTALL_SH), "install", "--mode", "user-cron"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert "SCHEDULER_INSTALLED" not in res.stdout


def test_preflight_validates_key_permissions_and_secrets(tmp_path: Path) -> None:
    """Preflight checks encryption key mode 0600 without leaking secrets to stdout/stderr."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir(parents=True, exist_ok=True)
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    mock_docker.chmod(0o755)

    key_dir = tmp_path / "keys"
    key_dir.mkdir(mode=0o700, parents=True)
    insecure_key = key_dir / "backup.key"
    secret_value = "SUPER_SECRET_KEY_MATERIAL_NEVER_LOG"
    insecure_key.write_text(secret_value, encoding="utf-8")
    insecure_key.chmod(0o666)  # Insecure mode

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["BACKUP_KEY_FILE"] = str(insecure_key)

    res = subprocess.run(
        ["bash", str(INSTALL_SH), "preflight"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert secret_value not in res.stdout
    assert secret_value not in res.stderr
    assert "permission" in res.stderr.lower() or "insecure" in res.stderr.lower()


def test_systemd_install_failure_fails_closed_and_does_not_claim_installed(
    tmp_path: Path,
) -> None:
    """If systemctl enable/start fails, install must fail and not claim installed."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir(parents=True, exist_ok=True)
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    mock_docker.chmod(0o755)

    mock_systemctl = mock_bin_dir / "systemctl"
    mock_systemctl.write_text(
        """#!/usr/bin/env bash
if [ "$1" = "--user" ] && [ "$2" = "list-units" ]; then
    exit 0
fi
if [ "$1" = "--user" ] && [ "$2" = "enable" ]; then
    echo "Failed to enable unit: Access denied" >&2
    exit 1
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_systemctl.chmod(0o755)

    systemd_user_dir = tmp_path / "systemd_user"
    systemd_user_dir.mkdir(parents=True, exist_ok=True)

    # Valid key and drive credentials
    key_dir = tmp_path / "keys"
    key_dir.mkdir(mode=0o700, parents=True)
    key_file = key_dir / "backup.key"
    key_file.write_text("valid_secure_key_material_12345", encoding="utf-8")
    key_file.chmod(0o600)

    drive_token = tmp_path / "google_token.json"
    drive_token.write_text('{"token": "dummy_token"}', encoding="utf-8")
    drive_token.chmod(0o600)

    drive_client_secret = tmp_path / "google_client_secret.json"
    drive_client_secret.write_text('{"installed": {"client_id": "dummy"}}', encoding="utf-8")
    drive_client_secret.chmod(0o600)

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["SYSTEMD_USER_DIR"] = str(systemd_user_dir)
    env["BACKUP_KEY_FILE"] = str(key_file)
    env["GDRIVE_TOKEN_FILE"] = str(drive_token)
    env["GDRIVE_CLIENT_SECRET_FILE"] = str(drive_client_secret)

    res = subprocess.run(
        ["bash", str(INSTALL_SH), "install", "--mode", "systemd"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert "SCHEDULER_INSTALLED" not in res.stdout
    assert "failed" in res.stderr.lower() or "error" in res.stderr.lower()


def test_rollback_and_uninstall_preserves_unrelated_systemd_units(tmp_path: Path) -> None:
    """Uninstall and rollback must preserve unrelated systemd unit files."""
    systemd_user_dir = tmp_path / "systemd_user"
    systemd_user_dir.mkdir(parents=True, exist_ok=True)

    unrelated_unit = systemd_user_dir / "unrelated-custom.service"
    unrelated_unit.write_text("[Unit]\nDescription=Unrelated\n", encoding="utf-8")

    env = os.environ.copy()
    env["SYSTEMD_USER_DIR"] = str(systemd_user_dir)

    # Run rollback / uninstall
    res = subprocess.run(
        ["bash", str(INSTALL_SH), "uninstall"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    assert unrelated_unit.is_file()
    assert "[Unit]" in unrelated_unit.read_text(encoding="utf-8")


def test_preflight_fails_on_missing_encryption_key_or_drive_credentials(tmp_path: Path) -> None:
    """Preflight fails closed (non-zero) if encryption key or Drive credentials are missing."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir(parents=True, exist_ok=True)
    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    mock_docker.chmod(0o755)

    non_existent_key = tmp_path / "non_existent_key.key"
    non_existent_token = tmp_path / "non_existent_token.json"
    non_existent_secret = tmp_path / "non_existent_secret.json"

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["BACKUP_KEY_FILE"] = str(non_existent_key)
    env["GDRIVE_TOKEN_FILE"] = str(non_existent_token)
    env["GDRIVE_CLIENT_SECRET_FILE"] = str(non_existent_secret)

    res = subprocess.run(
        ["bash", str(INSTALL_SH), "preflight"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert "missing" in res.stderr.lower() or "error" in res.stderr.lower()


def test_rollback_restores_pre_install_snapshot(tmp_path: Path) -> None:
    """Rollback restores pre-install snapshot rather than just running uninstaller."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir(parents=True, exist_ok=True)
    crontab_storage = tmp_path / "current_user_crontab"

    mock_crontab = mock_bin_dir / "crontab"
    mock_crontab.write_text(
        f"""#!/usr/bin/env bash
STORAGE="{crontab_storage}"
if [ "$1" = "-l" ]; then
    if [ -f "$STORAGE" ]; then
        cat "$STORAGE"
        exit 0
    else
        exit 1
    fi
elif [ "$1" = "-r" ]; then
    rm -f "$STORAGE"
    exit 0
elif [ -f "$1" ]; then
    cat "$1" > "$STORAGE"
    exit 0
fi
exit 1
""",
        encoding="utf-8",
    )
    mock_crontab.chmod(0o755)

    # Initial crontab state
    initial_cron = "0 1 * * * /usr/bin/job-v1.sh\n"
    crontab_storage.write_text(initial_cron, encoding="utf-8")

    key_dir = tmp_path / "keys"
    key_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    key_file = key_dir / "backup.key"
    key_file.write_text("b" * 32, encoding="utf-8")
    key_file.chmod(0o600)

    drive_token = tmp_path / "google_token.json"
    drive_token.write_text('{"token": "dummy"}', encoding="utf-8")
    drive_token.chmod(0o600)

    drive_secret = tmp_path / "google_client_secret.json"
    drive_secret.write_text('{"installed": {"client_id": "dummy"}}', encoding="utf-8")
    drive_secret.chmod(0o600)

    state_dir = tmp_path / "state"

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["HOME"] = str(tmp_path)
    env["BACKUP_KEY_FILE"] = str(key_file)
    env["GDRIVE_TOKEN_FILE"] = str(drive_token)
    env["GDRIVE_CLIENT_SECRET_FILE"] = str(drive_secret)
    env["OPERATIONS_STATE_DIR"] = str(state_dir)

    # Install
    res_inst = subprocess.run(
        ["bash", str(INSTALL_SH), "install", "--mode", "user-cron"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_inst.returncode == 0
    assert "EVCOFFEE-OPERATIONS-START" in crontab_storage.read_text(encoding="utf-8")

    # Mutate / simulate outside change
    crontab_storage.write_text(
        "0 2 * * * /usr/bin/job-v2.sh\n"
        "# >>> EVCOFFEE-OPERATIONS-START >>>\n...\n# <<< EVCOFFEE-OPERATIONS-END <<<\n",
        encoding="utf-8",
    )

    # Rollback should restore the pre-install snapshot
    res_rb = subprocess.run(
        ["bash", str(INSTALL_SH), "rollback"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_rb.returncode == 0
    assert crontab_storage.read_text(encoding="utf-8") == initial_cron


def test_rollback_fails_if_no_snapshot_exists(tmp_path: Path) -> None:
    """Rollback fails with clear error message if no snapshot exists."""
    state_dir = tmp_path / "empty_state"
    env = os.environ.copy()
    env["OPERATIONS_STATE_DIR"] = str(state_dir)

    res = subprocess.run(
        ["bash", str(INSTALL_SH), "rollback"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert "no snapshot" in res.stderr.lower() or "snapshot not found" in res.stderr.lower()


def test_preflight_fails_closed_on_insufficient_disk_space(tmp_path: Path) -> None:
    """Preflight fails closed (non-zero) when available disk space is under 2GB (2048MB)."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir(parents=True, exist_ok=True)

    mock_docker = mock_bin_dir / "docker"
    mock_docker.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    mock_docker.chmod(0o755)

    # Mock df to report 1048576 KB available (1024 MB, which is < 2048 MB)
    mock_df = mock_bin_dir / "df"
    mock_df.write_text(
        """#!/usr/bin/env bash
echo "Filesystem 1024-blocks Used Available Capacity Mounted on"
echo "/dev/mock  10485760 9437184 1048576 90% /"
""",
        encoding="utf-8",
    )
    mock_df.chmod(0o755)

    mock_crontab = mock_bin_dir / "crontab"
    mock_crontab.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    mock_crontab.chmod(0o755)

    key_dir = tmp_path / "keys"
    key_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    key_file = key_dir / "backup.key"
    key_file.write_text("a" * 32, encoding="utf-8")
    key_file.chmod(0o600)

    drive_token = tmp_path / "google_token.json"
    drive_token.write_text('{"token": "dummy"}', encoding="utf-8")
    drive_token.chmod(0o600)

    drive_secret = tmp_path / "google_client_secret.json"
    drive_secret.write_text('{"installed": {"client_id": "dummy"}}', encoding="utf-8")
    drive_secret.chmod(0o600)

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["HOME"] = str(tmp_path)
    env["BACKUP_KEY_FILE"] = str(key_file)
    env["GDRIVE_TOKEN_FILE"] = str(drive_token)
    env["GDRIVE_CLIENT_SECRET_FILE"] = str(drive_secret)

    res = subprocess.run(
        ["bash", str(INSTALL_SH), "preflight"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert "disk space" in res.stderr.lower()


def test_uninstall_systemd_failure_reports_error_and_fails_closed(tmp_path: Path) -> None:
    """Uninstaller must not silently swallow systemctl disable/stop failures."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir(parents=True, exist_ok=True)

    mock_systemctl = mock_bin_dir / "systemctl"
    mock_systemctl.write_text(
        """#!/usr/bin/env bash
if [ "$1" = "--user" ] && [ "$2" = "disable" ]; then
    echo "systemctl: failed to disable unit" >&2
    exit 1
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_systemctl.chmod(0o755)

    systemd_user_dir = tmp_path / "systemd_user"
    systemd_user_dir.mkdir(parents=True, exist_ok=True)
    unit_file = systemd_user_dir / "evcoffee-watchdog.timer"
    unit_file.write_text("[Unit]\n", encoding="utf-8")

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["SYSTEMD_USER_DIR"] = str(systemd_user_dir)

    res = subprocess.run(
        ["bash", str(UNINSTALL_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert "error" in res.stderr.lower() or "failed" in res.stderr.lower()
