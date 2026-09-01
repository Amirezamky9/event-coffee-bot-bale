"""Tests for Dockerfile HEALTHCHECK and docker-run.sh command construction and safety."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_dockerfile_healthcheck_present():
    dockerfile_path = REPO_ROOT / "Dockerfile"
    assert dockerfile_path.exists()
    content = dockerfile_path.read_text(encoding="utf-8")
    assert "HEALTHCHECK" in content
    assert "app.health_probe" in content
    assert "--interval=" in content
    assert "--timeout=" in content
    assert "--retries=" in content


def test_docker_run_script_syntax():
    script_path = REPO_ROOT / "docker-run.sh"
    assert script_path.exists()
    res = subprocess.run(["bash", "-n", str(script_path)], capture_output=True, text=True)
    assert res.returncode == 0, f"bash -n failed: {res.stderr}"


def test_docker_run_has_restart_policy_for_all_services():
    script_path = REPO_ROOT / "docker-run.sh"
    content = script_path.read_text(encoding="utf-8")
    # Both DB and bot should specify --restart unless-stopped
    assert content.count("--restart unless-stopped") >= 2


def test_docker_run_has_db_healthcheck_flag():
    script_path = REPO_ROOT / "docker-run.sh"
    content = script_path.read_text(encoding="utf-8")
    # DB container should have pg_isready healthcheck
    assert "pg_isready" in content
    assert "--health-cmd" in content


def test_docker_run_has_labels():
    script_path = REPO_ROOT / "docker-run.sh"
    content = script_path.read_text(encoding="utf-8")
    assert "org.opencontainers.image.source" in content or "com.eventcoffee.service" in content
    assert "git" in content.lower() or "rev" in content.lower()


def test_docker_run_preserves_pgdata_volume():
    script_path = REPO_ROOT / "docker-run.sh"
    content = script_path.read_text(encoding="utf-8")
    assert "evcoffee-v2-pgdata:/var/lib/postgresql/data" in content


def test_docker_run_mock_execution(tmp_path):
    """Run docker-run.sh up with a mock docker binary that logs all invocations."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    log_file = tmp_path / "docker_calls.log"

    mock_docker.write_text(
        f"""#!/usr/bin/env bash
echo "$@" >> "{log_file}"
if [ "$1" = "network" ] && [ "$2" = "inspect" ]; then
    exit 0
fi
if [ "$1" = "container" ] && [ "$2" = "inspect" ]; then
    exit 1
fi
if [ "$1" = "inspect" ]; then
    echo "false"
    exit 0
fi
if [ "$1" = "exec" ]; then
    exit 0
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    fake_env = tmp_path / ".env"
    fake_env.write_text("BALE_BOT_TOKEN=123456:fake_token\n", encoding="utf-8")

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)

    # Run with fake .env in tmp_path or ensure REPO_ROOT has .env
    script_path = REPO_ROOT / "docker-run.sh"

    # We can pass DOCKER env var to docker-run.sh
    # Note: docker-run.sh checks for .env in its working directory ($(dirname "$0"))
    # If .env does not exist in REPO_ROOT, we can skip or create a temporary .env check
    repo_env = REPO_ROOT / ".env"
    created_repo_env = False
    if not repo_env.exists():
        repo_env.write_text("BALE_BOT_TOKEN=123456:fake_token\n", encoding="utf-8")
        created_repo_env = True

    try:
        res = subprocess.run(
            ["bash", str(script_path), "up"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"docker-run.sh failed: stdout={res.stdout} stderr={res.stderr}"
    finally:
        if created_repo_env and repo_env.exists():
            repo_env.unlink()

    calls = log_file.read_text(encoding="utf-8")
    # Verify DB run called with healthcheck, labels, unless-stopped
    assert "postgres:16-alpine" in calls
    assert "--restart unless-stopped" in calls
    assert "--health-cmd" in calls
    # Verify bot run called with labels, unless-stopped
    assert "evcoffee-v2-bot" in calls


def test_docker_run_converges_existing_db_restart_policy(tmp_path):
    """If DB container exists, update its restart policy via `docker update`."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    log_file = tmp_path / "docker_calls.log"

    mock_docker.write_text(
        f"""#!/usr/bin/env bash
echo "$@" >> "{log_file}"
if [ "$1" = "network" ] && [ "$2" = "inspect" ]; then
    exit 0
fi
if [ "$1" = "container" ] && [ "$2" = "inspect" ]; then
    exit 0 # container exists
fi
if [ "$1" = "inspect" ] && [ "$2" = "-f" ] && [[ "$3" == *"Healthcheck"* ]]; then
    # Return null healthcheck for existing container
    echo "null"
    exit 0
fi
if [ "$1" = "inspect" ] && [ "$2" = "-f" ] && [[ "$3" == *"RestartPolicy"* ]]; then
    # Return restart policy
    echo "no"
    exit 0
fi
if [ "$1" = "inspect" ] && [ "$2" = "-f" ] && [[ "$3" == *"Running"* ]]; then
    echo "true"
    exit 0
fi
if [ "$1" = "exec" ]; then
    exit 0
fi
if [ "$1" = "update" ]; then
    exit 0
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)

    script_path = REPO_ROOT / "docker-run.sh"

    repo_env = REPO_ROOT / ".env"
    created_repo_env = False
    if not repo_env.exists():
        repo_env.write_text("BALE_BOT_TOKEN=123456:fake_token\n", encoding="utf-8")
        created_repo_env = True

    try:
        res = subprocess.run(
            ["bash", str(script_path), "up"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"docker-run.sh failed: stdout={res.stdout} stderr={res.stderr}"
    finally:
        if created_repo_env and repo_env.exists():
            repo_env.unlink()

    calls = log_file.read_text(encoding="utf-8")
    assert "update --restart unless-stopped evcoffee-v2-db" in calls
    # Should output actionable notice or warning that docker cannot update healthcheck
    assert "cannot update healthcheck" in res.stdout.lower() or "healthcheck" in res.stdout.lower()


def test_docker_run_bot_safe_replacement_flag(tmp_path):
    """In check/status mode, inspect container state non-destructively without recreate."""
    mock_bin_dir = tmp_path / "bin"
    mock_bin_dir.mkdir()
    mock_docker = mock_bin_dir / "docker"
    log_file = tmp_path / "docker_calls.log"

    mock_docker.write_text(
        f"""#!/usr/bin/env bash
echo "$@" >> "{log_file}"
if [ "$1" = "network" ] && [ "$2" = "inspect" ]; then
    exit 0
fi
if [ "$1" = "container" ] && [ "$2" = "inspect" ]; then
    exit 0
fi
if [ "$1" = "inspect" ] && [ "$2" = "-f" ] && [[ "$3" == *"RestartPolicy"* ]]; then
    echo "unless-stopped"
    exit 0
fi
if [ "$1" = "inspect" ] && [ "$2" = "-f" ] && [[ "$3" == *"Running"* ]]; then
    echo "true"
    exit 0
fi
if [ "$1" = "inspect" ] && [ "$2" = "-f" ] && [[ "$3" == *"Healthcheck"* ]]; then
    echo "map[Test:[CMD-SHELL python -m app.health_probe]]"
    exit 0
fi
if [ "$1" = "exec" ]; then
    exit 0
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)

    env = os.environ.copy()
    env["PATH"] = f"{mock_bin_dir}:{env['PATH']}"
    env["DOCKER"] = str(mock_docker)

    script_path = REPO_ROOT / "docker-run.sh"

    repo_env = REPO_ROOT / ".env"
    created_repo_env = False
    if not repo_env.exists():
        repo_env.write_text("BALE_BOT_TOKEN=123456:fake_token\n", encoding="utf-8")
        created_repo_env = True

    try:
        # Running check command
        res = subprocess.run(
            ["bash", str(script_path), "check"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"check failed: stdout={res.stdout} stderr={res.stderr}"
    finally:
        if created_repo_env and repo_env.exists():
            repo_env.unlink()

    calls = log_file.read_text(encoding="utf-8")
    assert "rm -f evcoffee-v2-bot" not in calls
    assert "build -t" not in calls
