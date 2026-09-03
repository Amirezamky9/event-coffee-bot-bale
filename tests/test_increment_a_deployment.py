"""Execution tests for the Increment A bot-only deployment runner."""

from __future__ import annotations

import json
import os
import subprocess
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
RUNNER = REPO_ROOT / "docker-run-bale.sh"
DOCKERFILE = REPO_ROOT / "Dockerfile"

MOCK_DOCKER = r"""#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

state = Path(os.environ["MOCK_STATE"])
calls = Path(os.environ["MOCK_CALLS"])
state.mkdir(exist_ok=True)
mode = os.environ.get("MOCK_MODE", "success")
mode_file = state / "mode"
if mode_file.exists():
    mode = mode_file.read_text(encoding="utf-8")

if mode == "cleanup_fail":
    mode = "cleanup_fail"


def log(args):
    with calls.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(args) + "\n")

def path(name):
    return state / ("container-" + name)

def image_path(name):
    return state / ("image-" + name.replace("/", "_"))

def load(name):
    with path(name).open(encoding="utf-8") as stream:
        return json.load(stream)

def save(name, value):
    with path(name).open("w", encoding="utf-8") as stream:
        json.dump(value, stream)

def exists(name):
    return path(name).exists()

def output_inspect(fmt, name):
    if image_path(name).exists():
        value = json.loads(image_path(name).read_text(encoding="utf-8"))
        if "revision" in fmt:
            print(value.get("revision", ""))
        elif "source" in fmt:
            print(value.get("source", ""))
        return 0
    if not exists(name):
        return 1
    value = load(name)
    if fmt == "{{json .NetworkSettings.Networks}}":
        print(json.dumps({value.get("network", ""): {}}))
    elif fmt == "{{json .HostConfig.PortBindings}}":
        print(json.dumps(value.get("ports", {})))
    elif fmt == "{{.State.Running}}":
        print(str(value["running"]).lower())
    elif fmt == "{{.State.Health.Status}}":
        print(value["health"])
    elif fmt == "{{.RestartCount}}":
        print(value["restarts"])
    elif "revision" in fmt:
        print(value.get("labels", {}).get("org.opencontainers.image.revision", ""))
    elif ".Mounts" in fmt:
        print(value.get("mount", ""))
    elif ".NetworkSettings.Networks" in fmt:
        print(json.dumps({value.get("network", ""): {}}))
    elif ".HostConfig.PortBindings" in fmt:
        print(json.dumps(value.get("ports", {})))
    else:
        return 1
    return 0


args = sys.argv[1:]
log(args)
if not args:
    raise SystemExit(1)
command = args[0]
if command == "network" and args[1] == "inspect":
    raise SystemExit(0 if (state / "network").exists() else 1)
if command == "network" and args[1] == "create":
    (state / "network").touch()
    raise SystemExit(0)
if command == "container" and args[1] == "inspect":
    raise SystemExit(0 if exists(args[2]) else 1)
if command == "inspect":
    raise SystemExit(output_inspect(args[2], args[3]))
if command == "build":
    if mode == "build_fail":
        raise SystemExit(1)
    tag = args[args.index("-t") + 1]
    build_arg = args[args.index("--build-arg") + 1]
    revision = build_arg.split("=", 1)[1]
    labels = {"revision": revision, "source": "https://github.com/Amirezamky9/event-coffee-bot-bale"}
    if mode == "missing_source_label":
        labels.pop("source")
    if mode == "missing_revision_label":
        labels.pop("revision")
    if mode == "mismatched_source_label":
        labels["source"] = "https://example.invalid/wrong"
    if mode == "mismatched_revision_label":
        labels["revision"] = "f" * 40
    image_path(tag).write_text(json.dumps(labels), encoding="utf-8")  # independent image metadata
    raise SystemExit(0)
if command == "run":
    name = args[args.index("--name") + 1]
    labels = {}
    for index, arg in enumerate(args):
        if arg == "--label":
            key, value = args[index + 1].split("=", 1)
            labels[key] = value
    value = {
        "running": True,
        "health": "unhealthy" if mode == "readiness_fail" else "healthy",
        "restarts": 1 if mode == "stability_fail" else 0,
        "image": args[-1],
        "network": args[args.index("--network") + 1],
        "restart": args[args.index("--restart") + 1],
        "env_file": args[args.index("--env-file") + 1],
        "labels": labels,
    }
    if mode == "run_fail":
        save(name, value)
        raise SystemExit(1)
    save(name, value)
    raise SystemExit(0)
if command == "stop":
    if mode == "stop_fail":
        raise SystemExit(1)
    value = load(args[1])
    value["running"] = False
    save(args[1], value)
    raise SystemExit(0)
if command == "start":
    value = load(args[1])
    value["running"] = True
    save(args[1], value)
    raise SystemExit(0)
if command == "rename":
    old, new = args[1], args[2]
    failure = state / ("rename-failure-" + new)
    if (
        (new == "evcoffee-bale-bot-rollback" and mode == "old_handover_fail")
        or (new == "evcoffee-bale-bot" and mode == "new_handover_fail")
    ) and not failure.exists():
        failure.touch()
        raise SystemExit(1)
    value = load(old)
    path(old).unlink()
    save(new, value)
    raise SystemExit(0)
if command == "rm":
    name = args[-1]
    if mode == "rollback_fail" and name in {
        "evcoffee-bale-bot-candidate",
        "evcoffee-bale-bot-rollback",
    }:
        raise SystemExit(1)
    if mode == "cleanup_fail" and name == "evcoffee-bale-bot-rollback":
        raise SystemExit(1)
    if exists(name):
        path(name).unlink()
    raise SystemExit(0)
"""


def _runtime_env(tmp_path: Path) -> Path:
    runtime_env = tmp_path / "runtime.env"
    runtime_env.write_text("DATABASE_URL=redacted\nBALE_BOT_TOKEN=redacted\n", encoding="utf-8")
    runtime_env.chmod(0o600)
    return runtime_env


def _mock_docker(
    tmp_path: Path,
    mode: str = "success",
    old: bool = False,
    old_running: bool = True,
) -> tuple[Path, Path, Path]:
    state = tmp_path / "state"
    state.mkdir()
    (state / "mode").write_text(mode, encoding="utf-8")
    calls = tmp_path / "calls"
    docker = tmp_path / "docker"
    docker.write_text(textwrap.dedent(MOCK_DOCKER), encoding="utf-8")
    docker.chmod(0o755)
    (state / "network").touch()
    if old:
        (state / "container-evcoffee-bale-bot").write_text(
            json.dumps(
                {
                    "running": old_running,
                    "health": "healthy",
                    "restarts": 0,
                    "image": "evcoffee-bale-bot:prior",
                    "network": "evcoffee-bale-net",
                    "restart": "unless-stopped",
                    "env_file": "/secure/runtime.env",
                    "labels": {"org.opencontainers.image.revision": "prior-sha"},
                }
            ),
            encoding="utf-8",
        )
    (state / "container-evcoffee-bale-db").write_text(
        json.dumps(
            {
                "running": True,
                "health": "healthy",
                "restarts": 0,
                "network": "evcoffee-bale-net",
                "mount": "volume||/var/lib/docker/volumes/anonymous",
                "ports": {},
            }
        ),
        encoding="utf-8",
    )
    return docker, state, calls


def _run_command(
    tmp_path: Path,
    docker: Path,
    state: Path,
    calls: Path,
    command: str,
    **extra: str,
) -> subprocess.CompletedProcess[str]:
    git = tmp_path / "git"
    git.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "$1" = status ]; then\n'
        "  [ \"${MOCK_GIT_DIRTY:-}\" = 1 ] && printf ' M dirty\\n'\n"
        "  exit 0\n"
        "fi\n"
        'exec /usr/bin/git "$@"\n',
        encoding="utf-8",
    )
    git.chmod(0o755)
    env = os.environ.copy()
    env.update(
        {
            "DOCKER": str(docker),
            "MOCK_STATE": str(state),
            "MOCK_CALLS": str(calls),
            "BALE_RUNTIME_ENV": str(_runtime_env(tmp_path)),
            "BALE_DEPLOY_LOCK": str(tmp_path / "deploy.lock"),
            "PATH": f"{tmp_path}:{env['PATH']}",
            **extra,
        }
    )
    sleep = tmp_path / "sleep"
    sleep.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    sleep.chmod(0o755)
    return subprocess.run(
        ["bash", str(RUNNER), command],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def _run_with_env(
    tmp_path: Path, docker: Path, state: Path, calls: Path, **extra: str
) -> subprocess.CompletedProcess[str]:
    return _run_command(tmp_path, docker, state, calls, "up", **extra)


def test_verified_sha_does_not_bypass_dirty_tree(tmp_path: Path) -> None:
    docker, state, calls = _mock_docker(tmp_path, old=True)
    result = _run_with_env(tmp_path, docker, state, calls, MOCK_GIT_DIRTY="1")
    assert result.returncode != 0
    assert "dirty" in result.stderr.lower()
    assert not any(call[0] == "build" for call in _calls(calls))


def test_verified_sha_must_match_current_head(tmp_path: Path) -> None:
    docker, state, calls = _mock_docker(tmp_path, old=True)
    result = _run_with_env(tmp_path, docker, state, calls, BALE_VERIFIED_SOURCE_SHA="f" * 40)
    assert result.returncode != 0
    assert "head" in result.stderr.lower() or "provenance" in result.stderr.lower()
    assert not any(call[0] == "build" for call in _calls(calls))


@pytest.mark.parametrize("host_ip", ["0.0.0.0", "", "::", "10.0.0.1", "127.0.0.1.example"])
def test_database_non_loopback_host_publication_fails_closed(tmp_path: Path, host_ip: str) -> None:
    docker, state, calls = _mock_docker(tmp_path, old=True)
    (state / "container-evcoffee-bale-db").write_text(
        json.dumps(
            {
                "running": True,
                "health": "healthy",
                "restarts": 0,
                "network": "evcoffee-bale-net",
                "mount": "volume||/var/lib/docker/volumes/anonymous",
                "ports": {"5432/tcp": [{"HostIp": host_ip, "HostPort": "15440"}]},
            }
        ),
        encoding="utf-8",
    )
    result = _run(tmp_path, docker, state, calls)
    assert result.returncode != 0
    assert "loopback" in result.stderr.lower()
    assert not any(call[0] == "build" for call in _calls(calls))


def test_loopback_database_host_publication_is_allowed(tmp_path: Path) -> None:
    docker, state, calls = _mock_docker(tmp_path, old=True)
    (state / "container-evcoffee-bale-db").write_text(
        json.dumps(
            {
                "running": True,
                "health": "healthy",
                "restarts": 0,
                "network": "evcoffee-bale-net",
                "mount": "volume||/var/lib/docker/volumes/anonymous",
                "ports": {"5432/tcp": [{"HostIp": "127.0.0.2", "HostPort": "15440"}]},
            }
        ),
        encoding="utf-8",
    )
    result = _run(tmp_path, docker, state, calls)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("command", ["up", "down"])
def test_deployment_commands_use_shared_lock(tmp_path: Path, command: str) -> None:
    docker, state, calls = _mock_docker(tmp_path, old=True)
    lock = tmp_path / "deploy.lock"
    lock.touch()
    holder = subprocess.Popen(["flock", str(lock), "sleep", "2"])
    try:
        result = _run_command(tmp_path, docker, state, calls, command)
    finally:
        holder.terminate()
        holder.wait()
    assert result.returncode != 0
    assert "already running" in result.stderr.lower() or "lock" in result.stderr.lower()


def test_stopped_prior_bot_remains_stopped_after_successful_deploy(tmp_path: Path) -> None:
    docker, state, calls = _mock_docker(tmp_path, old=True, old_running=False)
    result = _run(tmp_path, docker, state, calls)
    assert result.returncode == 0, result.stderr
    bot = json.loads((state / "container-evcoffee-bale-bot").read_text(encoding="utf-8"))
    assert bot["running"] is True
    assert not any(call[:2] == ["start", "evcoffee-bale-bot"] for call in _calls(calls))


def test_new_handover_failure_restores_running_prior_and_terminates_candidate(
    tmp_path: Path,
) -> None:
    docker, state, calls = _mock_docker(tmp_path, mode="new_handover_fail", old=True)
    result = _run(tmp_path, docker, state, calls)
    assert result.returncode != 0
    prior = _old_config(state)
    assert prior["image"] == "evcoffee-bale-bot:prior"
    assert prior["running"] is True
    assert not (state / "container-evcoffee-bale-bot-candidate").exists()


def test_handover_failure_preserves_stopped_prior_and_terminates_candidate(tmp_path: Path) -> None:
    docker, state, calls = _mock_docker(
        tmp_path, mode="new_handover_fail", old=True, old_running=False
    )
    before = _old_config(state)
    result = _run(tmp_path, docker, state, calls)
    assert result.returncode != 0
    assert _old_config(state) == before
    assert not (state / "container-evcoffee-bale-bot-candidate").exists()
    assert not (state / "container-evcoffee-bale-bot-rollback").exists()
    assert not any(call[:2] == ["start", "evcoffee-bale-bot"] for call in _calls(calls))


def test_missing_image_label_fails_before_old_bot_stop(tmp_path: Path) -> None:
    docker, state, calls = _mock_docker(tmp_path, mode="missing_source_label", old=True)
    result = _run(tmp_path, docker, state, calls)
    assert result.returncode != 0
    assert not any(call[:2] == ["stop", "evcoffee-bale-bot"] for call in _calls(calls))


@pytest.mark.parametrize("mode", ["mismatched_source_label", "mismatched_revision_label"])
def test_mismatched_image_label_fails_closed(tmp_path: Path, mode: str) -> None:
    docker, state, calls = _mock_docker(tmp_path, mode=mode, old=True)
    result = _run(tmp_path, docker, state, calls)
    assert result.returncode != 0
    assert "label" in result.stderr.lower()


def test_no_prior_bot_fails_closed(tmp_path: Path) -> None:
    docker, state, calls = _mock_docker(tmp_path)
    result = _run(tmp_path, docker, state, calls)
    assert result.returncode != 0
    assert "prior bot" in result.stderr.lower()


def test_missing_network_fails_without_creation(tmp_path: Path) -> None:
    docker, state, calls = _mock_docker(tmp_path)
    (state / "network").unlink()
    result = _run(tmp_path, docker, state, calls)
    assert result.returncode != 0
    assert not any(call[:2] == ["network", "create"] for call in _calls(calls))


def test_lock_collision_fails_closed(tmp_path: Path) -> None:
    docker, state, calls = _mock_docker(tmp_path, old=True)
    lock = tmp_path / "deploy.lock"
    lock.touch()
    holder = subprocess.Popen(["flock", str(lock), "sleep", "2"])
    try:
        result = _run_with_env(tmp_path, docker, state, calls)
    finally:
        holder.terminate()
        holder.wait()
    assert result.returncode != 0
    assert "already running" in result.stderr.lower() or "lock" in result.stderr.lower()


def test_symlink_lock_target_is_preserved_and_deployment_is_blocked(tmp_path: Path) -> None:
    docker, state, calls = _mock_docker(tmp_path, old=True)
    target = tmp_path / "important.data"
    original = b"must not be truncated"
    target.write_bytes(original)
    lock = tmp_path / "deploy.lock"
    lock.symlink_to(target)

    result = _run_command(
        tmp_path,
        docker,
        state,
        calls,
        "down",
        BALE_DEPLOY_LOCK=str(lock),
    )

    assert result.returncode != 0
    assert target.read_bytes() == original
    assert lock.is_symlink()
    assert not calls.exists()


def _run(
    tmp_path: Path, docker: Path, state: Path, calls: Path
) -> subprocess.CompletedProcess[str]:
    return _run_with_env(
        tmp_path,
        docker,
        state,
        calls,
        BALE_VERIFIED_SOURCE_SHA=subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True
        ).strip(),
    )


def _calls(calls: Path) -> list[list[str]]:
    if not calls.exists():
        return []
    return [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]


def _old_config(state: Path) -> dict[str, object]:
    return json.loads((state / "container-evcoffee-bale-bot").read_text(encoding="utf-8"))


def test_bale_provenance_uses_full_sha_and_oci_labels() -> None:
    runner = RUNNER.read_text(encoding="utf-8")
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")

    assert "git rev-parse --verify HEAD^{commit}" in runner
    assert "git rev-parse --short" not in runner
    assert '--build-arg "VCS_REF=${git_rev}"' in runner
    assert "org.opencontainers.image.source=" in dockerfile
    assert 'org.opencontainers.image.revision="${VCS_REF}"' in dockerfile


def test_docker_label_readback_matches_exact_git_sha(tmp_path: Path) -> None:
    docker, state, calls = _mock_docker(tmp_path, old=True)
    result = _run(tmp_path, docker, state, calls)
    assert result.returncode == 0, result.stderr
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True).strip()
    image = f"evcoffee-bale-bot:{sha}"
    readback = subprocess.check_output(
        [
            str(docker),
            "inspect",
            "-f",
            '{{index .Config.Labels "org.opencontainers.image.revision"}}',
            image,
        ],
        env={**os.environ, "MOCK_STATE": str(state), "MOCK_CALLS": str(calls)},
        text=True,
    ).strip()
    assert readback == sha


def test_existing_database_volume_and_port_are_untouched(tmp_path: Path) -> None:
    docker, state, calls = _mock_docker(tmp_path, old=True)

    db = {
        "running": True,
        "health": "healthy",
        "restarts": 0,
        "image": "postgres:16-alpine",
        "network": "evcoffee-bale-net",
        "port": "15440:5432",
        "mount": "volume|evcoffee-bale-pgdata|/var/lib/docker/volumes/evcoffee-bale-pgdata",
    }
    (state / "container-evcoffee-bale-db").write_text(json.dumps(db), encoding="utf-8")
    result = _run(tmp_path, docker, state, calls)
    assert result.returncode == 0, result.stderr
    assert json.loads((state / "container-evcoffee-bale-db").read_text(encoding="utf-8")) == db
    calls_data = _calls(calls)
    assert any("evcoffee-bale-db" in arg for call in calls_data for arg in call)
    assert all(
        call[0] not in {"rm", "stop", "start", "rename"} or "evcoffee-bale-db" not in call
        for call in calls_data
    )
    assert all("--volume" not in call and "-v" not in call for call in calls_data)
    assert all("15440:5432" not in call for call in calls_data)
    assert all("-p" not in call for call in calls_data)


@pytest.mark.parametrize("mode", ["readiness_fail", "stability_fail", "run_fail"])
def test_candidate_failure_restores_previous_bot_configuration(tmp_path: Path, mode: str) -> None:
    docker, state, calls = _mock_docker(tmp_path, mode=mode, old=True)
    before = _old_config(state)
    result = _run(tmp_path, docker, state, calls)
    assert result.returncode != 0
    assert _old_config(state) == before
    assert not (state / "container-evcoffee-bale-bot-candidate").exists()
    assert not (state / "container-evcoffee-bale-bot-rollback").exists()


@pytest.mark.parametrize("mode", ["old_handover_fail", "new_handover_fail", "cleanup_fail"])
def test_handover_failure_restores_previous_bot_configuration(tmp_path: Path, mode: str) -> None:
    docker, state, calls = _mock_docker(tmp_path, mode=mode, old=True)
    before = _old_config(state)
    result = _run(tmp_path, docker, state, calls)
    assert result.returncode != 0
    assert _old_config(state) == before
    assert not (state / "container-evcoffee-bale-bot-candidate").exists()
    assert not (state / "container-evcoffee-bale-bot-rollback").exists()


def test_rollback_failure_returns_nonzero_and_reports_recovery(tmp_path: Path) -> None:
    docker, state, calls = _mock_docker(tmp_path, mode="rollback_fail", old=True)
    result = _run(tmp_path, docker, state, calls)
    assert result.returncode != 0
    assert "ROLLBACK_FAILED" in result.stderr
    assert "manual operator recovery" in result.stderr.lower()
    assert "redacted" not in result.stdout + result.stderr


def test_bale_runner_is_bot_only_and_does_not_publish_db() -> None:
    runner = RUNNER.read_text(encoding="utf-8")
    assert "bot-only" in runner.lower()
    assert "evcoffee-bale-db" not in runner
    assert "DB_NAME" not in runner
    assert "DB_PORT" not in runner
    assert "-p " not in runner
