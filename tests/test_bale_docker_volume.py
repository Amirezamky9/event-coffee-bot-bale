"""Increment A keeps database storage outside the bot deployment runner."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
RUNNER = REPO_ROOT / "docker-run-bale.sh"


def test_bale_runner_is_bot_only_and_does_not_publish_db() -> None:
    content = RUNNER.read_text(encoding="utf-8")

    assert "bot-only" in content.lower()
    assert "evcoffee-bale-db" not in content
    assert "DB_NAME" not in content
    assert "docker network connect" not in content
    assert "docker volume rm" not in content
    assert "DB_PORT" not in content
    assert "-p " not in content


def test_bale_runner_uses_secure_env_file_only() -> None:
    content = RUNNER.read_text(encoding="utf-8")

    assert '--env-file "$RUNTIME_ENV"' in content
    assert "POSTGRES_PASSWORD" not in content
    assert "DATABASE_PASSWORD_ENCODED" not in content
    assert "DATABASE_URL=" not in content
    assert " -e " not in content


def _run_with_runtime_env(tmp_path: Path, runtime_env: Path) -> subprocess.CompletedProcess[str]:
    docker = tmp_path / "docker"
    calls = tmp_path / "calls"
    docker.write_text(
        f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "{calls}"\n',
        encoding="utf-8",
    )
    docker.chmod(0o755)
    git = tmp_path / "git"
    git.write_text(
        '#!/usr/bin/env bash\nif [ "$1" = status ]; then exit 0; fi\nexec /usr/bin/git "$@"\n',
        encoding="utf-8",
    )
    git.chmod(0o755)
    env = os.environ.copy()
    env.update(
        {
            "DOCKER": str(docker),
            "BALE_RUNTIME_ENV": str(runtime_env),
            "BALE_VERIFIED_SOURCE_SHA": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True
            ).strip(),
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
        }
    )
    return subprocess.run(
        ["bash", str(RUNNER), "up"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def test_bale_runner_validates_env_file_before_docker(tmp_path: Path) -> None:
    result = _run_with_runtime_env(tmp_path, tmp_path / "missing.env")

    assert result.returncode != 0
    assert "runtime env" in result.stderr.lower()
    assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize("mode", [0o000, 0o644, 0o640])
def test_bale_runner_rejects_insecure_or_unreadable_runtime_env(tmp_path: Path, mode: int) -> None:
    runtime_env = tmp_path / "runtime.env"
    runtime_env.write_text("BALE_BOT_TOKEN=placeholder\n", encoding="utf-8")
    runtime_env.chmod(mode)

    result = _run_with_runtime_env(tmp_path, runtime_env)

    assert result.returncode != 0
    assert "runtime env" in result.stderr.lower()
    assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize("mode", [0o400, 0o600])
def test_bale_runner_accepts_private_runtime_env_modes(tmp_path: Path, mode: int) -> None:
    runtime_env = tmp_path / "runtime.env"
    runtime_env.write_text("BALE_BOT_TOKEN=placeholder\n", encoding="utf-8")
    runtime_env.chmod(mode)

    result = _run_with_runtime_env(tmp_path, runtime_env)

    assert "runtime env permissions" not in result.stderr
    assert (tmp_path / "calls").exists()


def test_bale_runner_rejects_runtime_env_symlink(tmp_path: Path) -> None:
    target = tmp_path / "target.env"
    target.write_text("BALE_BOT_TOKEN=placeholder\n", encoding="utf-8")
    target.chmod(0o600)
    runtime_env = tmp_path / "runtime.env"
    runtime_env.symlink_to(target)

    result = _run_with_runtime_env(tmp_path, runtime_env)

    assert result.returncode != 0
    assert "regular file" in result.stderr
    assert not (tmp_path / "calls").exists()


def test_bale_runner_rejects_untrusted_runtime_env_owner(tmp_path: Path) -> None:
    if os.geteuid() != 0:
        pytest.skip("requires root to create an untrusted owner")
    runtime_env = tmp_path / "runtime.env"
    runtime_env.write_text("BALE_BOT_TOKEN=placeholder\n", encoding="utf-8")
    runtime_env.chmod(0o600)
    os.chown(runtime_env, 65534, -1)

    result = _run_with_runtime_env(tmp_path, runtime_env)

    assert result.returncode != 0
    assert "owner is not trusted" in result.stderr
    assert not (tmp_path / "calls").exists()


def test_bale_runner_down_removes_only_bot() -> None:
    content = RUNNER.read_text(encoding="utf-8")
    down = content.split("  down)", 1)[1].split("  logs)", 1)[0]

    assert '"$BOT_NAME"' in content
    assert "database" not in down.lower()
    assert "network" not in down.lower()
    assert "stop_bot" in down
    assert 'docker rm -f "$BOT_NAME"' in content
    assert "stop_bot()" in content
    assert "database" not in content.split("stop_bot()", 1)[1].split("case", 1)[0].lower()
    assert "network" not in content.split("stop_bot()", 1)[1].split("case", 1)[0].lower()


def test_bale_readme_describes_current_runner() -> None:
    content = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    assert "./docker-run-bale.sh up" in content
    assert "./docker-run-bale.sh down" in content
    assert "./docker-run.sh up" not in content
    assert "./docker-run.sh down" not in content


def test_bale_runner_never_logs_runtime_env_contents() -> None:
    content = RUNNER.read_text(encoding="utf-8")

    assert 'cat "$RUNTIME_ENV"' not in content
    assert 'source "$RUNTIME_ENV"' not in content
    assert "set -x" not in content
