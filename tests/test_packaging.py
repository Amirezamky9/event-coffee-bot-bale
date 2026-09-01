"""Packaging and clean-environment installation smoke tests."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def test_built_wheel_clean_install_and_independent_imports(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent

    # Build wheel and sdist into isolated temporary directory
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)

    build_cmd = [
        "uv",
        "build",
        "--out-dir",
        str(dist_dir),
    ]
    subprocess.run(build_cmd, cwd=repo_root, check=True, capture_output=True, text=True)

    wheels = list(dist_dir.glob("*.whl"))
    assert len(wheels) == 1, f"Expected 1 wheel, found: {wheels}"
    wheel_path = wheels[0]

    # Create an isolated clean virtual environment
    venv_dir = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True, capture_output=True)

    venv_python = venv_dir / "bin" / "python"

    # Install wheel into isolated clean venv (using uv pip install --python)
    install_cmd = ["uv", "pip", "install", "--python", str(venv_python), str(wheel_path)]
    subprocess.run(install_cmd, check=True, capture_output=True, text=True)

    # Verify independent imports of app.services.checkout, app.handlers, app.db
    # Run from an empty directory outside the repo so source checkout cannot be imported
    empty_dir = tmp_path / "empty_run"
    empty_dir.mkdir(parents=True, exist_ok=True)

    import_code = (
        "import app\n"
        "import app.db\n"
        "import app.handlers\n"
        "import app.services.checkout\n"
        "from app.db.models import Order, Product\n"
        "from app.handlers.customer import router as customer_router\n"
        "from app.services.checkout import commit_order, CartEmptyError\n"
        "assert hasattr(app.db, '__file__'), 'app.db must be package'\n"
        "assert hasattr(app.handlers, '__file__'), 'app.handlers must be package'\n"
        "assert hasattr(app.services.checkout, 'commit_order')\n"
        "print('CLEAN_IMPORT_OK')\n"
    )

    result = subprocess.run(
        [str(venv_python), "-c", import_code],
        cwd=empty_dir,
        capture_output=True,
        text=True,
        check=True,
    )

    assert "CLEAN_IMPORT_OK" in result.stdout


def test_backup_production_boundary_enforcement() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    backup_script = repo_root / "backup.sh"

    # In production without POSTGRES_PASSWORD, backup.sh must fail before docker check/mkdir
    res = subprocess.run(
        ["/usr/bin/env", "bash", str(backup_script)],
        cwd=repo_root,
        env={
            "APP_ENV": "production",
            "PATH": "/usr/bin:/bin",
            "DOCKER": "nonexistent_docker_binary",
        },
        capture_output=True,
        text=True,
    )
    assert res.returncode == 1
    assert "ERROR: POSTGRES_PASSWORD must be set when APP_ENV=production" in res.stderr
    # Must be secret-safe (no password leak)
    assert "event_dev_pw" not in res.stderr and "event_dev_pw" not in res.stdout


def test_docker_run_default_no_recursion(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    docker_run_script = repo_root / "docker-run.sh"

    # Create mock isolated docker executable that records invocation args to a log file and exits 0
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir(parents=True, exist_ok=True)
    log_file = tmp_path / "docker_calls.log"
    mock_docker = mock_bin / "docker"
    mock_docker.write_text(
        f"#!/usr/bin/env bash\n"
        f"echo \"$*\" >> \"{log_file}\"\n"
        f"exit 0\n"
    )
    mock_docker.chmod(0o755)

    # Run docker-run.sh up with default DOCKER (unspecified -> default DOCKER=docker)
    env = {
        "PATH": f"{mock_bin}:/usr/bin:/bin",
        "APP_ENV": "development",
    }

    res = subprocess.run(
        ["/usr/bin/env", "bash", str(docker_run_script), "up"],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )

    # Must not exit with 139 (SIGSEGV / infinite recursion)
    assert res.returncode != 139, f"docker-run.sh crashed with recursion: {res.returncode}"
    recorded_calls = log_file.read_text().splitlines() if log_file.exists() else []
    assert any("network inspect evcoffee-v2-net" in call for call in recorded_calls)
    # Secret-safe: dev password or env values must not be dumped
    assert "event_dev_pw" not in res.stderr and "event_dev_pw" not in res.stdout



