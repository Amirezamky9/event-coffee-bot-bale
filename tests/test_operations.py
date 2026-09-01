"""Operational and infrastructure script test suite."""

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_dockerfile_syntax_and_structure() -> None:
    dockerfile_path = REPO_ROOT / "Dockerfile"
    assert dockerfile_path.exists()
    content = dockerfile_path.read_text(encoding="utf-8")
    assert "FROM python:3.12-slim AS builder" in content
    assert "FROM python:3.12-slim AS runtime" in content
    assert "appuser" in content
    assert "8081" in content
    assert 'CMD ["python", "-m", "app.bot"]' in content


def test_docker_run_script_executable_and_syntax() -> None:
    docker_run_path = REPO_ROOT / "docker-run.sh"
    assert docker_run_path.exists()
    content = docker_run_path.read_text(encoding="utf-8")
    assert "bale-coffee-net" in content
    assert "bale-coffee-db" in content
    assert "bale-coffee-bot" in content
    assert "15440" in content
    assert "8081" in content

    res = subprocess.run(["bash", "-n", str(docker_run_path)], capture_output=True, text=True)
    assert res.returncode == 0, f"docker-run.sh bash syntax error: {res.stderr}"


def test_backup_script_syntax_and_options() -> None:
    backup_path = REPO_ROOT / "backup.sh"
    assert backup_path.exists()
    content = backup_path.read_text(encoding="utf-8")
    assert "balecoffee" in content
    assert "BACKUP_VALIDATED_LOCAL" in content
    assert "ENCRYPTION_SUCCESS" in content
    assert "gdrive_sync" not in content
    assert "GDRIVE_SYNC_ENABLED" not in content

    res = subprocess.run(["bash", "-n", str(backup_path)], capture_output=True, text=True)
    assert res.returncode == 0, f"backup.sh bash syntax error: {res.stderr}"


def test_ci_workflow_structure() -> None:
    ci_path = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    assert ci_path.exists()
    content = ci_path.read_text(encoding="utf-8")
    assert "uv sync" in content
    assert "ruff check" in content
    assert "mypy" in content
    assert "pytest" in content
