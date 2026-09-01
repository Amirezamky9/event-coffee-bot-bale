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
