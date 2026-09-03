"""Bale runner must preserve PostgreSQL data across container replacement."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_bale_runner_mounts_named_db_volume_and_never_removes_it() -> None:
    content = (REPO_ROOT / "docker-run-bale.sh").read_text(encoding="utf-8")

    assert 'DB_VOLUME="evcoffee-bale-pgdata"' in content
    assert '"${DB_VOLUME}:/var/lib/postgresql/data"' in content
    assert "      --health-interval=10s " + "\\\n" in content
    assert "docker volume rm" not in content


def test_bale_runner_refuses_anonymous_volume_migration() -> None:
    content = (REPO_ROOT / "docker-run-bale.sh").read_text(encoding="utf-8")

    assert "preserve_existing_db_storage" in content
    assert "automatic anonymous-to-named migration is refused" in content
    assert 'preserve_existing_db_storage "$DB_NAME"' in content


def test_bale_runner_down_keeps_existing_db_container() -> None:
    content = (REPO_ROOT / "docker-run-bale.sh").read_text(encoding="utf-8")

    assert 'docker rm "$DB_NAME"' not in content
    assert "preserving $DB_NAME and its data volume" in content


def test_bale_readme_describes_current_runner_and_test_count() -> None:
    content = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    assert "uv run pytest tests/        # 445 tests" in content
    assert "./docker-run-bale.sh up" in content
    assert "./docker-run-bale.sh down" in content
    assert "./docker-run.sh up" not in content
    assert "./docker-run.sh down" not in content
    assert "tests/` | pytest suite (445 tests)" in content
    assert "docker-run-bale.sh" in content
    assert "docker-run.sh` uses" not in content


def test_bale_readme_documents_anonymous_volume_blocker() -> None:
    content = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    assert "anonymous" in content.lower()
    assert "backup" in content.lower()
    assert "operator" in content.lower()
    assert "bot-only" in content.lower()
    assert "database replacement" in content.lower()


def test_bale_runner_fails_closed_for_missing_production_password(tmp_path: Path) -> None:
    docker = tmp_path / "docker"
    calls = tmp_path / "calls"
    docker.write_text(
        f"#!/usr/bin/env bash\nprintf '%s\\n' \"$*\" >> {calls!s}\n", encoding="utf-8"
    )
    docker.chmod(0o755)

    import os
    import subprocess

    env = os.environ.copy()
    env.update({"DOCKER": str(docker), "APP_ENV": "production"})
    env.pop("POSTGRES_PASSWORD", None)
    result = subprocess.run(
        ["bash", str(REPO_ROOT / "docker-run-bale.sh"), "up"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert result.stderr == "ERROR: POSTGRES_PASSWORD must be set when APP_ENV=production\n"
    assert "event_dev_pw" not in result.stdout + result.stderr
    assert "event_dev_pw" not in (REPO_ROOT / "docker-run-bale.sh").read_text(encoding="utf-8")
    assert not calls.exists()


def test_bale_runner_validates_runtime_env_before_bot_replacement(tmp_path: Path) -> None:
    docker = tmp_path / "docker"
    calls = tmp_path / "calls"
    docker.write_text(
        f"#!/usr/bin/env bash\nprintf '%s\\n' \"$*\" >> {calls!s}\nexit 0\n", encoding="utf-8"
    )
    docker.chmod(0o755)

    import os
    import subprocess

    env = os.environ.copy()
    runtime_env = tmp_path / "runtime.env"
    runtime_env.write_text("BALE_BOT_TOKEN=placeholder\n", encoding="utf-8")
    runtime_env.chmod(0o600)
    env.update(
        {
            "DOCKER": str(docker),
            "APP_ENV": "development",
            "POSTGRES_PASSWORD": "local-only",
            "BALE_RUNTIME_ENV": str(runtime_env),
        }
    )
    runtime_env.unlink()

    # A missing runtime env must be rejected before Docker is invoked.

    result = subprocess.run(
        ["bash", str(REPO_ROOT / "docker-run-bale.sh"), "up"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "runtime env" in result.stderr.lower()
    assert not calls.exists()


def test_bale_runner_requires_explicit_sandbox_mode_for_injected_gateway() -> None:
    content = (REPO_ROOT / "app" / "handlers" / "customer.py").read_text(encoding="utf-8")
    assert "bale_payment_sandbox" in content
    assert "gateway is None" in content


def test_bale_runner_encodes_database_password_without_printing_it() -> None:
    content = (REPO_ROOT / "docker-run-bale.sh").read_text(encoding="utf-8")
    assert "urllib.parse" in content
    assert "quote" in content
    assert "DATABASE_PASSWORD_ENCODED" in content
    assert "echo.*PGPASSWORD" not in content


def test_bale_runner_uses_encoded_password_in_database_url() -> None:
    content = (REPO_ROOT / "docker-run-bale.sh").read_text(encoding="utf-8")

    assert "${DATABASE_PASSWORD_ENCODED}@${DB_NAME}:5432/${DB}" in content
    assert "${password_encoded}@${DB_NAME}:5432/${DB}" not in content


def test_bale_runner_rejects_unsafe_runtime_env_mode_before_docker(tmp_path: Path) -> None:
    docker = tmp_path / "docker"
    calls = tmp_path / "calls"
    docker.write_text(
        f"#!/usr/bin/env bash\nprintf '%s\\n' \"$*\" >> {calls!s}\n", encoding="utf-8"
    )
    docker.chmod(0o755)
    runtime_env = tmp_path / "runtime.env"
    runtime_env.write_text("BALE_BOT_TOKEN=placeholder\n", encoding="utf-8")
    runtime_env.chmod(0o644)

    import os
    import subprocess

    env = os.environ.copy()
    env.update(
        {
            "DOCKER": str(docker),
            "APP_ENV": "development",
            "POSTGRES_PASSWORD": "local-only",
            "BALE_RUNTIME_ENV": str(runtime_env),
        }
    )
    result = subprocess.run(
        ["bash", str(REPO_ROOT / "docker-run-bale.sh"), "up"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "permissions" in result.stderr.lower()
    assert not calls.exists()


def test_bale_runner_passes_encoded_database_url_to_bot_without_raw_password(
    tmp_path: Path,
) -> None:
    docker = tmp_path / "docker"
    calls = tmp_path / "calls"
    docker.write_text(
        f"""#!/usr/bin/env bash
printf '%s\\n' "$*" >> {calls!s}
case "$1 $2" in
  "network inspect") exit 1 ;;
  "network create") exit 0 ;;
  "container inspect") exit 1 ;;
  "build") exit 0 ;;
  "run") exit 0 ;;
  "ps") exit 0 ;;
  *) exit 0 ;;
esac
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    runtime_env = tmp_path / "runtime.env"
    runtime_env.write_text("BALE_BOT_TOKEN=placeholder\n", encoding="utf-8")
    runtime_env.chmod(0o600)

    import os
    import subprocess

    raw_password = "p@ss:word/with?chars"
    encoded_password = "p%40ss%3Aword%2Fwith%3Fchars"
    env = os.environ.copy()
    env.update(
        {
            "DOCKER": str(docker),
            "APP_ENV": "development",
            "POSTGRES_PASSWORD": raw_password,
            "BALE_RUNTIME_ENV": str(runtime_env),
        }
    )
    result = subprocess.run(
        ["bash", str(REPO_ROOT / "docker-run-bale.sh"), "up"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    bot_runs = [
        line for line in calls.read_text(encoding="utf-8").splitlines() if "--env-file" in line
    ]
    assert bot_runs
    assert encoded_password in bot_runs[-1]
    assert raw_password not in bot_runs[-1]


def test_bale_runner_reconnects_existing_db_and_uses_pg_isready_without_healthcheck(
    tmp_path: Path,
) -> None:
    docker = tmp_path / "docker"
    calls = tmp_path / "calls"
    docker.write_text(
        f"""#!/usr/bin/env bash
printf '%s\\n' "$*" >> {calls!s}
_rt="{{{{.State.Running}}}}"
_hs="{{{{.State.Health.Status}}}}"
if [ "$1 $2 $3 $4" = "inspect -f $_rt evcoffee-bale-db" ]; then
  printf 'false\\n'; exit 0
fi
if [ "$1 $2 $3 $4" = "inspect -f $_hs evcoffee-bale-db" ]; then
  printf 'none\\n'; exit 0
fi
if [ "$1 $2" = "container inspect" ]; then
  case "$3" in
    evcoffee-bale-bot) exit 1 ;;
    evcoffee-bale-db) exit 0 ;;
  esac
fi
if [ "$1 $2" = "network inspect" ]; then
  if [ "$3" = "evcoffee-bale-net" ] && [ "$4" = "-f" ]; then printf '{{}}\\n'; else exit 0; fi
fi
if [ "$1 $2" = "inspect -f" ] && [ "$4" = "evcoffee-bale-db" ]; then
  printf 'volume|evcoffee-bale-pgdata|/var/lib/docker/volumes/evcoffee-bale-pgdata\\n'
  exit 0
fi
if [ "$1 $2" = "exec evcoffee-bale-db" ]; then exit 0; fi
exit 0
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    runtime_env = tmp_path / "runtime.env"
    runtime_env.write_text("BALE_BOT_TOKEN=placeholder\n", encoding="utf-8")
    runtime_env.chmod(0o600)

    import os
    import subprocess

    env = os.environ.copy()
    env.update(
        {
            "DOCKER": str(docker),
            "APP_ENV": "development",
            "POSTGRES_PASSWORD": "local-only",
            "BALE_RUNTIME_ENV": str(runtime_env),
        }
    )
    result = subprocess.run(
        ["bash", str(REPO_ROOT / "docker-run-bale.sh"), "up"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    calls_text = calls.read_text(encoding="utf-8")
    assert result.returncode != 0
    assert "network connect evcoffee-bale-net evcoffee-bale-db" in calls_text
    assert "exec evcoffee-bale-db pg_isready -U event -d event" in calls_text


def test_bale_runner_returns_failure_when_bot_health_times_out(tmp_path: Path) -> None:
    docker = tmp_path / "docker"
    calls = tmp_path / "calls"
    docker.write_text(
        f"""#!/usr/bin/env bash
printf '%s\\n' "$*" >> {calls!s}
if [ "$1 $2" = "network inspect" ]; then exit 1; fi
if [ "$1 $2" = "container inspect" ]; then exit 1; fi
if [ "$1 $2" = "inspect -f" ] && [ "$4" = "evcoffee-bale-db" ]; then printf 'none\\n'; exit 0; fi
if [ "$1 $2" = "exec evcoffee-bale-db" ]; then exit 0; fi
if [ "$1 $2" = "inspect -f" ] && [ "$4" = "evcoffee-bale-bot" ]; then
  printf 'unhealthy\\n'; exit 0
fi
exit 0
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    sleep = fake_bin / "sleep"
    sleep.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    sleep.chmod(0o755)
    runtime_env = tmp_path / "runtime.env"
    runtime_env.write_text("BALE_BOT_TOKEN=placeholder\n", encoding="utf-8")
    runtime_env.chmod(0o600)

    import os
    import subprocess

    env = os.environ.copy()
    env.update(
        {
            "DOCKER": str(docker),
            "PATH": f"{fake_bin}:{env['PATH']}",
            "APP_ENV": "development",
            "POSTGRES_PASSWORD": "local-only",
            "BALE_RUNTIME_ENV": str(runtime_env),
        }
    )
    result = subprocess.run(
        ["bash", str(REPO_ROOT / "docker-run-bale.sh"), "up"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "did not become healthy" in result.stderr
    assert "is healthy" not in result.stdout
