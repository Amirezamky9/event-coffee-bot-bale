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
