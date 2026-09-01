"""Tests for Increment 5 operations artifacts, scripts, and documentation."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_operations_docs_exist_and_no_secrets() -> None:
    """Verify all required documentation files exist and contain no secrets or PII."""
    ops_dir = REPO_ROOT / "docs" / "operations"
    assert ops_dir.is_dir()

    expected_files = [
        "RESEARCH-EVIDENCE.md",
        "MONITORING-BACKUP-RUNBOOK.md",
        "EXTERNAL-MONITOR-CONTRACT.md",
        "RESTORE-DRILL.md",
        "BACKUP-MANIFEST-SCHEMA.json",
    ]

    for fname in expected_files:
        fpath = ops_dir / fname
        assert fpath.is_file(), f"Missing expected doc file: {fname}"
        content = fpath.read_text(encoding="utf-8")
        assert len(content) > 50

        # Verify no secrets or real tokens leaked
        assert "123456789:ABCdef" not in content
        assert "postgres://" not in content or "postgresql://" in content


def test_operational_docs_use_bale_only_runtime_contract() -> None:
    """Operational docs must not direct operators to the retired Telegram stack."""
    docs_dir = REPO_ROOT / "docs" / "operations"
    doc_names = (
        "MONITORING-BACKUP-RUNBOOK.md",
        "EXTERNAL-MONITOR-CONTRACT.md",
        "RESEARCH-EVIDENCE.md",
        "RESTORE-DRILL.md",
    )
    stale_tokens = (
        "telegram",
        "roujan",
        "hermes",
        "docker-run.sh",
        "evcoffee-v2",
        "event-coffee-bot-v2",
        "7248312557",
    )
    reference_markers = ("upstream reference", "reference only", "historical attribution")
    stale_lines = []
    for name in doc_names:
        lines = (docs_dir / name).read_text(encoding="utf-8").splitlines()
        for line_number, line in enumerate(lines, 1):
            lowered = line.lower()
            if any(token in lowered for token in stale_tokens) and not any(
                marker in lowered for marker in reference_markers
            ):
                stale_lines.append(f"{name}:{line_number}: {line}")

    assert not stale_lines, "stale operational instructions:\\n" + "\\n".join(stale_lines)

    runbook = (docs_dir / "MONITORING-BACKUP-RUNBOOK.md").read_text(encoding="utf-8")
    assert "./docker-run-bale.sh" in runbook
    assert "evcoffee-bale-pgdata" in runbook
    assert "evcoffee-bale-db" in runbook
    assert "runtime-only" in runbook


def test_backup_manifest_schema_is_valid_json() -> None:
    """Verify BACKUP-MANIFEST-SCHEMA.json is valid JSON with expected structure."""
    schema_path = REPO_ROOT / "docs" / "operations" / "BACKUP-MANIFEST-SCHEMA.json"
    with open(schema_path, encoding="utf-8") as f:
        schema = json.load(f)

    assert schema["type"] == "object"
    assert "utc_timestamp" in schema["required"]
    assert "local_status" in schema["required"]
    assert "encryption_status" in schema["required"]
    assert "off_host_status" in schema["required"]
    assert "retention_status" in schema["required"]


def test_bale_operations_default_to_bale_stack() -> None:
    for name in ("backup.sh", "watchdog.sh", "install-operations.sh", "operations-status.sh"):
        content = (REPO_ROOT / name).read_text(encoding="utf-8")
        assert "evcoffee-v2" not in content
        if name == "operations-status.sh":
            assert "Telegram" not in content
            assert "docker-run.sh" not in content
    assert "docker-run-bale.sh" in (REPO_ROOT / "install-operations.sh").read_text(encoding="utf-8")
    assert "evcoffee-bale-db" in (REPO_ROOT / "backup.sh").read_text(encoding="utf-8")
    assert "evcoffee-bale-bot" in (REPO_ROOT / "watchdog.sh").read_text(encoding="utf-8")
    assert "Bale" in (REPO_ROOT / "watchdog.sh").read_text(encoding="utf-8")


def test_install_operations_dry_run() -> None:
    """Verify install-operations.sh --dry-run outputs valid config without changes."""

    script = REPO_ROOT / "install-operations.sh"
    modes = (
        ["--dry-run"],
        ["dry-run", "--mode", "systemd"],
        ["dry-run", "--mode", "user-cron"],
    )
    for mode_args in modes:
        res = subprocess.run([str(script), *mode_args], capture_output=True, text=True, check=True)
        assert "SCHEDULER_INSTALL_PENDING" in res.stdout
        assert "watchdog.sh" in res.stdout
        assert "backup.sh dump" in res.stdout
        assert "restore-drill.sh run" in res.stdout


def test_uninstall_operations_dry_run() -> None:
    """Verify uninstall-operations.sh --dry-run completes cleanly."""
    script = REPO_ROOT / "uninstall-operations.sh"
    res = subprocess.run([str(script), "--dry-run"], capture_output=True, text=True, check=True)
    assert res.returncode == 0
    assert "Dry run" in res.stdout


def test_operations_status_runs_cleanly() -> None:
    """Verify operations-status.sh runs without errors and reports valid status."""
    script = REPO_ROOT / "operations-status.sh"
    res = subprocess.run([str(script)], capture_output=True, text=True)
    assert res.returncode == 0
    assert "EVENT Coffee Bale Store Operations Status" in res.stdout
    assert any(
        status in res.stdout
        for status in (
            "SCHEDULER_INSTALL_PENDING",
            "SCHEDULER_INSTALLED",
            "NOT_INSTALLED_BY_OWNER_DECISION",
        )
    )
    assert "EXTERNAL_MONITOR_PENDING" in res.stdout


def test_operations_status_owner_decision_priority(tmp_path: Path) -> None:
    """Verify operations-status.sh prioritizes owner decision when configured."""
    script = REPO_ROOT / "operations-status.sh"
    decision_file = tmp_path / "event-coffee-scheduler-owner-decision.md"
    decision_file.write_text("Deferred by owner decision\n", encoding="utf-8")
    env = os.environ.copy()
    env["SCHEDULER_OWNER_DECISION_FILE"] = str(decision_file)

    res = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert res.returncode == 0
    assert "NOT_INSTALLED_BY_OWNER_DECISION" in res.stdout


def test_operations_status_without_owner_decision_file(tmp_path: Path) -> None:
    """Verify operations-status.sh defaults to pending/installed when decision file is absent."""
    script = REPO_ROOT / "operations-status.sh"
    missing_file = tmp_path / "non_existent_decision.md"
    env = os.environ.copy()
    env["SCHEDULER_OWNER_DECISION_FILE"] = str(missing_file)
    env.pop("SCHEDULER_OWNER_DECISION", None)

    res = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert res.returncode == 0
    assert "NOT_INSTALLED_BY_OWNER_DECISION" not in res.stdout
    assert "SCHEDULER_INSTALL_PENDING" in res.stdout or "SCHEDULER_INSTALLED" in res.stdout


def test_restore_drill_status_when_no_receipt(tmp_path: Path) -> None:
    """Verify restore-drill.sh status reports DRILL_PENDING when receipt is missing."""
    script = REPO_ROOT / "restore-drill.sh"
    fake_receipt = tmp_path / "non_existent_receipt.json"
    env = os.environ.copy()
    env["DRILL_RECEIPT_FILE"] = str(fake_receipt)

    res = subprocess.run([str(script), "status"], capture_output=True, text=True, env=env)
    assert res.returncode == 0
    assert "DRILL_PENDING" in res.stdout
