"""Tests for Increment 4: Deterministic Host Watchdog & Alert State Engine."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _watchdog_test_password(monkeypatch):
    monkeypatch.setenv("POSTGRES_PASSWORD", "test-db-password")


REPO_ROOT = Path(__file__).resolve().parent.parent
WATCHDOG_SH = REPO_ROOT / "watchdog.sh"


def test_watchdog_sh_syntax():
    """Ensure watchdog.sh passes bash syntax check."""
    assert WATCHDOG_SH.exists()
    res = subprocess.run(["bash", "-n", str(WATCHDOG_SH)], capture_output=True, text=True)
    assert res.returncode == 0, f"bash -n failed: {res.stderr}"


def _make_mock_bin(
    tmp_path: Path,
    bot_running: bool = True,
    bot_healthy: bool = True,
    db_running: bool = True,
    db_healthy: bool = True,
    db_isready_ok: bool = True,
    db_query_ok: bool = True,
    bot_probe_ok: bool = True,
    bot_restarts: int = 0,
    db_restarts: int = 0,
    reject_exec_env_file: bool = False,
) -> tuple[Path, Path]:
    """Create a mock docker binary and return (bin_dir, docker_path)."""
    bin_dir = tmp_path / "mock_bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    docker_bin = bin_dir / "docker"

    script = f"""#!/usr/bin/env bash
# Mock docker binary for watchdog testing
set -e

# Handle inspect queries
if [ "$1" = "inspect" ]; then
  # Format string inspect
  if [ "$2" = "-f" ] || [ "$2" = "--format" ]; then
    fmt="$3"
    target="$4"
    if [ "$target" = "evcoffee-bale-bot" ]; then
      if [ "$fmt" = '{{{{.State.Running}}}}' ]; then
        echo "{"true" if bot_running else "false"}"
        exit {"0" if bot_running else "1"}
      elif [ "$fmt" = '{{{{.State.Health.Status}}}}' ]; then
        echo "{"healthy" if bot_healthy else "unhealthy"}"
        exit 0
      elif [ "$fmt" = '{{{{.RestartCount}}}}' ]; then
        echo "{bot_restarts}"
        exit 0
      elif [ "$fmt" = '{{{{json .State}}}}' ]; then
        echo '{{"Running": {"true" if bot_running else "false"}, "RestartCount": {bot_restarts}}}'
        exit 0
      fi
    elif [ "$target" = "evcoffee-bale-db" ]; then
      if [ "$fmt" = '{{{{.State.Running}}}}' ]; then
        echo "{"true" if db_running else "false"}"
        exit {"0" if db_running else "1"}
      elif [ "$fmt" = '{{{{.State.Health.Status}}}}' ]; then
        echo "{"healthy" if db_healthy else "unhealthy"}"
        exit 0
      elif [ "$fmt" = '{{{{.RestartCount}}}}' ]; then
        echo "{db_restarts}"
        exit 0
      elif [ "$fmt" = '{{{{json .State}}}}' ]; then
        echo '{{"Running": {"true" if db_running else "false"}, "RestartCount": {db_restarts}}}'
        exit 0
      fi
    else
      # Unknown target
      exit 1
    fi
  elif [ "$2" = "container" ] && [ "$3" = "inspect" ]; then
    target="$4"
    if [ "$target" = "evcoffee-bale-bot" ]; then
      exit {"0" if bot_running else "1"}
    elif [ "$target" = "evcoffee-bale-db" ]; then
      exit {"0" if db_running else "1"}
    fi
    exit 1
  fi
fi

# Handle docker exec
if [ "$1" = "exec" ]; then
  if {str(reject_exec_env_file).lower()} = true && [ "$2" = "--env-file" ]; then
    exit 125
  fi
  # Find target container and command
  shift
  # Skip any flags like -i, -e, --env-file, etc.
  while [[ "$1" == -* ]]; do
    if [ "$1" = "-e" ] || [ "$1" = "--env-file" ]; then
      shift 2
    else
      shift 1
    fi
  done
  target="$1"
  shift
  cmd="$1"
  shift

  if [ "$target" = "evcoffee-bale-bot" ]; then
    if [ "$cmd" = "python" ] || [ "$cmd" = "python3" ]; then
      if [ "$1" = "-m" ] && [ "$2" = "app.health_probe" ]; then
        exit {"0" if bot_probe_ok else "1"}
      fi
    fi
  elif [ "$target" = "evcoffee-bale-db" ]; then
    if [ "$cmd" = "pg_isready" ]; then
      exit {"0" if db_isready_ok else "1"}
    elif [ "$cmd" = "psql" ]; then
      exit {"0" if db_query_ok else "1"}
    elif [ "$cmd" = "sh" ] && [ "$1" = "-c" ]; then
      exit {"0" if db_query_ok else "1"}
    fi
  fi
fi

exit 0
"""
    docker_bin.write_text(script, encoding="utf-8")
    docker_bin.chmod(0o755)
    return bin_dir, docker_bin


def _create_sample_backup(backups_dir: Path, age_hours: float = 1.0) -> Path:
    """Create a mock valid backup manifest and dump file."""
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = (datetime.now(UTC) - timedelta(hours=age_hours)).strftime("%Y%m%d-%H%M%S")
    iso_ts = (datetime.now(UTC) - timedelta(hours=age_hours)).isoformat()

    dump_file = backups_dir / f"evcoffee-{ts}.dump"
    dump_file.write_bytes(b"PGDMP\x01\x02\x03fake-content")

    manifest_file = backups_dir / f"evcoffee-{ts}.manifest.json"
    manifest_data = {
        "utc_timestamp": iso_ts,
        "backup_file": str(dump_file),
        "bytes": len(dump_file.read_bytes()),
        "sha256": "fake-sha256",
        "local_status": "BACKUP_VALIDATED_LOCAL",
        "encryption_status": "ENCRYPTION_KEY_BLOCKED",
        "off_host_status": "OFF_HOST_BACKUP_BLOCKED_CREDENTIAL",
    }
    manifest_file.write_text(json.dumps(manifest_data), encoding="utf-8")
    return manifest_file


def test_watchdog_all_healthy_exit_0(tmp_path):
    """When all 9 checks pass, watchdog exits 0 and writes state file."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path)
    state_file = tmp_path / "watchdog_state.json"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir, age_hours=2.0)

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["WATCHDOG_STATE_FILE"] = str(state_file)
    env["WATCHDOG_LOCK_FILE"] = str(tmp_path / "watchdog.lock")
    env["BACKUP_DIR"] = str(backups_dir)
    env["WATCHDOG_MIN_DISK_MB"] = "100"
    env["WATCHDOG_MIN_DISK_PERCENT"] = "1"
    env["WATCHDOG_MIN_RAM_MB"] = "10"
    env["WATCHDOG_BACKUP_MAX_AGE_HOURS"] = "26"
    env["POSTGRES_PASSWORD"] = "test-db-password"

    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"watchdog failed with {res.returncode}: {res.stderr}\n{res.stdout}"
    assert "OK" in res.stdout or "healthy" in res.stdout.lower()
    assert state_file.exists()
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["overall_status"] == "OK"
    assert state["exit_code"] == 0


def test_watchdog_lock_contention_exit_3(tmp_path):
    """When lock is held, watchdog exits 3 (execution/lock error)."""
    lock_file = tmp_path / "watchdog.lock"
    with open(lock_file, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)

        env = os.environ.copy()
        env["WATCHDOG_LOCK_FILE"] = str(lock_file)
        env["WATCHDOG_STATE_FILE"] = str(tmp_path / "watchdog_state.json")

        res = subprocess.run(
            ["bash", str(WATCHDOG_SH)],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
        )
    assert res.returncode == 3
    assert (
        "LOCK_CONTENTION" in res.stderr
        or "LOCK_CONTENTION" in res.stdout
        or "lock" in res.stderr.lower()
    )


def test_watchdog_missing_bot_container_exit_2(tmp_path):
    """When bot container is missing/not running, watchdog reports CRITICAL exit 2."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, bot_running=False)
    state_file = tmp_path / "watchdog_state.json"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir, age_hours=1.0)

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["WATCHDOG_STATE_FILE"] = str(state_file)
    env["WATCHDOG_LOCK_FILE"] = str(tmp_path / "watchdog.lock")
    env["BACKUP_DIR"] = str(backups_dir)

    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 2
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["overall_status"] == "CRITICAL"
    assert "bot_container" in state["failed_checks"] or "bot_running" in state["failed_checks"]


def test_watchdog_unhealthy_bot_probe_exit_2(tmp_path):
    """When bot internal health probe fails, watchdog reports CRITICAL exit 2."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, bot_probe_ok=False)
    state_file = tmp_path / "watchdog_state.json"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir, age_hours=1.0)

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["WATCHDOG_STATE_FILE"] = str(state_file)
    env["WATCHDOG_LOCK_FILE"] = str(tmp_path / "watchdog.lock")
    env["BACKUP_DIR"] = str(backups_dir)

    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 2
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["overall_status"] == "CRITICAL"
    assert "bot_probe" in state["failed_checks"] or "bot_health" in state["failed_checks"]


def test_watchdog_unhealthy_docker_health_status_exit_2(tmp_path):
    """When Docker flags bot or db as unhealthy while probes pass, report CRITICAL exit 2."""
    # 1. Bot unhealthy in Docker health status, but bot probe and DB queries succeed
    bin_dir, mock_docker = _make_mock_bin(
        tmp_path,
        bot_healthy=False,
        bot_probe_ok=True,
        db_healthy=True,
        db_query_ok=True,
    )
    state_file = tmp_path / "watchdog_state.json"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir, age_hours=1.0)

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["WATCHDOG_STATE_FILE"] = str(state_file)
    env["WATCHDOG_LOCK_FILE"] = str(tmp_path / "watchdog.lock")
    env["BACKUP_DIR"] = str(backups_dir)

    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 2
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["overall_status"] == "CRITICAL"
    assert "bot_docker_unhealthy" in state["failed_checks"]

    # 2. DB unhealthy in Docker health status, but query succeeds
    bin_dir2, mock_docker2 = _make_mock_bin(
        tmp_path / "t2",
        bot_healthy=True,
        bot_probe_ok=True,
        db_healthy=False,
        db_query_ok=True,
    )
    state_file2 = tmp_path / "watchdog_state2.json"
    env["PATH"] = f"{bin_dir2}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker2)
    env["WATCHDOG_STATE_FILE"] = str(state_file2)
    res2 = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res2.returncode == 2
    state2 = json.loads(state_file2.read_text(encoding="utf-8"))
    assert state2["overall_status"] == "CRITICAL"
    assert "db_docker_unhealthy" in state2["failed_checks"]


def test_watchdog_db_query_uses_supported_exec_environment(tmp_path):
    """A healthy DB query succeeds when docker exec rejects --env-file."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, reject_exec_env_file=True)
    state_file = tmp_path / "watchdog_state.json"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir, age_hours=1.0)

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "DOCKER": str(mock_docker),
            "WATCHDOG_STATE_FILE": str(state_file),
            "WATCHDOG_LOCK_FILE": str(tmp_path / "watchdog.lock"),
            "BACKUP_DIR": str(backups_dir),
            "WATCHDOG_MIN_DISK_MB": "1",
            "WATCHDOG_MIN_DISK_PERCENT": "1",
            "WATCHDOG_MIN_RAM_MB": "1",
            "WATCHDOG_ALERT_LOG": str(tmp_path / "alerts.log"),
        }
    )

    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"watchdog failed: {res.stderr}\\n{res.stdout}"
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["details"]["db_query"] is True


def test_watchdog_db_query_failure_exit_2(tmp_path):
    """When DB SELECT 1 fails, watchdog reports CRITICAL exit 2."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, db_query_ok=False)
    state_file = tmp_path / "watchdog_state.json"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir, age_hours=1.0)

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["WATCHDOG_STATE_FILE"] = str(state_file)
    env["WATCHDOG_LOCK_FILE"] = str(tmp_path / "watchdog.lock")
    env["BACKUP_DIR"] = str(backups_dir)

    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 2
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["overall_status"] == "CRITICAL"
    assert "db_query" in state["failed_checks"]


def test_watchdog_db_isready_failure_exit_2(tmp_path):
    """When pg_isready fails even if SELECT 1 succeeds, report CRITICAL exit 2."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, db_isready_ok=False, db_query_ok=True)
    state_file = tmp_path / "watchdog_state.json"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir, age_hours=1.0)

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["WATCHDOG_STATE_FILE"] = str(state_file)
    env["WATCHDOG_LOCK_FILE"] = str(tmp_path / "watchdog.lock")
    env["BACKUP_DIR"] = str(backups_dir)

    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 2
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["overall_status"] == "CRITICAL"
    assert "db_isready" in state["failed_checks"]
    assert state["details"]["db_isready"] is False or state["details"]["db_isready"] == "failed"


def test_watchdog_stale_backup_exit_1(tmp_path):
    """When backup is older than threshold (e.g. 26h), report WARNING exit 1."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path)
    state_file = tmp_path / "watchdog_state.json"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir, age_hours=30.0)  # 30h old > 26h

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["WATCHDOG_STATE_FILE"] = str(state_file)
    env["WATCHDOG_LOCK_FILE"] = str(tmp_path / "watchdog.lock")
    env["BACKUP_DIR"] = str(backups_dir)
    env["WATCHDOG_BACKUP_MAX_AGE_HOURS"] = "26"
    env["WATCHDOG_MIN_DISK_MB"] = "1"
    env["WATCHDOG_MIN_DISK_PERCENT"] = "1"
    env["WATCHDOG_MIN_RAM_MB"] = "10"

    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 1
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["overall_status"] == "WARNING"
    assert "backup_freshness" in state["warning_checks"]


def test_watchdog_restart_count_delta_detection(tmp_path):
    """Detect unexpected container restarts across consecutive runs."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, bot_restarts=1)
    state_file = tmp_path / "watchdog_state.json"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir, age_hours=1.0)

    # Initial state with restart_count = 0
    state_file.write_text(
        json.dumps(
            {
                "last_bot_restart_count": 0,
                "last_db_restart_count": 0,
                "overall_status": "OK",
                "consecutive_successes": 10,
            }
        ),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["WATCHDOG_STATE_FILE"] = str(state_file)
    env["WATCHDOG_LOCK_FILE"] = str(tmp_path / "watchdog.lock")
    env["BACKUP_DIR"] = str(backups_dir)

    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    # Restart delta is a warning or critical
    assert res.returncode in (1, 2)
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert "restart_delta" in state["warning_checks"] or "restart_delta" in state["failed_checks"]


def test_watchdog_host_outage_grouping(tmp_path):
    """When multiple container/DB checks fail simultaneously due to host/docker failure,
    they are grouped into a coherent outage summary rather than separate noisy alarms."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, bot_running=False, db_running=False)
    state_file = tmp_path / "watchdog_state.json"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir, age_hours=1.0)

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)
    env["WATCHDOG_STATE_FILE"] = str(state_file)
    env["WATCHDOG_LOCK_FILE"] = str(tmp_path / "watchdog.lock")
    env["BACKUP_DIR"] = str(backups_dir)

    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 2
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["overall_status"] == "CRITICAL"
    assert "STACK_DOWN" in state.get("outage_group", "") or len(state["failed_checks"]) >= 2


def test_watchdog_alert_dedup_and_cooldown(tmp_path):
    """Alerts are triggered on state transition and suppressed during cooldown (60m)."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, bot_running=False)
    state_file = tmp_path / "watchdog_state.json"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir, age_hours=1.0)

    alert_log = tmp_path / "alerts.log"
    env = os.environ.copy()
    env["DOCKER"] = str(mock_docker)
    env["WATCHDOG_STATE_FILE"] = str(state_file)
    env["WATCHDOG_LOCK_FILE"] = str(tmp_path / "watchdog.lock")
    env["BACKUP_DIR"] = str(backups_dir)
    env["WATCHDOG_ALERT_LOG"] = str(alert_log)
    env["WATCHDOG_COOLDOWN_MINUTES"] = "60"

    # First run: State changes from OK -> CRITICAL, triggers alert
    res1 = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res1.returncode == 2
    assert alert_log.exists()
    lines_after_first = alert_log.read_text().strip().splitlines()
    assert len(lines_after_first) == 1

    # Second run immediately: Same CRITICAL state, cooldown active -> NO second alert
    res2 = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res2.returncode == 2
    lines_after_second = alert_log.read_text().strip().splitlines()
    assert len(lines_after_second) == 1  # No additional alert!


def test_watchdog_recovery_alert_after_consecutive_successes(tmp_path):
    """Recovery alert is sent after state recovers to OK for required consecutive checks."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, bot_running=True)
    state_file = tmp_path / "watchdog_state.json"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir, age_hours=1.0)

    alert_log = tmp_path / "alerts.log"
    # Initial state was CRITICAL
    state_file.write_text(
        json.dumps(
            {
                "overall_status": "CRITICAL",
                "last_alert_at": datetime.now(UTC).isoformat(),
                "consecutive_successes": 0,
                "last_bot_restart_count": 0,
                "last_db_restart_count": 0,
            }
        ),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["DOCKER"] = str(mock_docker)
    env["WATCHDOG_STATE_FILE"] = str(state_file)
    env["WATCHDOG_LOCK_FILE"] = str(tmp_path / "watchdog.lock")
    env["BACKUP_DIR"] = str(backups_dir)
    env["WATCHDOG_ALERT_LOG"] = str(alert_log)
    env["WATCHDOG_RECOVERY_SUCCESS_COUNT"] = "1"
    env["WATCHDOG_MIN_DISK_MB"] = "1"
    env["WATCHDOG_MIN_DISK_PERCENT"] = "1"
    env["WATCHDOG_MIN_RAM_MB"] = "10"

    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    assert alert_log.exists()
    alert_content = alert_log.read_text()
    assert "RECOVERED" in alert_content or "OK" in alert_content


def test_watchdog_redaction_zero_token_or_pii_in_alert(tmp_path):
    """Alert message must never contain secret tokens, user IDs, or queries."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, bot_running=False)
    state_file = tmp_path / "watchdog_state.json"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir, age_hours=1.0)

    alert_log = tmp_path / "alerts.log"
    env = os.environ.copy()
    env["DOCKER"] = str(mock_docker)
    env["WATCHDOG_STATE_FILE"] = str(state_file)
    env["WATCHDOG_LOCK_FILE"] = str(tmp_path / "watchdog.lock")
    env["BACKUP_DIR"] = str(backups_dir)
    env["WATCHDOG_ALERT_LOG"] = str(alert_log)

    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 2
    # Ensure no secrets leak into alert log
    assert alert_log.exists()
    log_content = alert_log.read_text()
    # Alert must NOT contain any secret tokens
    assert "SECRET" not in log_content


def test_watchdog_pgpassword_not_in_docker_exec_argv(tmp_path):
    """Ensure watchdog does not pass PGPASSWORD via docker exec process arguments."""
    bin_dir = tmp_path / "mock_bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    docker_bin = bin_dir / "docker"
    argv_log = tmp_path / "docker_argv.log"

    docker_bin.write_text(
        f"""#!/usr/bin/env bash
echo "$@" >> "{argv_log}"
if [ "$1" = "inspect" ]; then
  if [ "$2" = "-f" ] || [ "$2" = "--format" ]; then
    if [ "$3" = '{{{{.State.Running}}}}' ]; then echo "true"; exit 0; fi
    if [ "$3" = '{{{{.State.Health.Status}}}}' ]; then echo "healthy"; exit 0; fi
    if [ "$3" = '{{{{.RestartCount}}}}' ]; then echo "0"; exit 0; fi
  fi
fi
exit 0
""",
        encoding="utf-8",
    )
    docker_bin.chmod(0o755)

    state_file = tmp_path / "watchdog_state.json"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir, age_hours=1.0)

    secret_pw = "SUPER_SECRET_POSTGRES_PW_NO_ARGV_LEAK"
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(docker_bin)
    env["WATCHDOG_STATE_FILE"] = str(state_file)
    env["WATCHDOG_LOCK_FILE"] = str(tmp_path / "watchdog.lock")
    env["BACKUP_DIR"] = str(backups_dir)
    env["POSTGRES_PASSWORD"] = secret_pw
    env["WATCHDOG_MIN_DISK_MB"] = "1"
    env["WATCHDOG_MIN_DISK_PERCENT"] = "1"
    env["WATCHDOG_MIN_RAM_MB"] = "10"

    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"watchdog failed: {res.stderr}\n{res.stdout}"
    assert argv_log.exists()
    logged_argv = argv_log.read_text()
    assert secret_pw not in logged_argv, f"Password found in docker argv: {logged_argv}"


def _make_mock_curl(
    tmp_path: Path, status: int = 200, body: str = '{"ok":true}'
) -> tuple[Path, Path]:
    """Create a curl replacement that returns a controlled HTTP response."""
    curl_bin = tmp_path / "mock_curl"
    request_log = tmp_path / "curl_request.log"
    curl_bin.write_text(
        f'''#!/usr/bin/env bash
set -e
printf '%s\\n' "$*" > "{request_log}"
output_file=""
write_out=""
args=("$@")
for ((i=0; i<${{#args[@]}}; i++)); do
  case "${{args[$i]}}" in
    -o|--output) output_file="${{args[$((i + 1))]}}" ;;
    -w|--write-out) write_out="${{args[$((i + 1))]}}" ;;
  esac
done
if [ -n "$output_file" ]; then
  printf '%s' {body!r} > "$output_file"
else
  printf '%s' {body!r}
fi
if [[ "$write_out" == *"http_code"* ]]; then
  printf '%s' "{status}"
fi
''',
        encoding="utf-8",
    )
    curl_bin.chmod(0o755)
    return curl_bin, request_log


def _watchdog_env(
    tmp_path: Path,
    mock_docker: Path,
    mock_curl: Path,
    state_file: Path,
    alert_log: Path,
    backups_dir: Path,
) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "DOCKER": str(mock_docker),
            "CURL": str(mock_curl),
            "WATCHDOG_STATE_FILE": str(state_file),
            "WATCHDOG_LOCK_FILE": str(tmp_path / "watchdog.lock"),
            "BACKUP_DIR": str(backups_dir),
            "WATCHDOG_ALERT_LOG": str(alert_log),
            "WATCHDOG_MIN_DISK_MB": "1",
            "WATCHDOG_MIN_DISK_PERCENT": "1",
            "WATCHDOG_MIN_RAM_MB": "1",
            "POSTGRES_PASSWORD": "test-db-password",
        }
    )
    return env


def test_watchdog_alert_uses_configured_bale_endpoint_without_telegram_transport(tmp_path):
    """Alerts use BALE_API_BASE/bot<TOKEN>/sendMessage and never Telegram settings."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, bot_running=False)
    mock_curl, request_log = _make_mock_curl(tmp_path)
    state_file = tmp_path / "watchdog_state.json"
    alert_log = tmp_path / "alerts.log"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir)

    env = _watchdog_env(tmp_path, mock_docker, mock_curl, state_file, alert_log, backups_dir)
    env.update(
        {
            "BALE_API_BASE": "https://bale.example.invalid/custom/",
            "BALE_ALERT_TOKEN": "BALE_ENDPOINT_TOKEN",
            "BALE_ALERT_ADMIN_ID": "123456789",
            "TELEGRAM_API_BASE": "https://api.telegram.org",
            "TELEGRAM_BOT_TOKEN": "TELEGRAM_MUST_NOT_BE_USED",
            "PATH": f"{bin_dir}:{env['PATH']}",
        }
    )

    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )

    assert res.returncode == 2
    request = request_log.read_text(encoding="utf-8")
    assert "https://bale.example.invalid/custom/botBALE_ENDPOINT_TOKEN/sendMessage" in request
    assert "api.telegram.org" not in request
    assert "TELEGRAM_MUST_NOT_BE_USED" not in request
    assert "sendMessage" in request
    assert "chat_id=123456789" in request


def test_watchdog_reports_bale_conflict_without_secrets(tmp_path):
    """A Bale HTTP 409 is reported as a conflict without exposing credentials."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, bot_running=False)
    mock_curl, _ = _make_mock_curl(
        tmp_path,
        status=409,
        body='{"ok":false,"description":"raw Bale conflict response"}',
    )
    state_file = tmp_path / "watchdog_state.json"
    alert_log = tmp_path / "alerts.log"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir)

    env = _watchdog_env(tmp_path, mock_docker, mock_curl, state_file, alert_log, backups_dir)
    env.update(
        {
            "BALE_API_BASE": "https://bale.example.invalid",
            "BALE_ALERT_TOKEN": "CONFLICT_TOKEN",
            "BALE_ALERT_ADMIN_ID": "987654321",
            "POSTGRES_PASSWORD": "CONFLICT_DB_PASSWORD",
            "PATH": f"{bin_dir}:{env['PATH']}",
        }
    )
    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )

    assert res.returncode == 2
    combined = res.stdout + res.stderr + alert_log.read_text(encoding="utf-8")
    assert "Bale alert conflict" in combined
    assert "HTTP 409" in combined
    for secret in (
        "CONFLICT_TOKEN",
        "CONFLICT_DB_PASSWORD",
        "987654321",
        "raw Bale conflict response",
    ):
        assert secret not in combined


def test_watchdog_alert_redacts_bale_secrets_from_all_local_outputs(tmp_path):
    """Token, DB password, sensitive admin ID, and raw response never reach local outputs."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, bot_running=False)
    mock_curl, _ = _make_mock_curl(
        tmp_path,
        status=500,
        body="raw response TOKEN_REDACT_ME DB_REDACT_ME ADMIN_REDACT_ME",
    )
    state_file = tmp_path / "watchdog_state.json"
    alert_log = tmp_path / "alerts.log"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir)

    env = _watchdog_env(tmp_path, mock_docker, mock_curl, state_file, alert_log, backups_dir)
    env.update(
        {
            "BALE_API_BASE": "https://bale.example.invalid",
            "BALE_ALERT_TOKEN": "TOKEN_REDACT_ME",
            "BALE_ALERT_ADMIN_ID": "ADMIN_REDACT_ME",
            "POSTGRES_PASSWORD": "DB_REDACT_ME",
            "PATH": f"{bin_dir}:{env['PATH']}",
        }
    )
    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )

    assert res.returncode == 2
    outputs = (
        res.stdout
        + res.stderr
        + state_file.read_text(encoding="utf-8")
        + alert_log.read_text(encoding="utf-8")
    )
    for secret in ("TOKEN_REDACT_ME", "DB_REDACT_ME", "ADMIN_REDACT_ME", "raw response"):
        assert secret not in outputs


def test_watchdog_invalid_bale_base_fails_closed(tmp_path):
    """An invalid BALE_API_BASE never invokes curl or sends elsewhere."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, bot_running=False)
    mock_curl, request_log = _make_mock_curl(tmp_path)
    state_file = tmp_path / "watchdog_state.json"
    alert_log = tmp_path / "alerts.log"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir)
    env = _watchdog_env(tmp_path, mock_docker, mock_curl, state_file, alert_log, backups_dir)
    env.update(
        {
            "BALE_API_BASE": "not-a-url",
            "BALE_ALERT_TOKEN": "TOKEN",
            "PATH": f"{bin_dir}:{env['PATH']}",
        }
    )
    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)], cwd=str(REPO_ROOT), env=env, capture_output=True, text=True
    )
    assert res.returncode == 2
    assert "invalid configuration" in res.stderr
    assert not request_log.exists()
    assert "TOKEN" not in res.stdout + res.stderr + state_file.read_text() + alert_log.read_text()


def test_watchdog_empty_bale_base_fails_closed(tmp_path):
    """An empty BALE_API_BASE never invokes curl."""
    bin_dir, mock_docker = _make_mock_bin(tmp_path, bot_running=False)
    mock_curl, request_log = _make_mock_curl(tmp_path)
    state_file = tmp_path / "watchdog_state.json"
    alert_log = tmp_path / "alerts.log"
    backups_dir = tmp_path / "backups"
    _create_sample_backup(backups_dir)
    env = _watchdog_env(tmp_path, mock_docker, mock_curl, state_file, alert_log, backups_dir)
    env.update(
        {"BALE_API_BASE": "", "BALE_ALERT_TOKEN": "TOKEN", "PATH": f"{bin_dir}:{env['PATH']}"}
    )
    res = subprocess.run(
        ["bash", str(WATCHDOG_SH)], cwd=str(REPO_ROOT), env=env, capture_output=True, text=True
    )
    assert res.returncode == 2
    assert not request_log.exists()
    assert "TOKEN" not in res.stdout + res.stderr + state_file.read_text() + alert_log.read_text()
