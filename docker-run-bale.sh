#!/usr/bin/env bash
# Bot-only deployment runner; the existing Bale database is never managed here.
set -euo pipefail

cd "$(dirname "$0")"

DOCKER="${DOCKER:-docker}"
NETWORK="evcoffee-bale-net"
DB_CONTAINER="${BALE_DB_CONTAINER:-evcoffee-bale-}db"
BOT_NAME="evcoffee-bale-bot"
CANDIDATE_NAME="${BOT_NAME}-candidate"
BACKUP_NAME="${BOT_NAME}-rollback"
IMAGE="evcoffee-bale-bot"
SOURCE_URL="https://github.com/Amirezamky9/event-coffee-bot-bale"
RUNTIME_ENV="${BALE_RUNTIME_ENV:-/opt/data/coding/secure/bale-coffee/runtime.env}"
LOCK_FILE="${BALE_DEPLOY_LOCK:-${TMPDIR:-/tmp}/event-coffee-bale-deploy.lock}"

command -v "$DOCKER" >/dev/null 2>&1 || { echo "docker not found: $DOCKER" >&2; exit 1; }
docker() { command "$DOCKER" "$@"; }

network_exists() { docker network inspect "$NETWORK" >/dev/null 2>&1; }
container_exists() { docker container inspect "$1" >/dev/null 2>&1; }
container_running() {
  docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null | grep -qx true
}

validate_runtime_env() {
  local mode owner current_uid
  if [ -L "$RUNTIME_ENV" ] || [ ! -f "$RUNTIME_ENV" ] || [ ! -r "$RUNTIME_ENV" ]; then
    echo "ERROR: runtime env must be a readable regular file" >&2
    return 1
  fi
  mode="$(stat -c '%a' "$RUNTIME_ENV" 2>/dev/null || stat -f '%Lp' "$RUNTIME_ENV" 2>/dev/null || true)"
  case "$mode" in
    400|600) ;;
    *) echo "ERROR: runtime env permissions must be 0400 or 0600" >&2; return 1 ;;
  esac
  owner="$(stat -c '%u' "$RUNTIME_ENV" 2>/dev/null || stat -f '%u' "$RUNTIME_ENV" 2>/dev/null || true)"
  current_uid="$(id -u)"
  if [ -z "$owner" ] || { [ "$owner" != 0 ] && [ "$owner" != "$current_uid" ]; }; then
    echo "ERROR: runtime env owner is not trusted" >&2
    return 1
  fi
}

preflight_database() {
  local running health restarts networks mount ports
  command -v python3 >/dev/null 2>&1 || {
    echo "ERROR: python3 is required to verify database port bindings" >&2
    return 1
  }
  network_exists || {
    echo "ERROR: expected project network is missing; refusing infrastructure changes" >&2
    return 1
  }
  container_exists "$DB_CONTAINER" || {
    echo "ERROR: existing database container is missing; refusing bot deployment" >&2
    return 1
  }
  running="$(docker inspect -f '{{.State.Running}}' "$DB_CONTAINER" 2>/dev/null || true)"
  health="$(docker inspect -f '{{.State.Health.Status}}' "$DB_CONTAINER" 2>/dev/null || true)"
  restarts="$(docker inspect -f '{{.RestartCount}}' "$DB_CONTAINER" 2>/dev/null || true)"
  if [ "$running" != true ] || [ "$health" != healthy ] || [ "$restarts" != 0 ]; then
    echo "ERROR: existing database is not running, healthy, and stable" >&2
    return 1
  fi
  networks="$(docker inspect -f '{{json .NetworkSettings.Networks}}' "$DB_CONTAINER" 2>/dev/null || true)"
  printf '%s' "$networks" | grep -Fq '"'"$NETWORK"'"' || {
    echo "ERROR: existing database is not attached to the project network" >&2
    return 1
  }
  mount="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Type}}|{{.Name}}|{{.Source}}{{end}}{{end}}' "$DB_CONTAINER" 2>/dev/null || true)"
  case "$mount" in
    volume\|*\|*) ;;
    *) echo "ERROR: existing database storage cannot be verified safely" >&2; return 1 ;;
  esac
  if ! ports="$(docker inspect -f '{{json .HostConfig.PortBindings}}' "$DB_CONTAINER" 2>/dev/null)"; then
    echo "ERROR: existing database port publication cannot be verified safely" >&2
    return 1
  fi
  if ! printf '%s' "$ports" | python3 -c '
import ipaddress
import json
import sys

bindings = json.load(sys.stdin)
for entries in bindings.values():
    for entry in entries or []:
        if not ipaddress.ip_address(entry.get("HostIp", "")).is_loopback:
            raise SystemExit(1)
' ; then
    echo "ERROR: existing database port publication must be loopback-only" >&2
    return 1
  fi
}

wait_for_bot() {
  local name="$1" running health
  for _ in $(seq 1 30); do
    running="$(docker inspect -f '{{.State.Running}}' "$name" 2>/dev/null || true)"
    health="$(docker inspect -f '{{.State.Health.Status}}' "$name" 2>/dev/null || true)"
    if [ "$running" = true ] && [ "$health" = healthy ]; then
      return 0
    fi
    sleep 1
  done
  echo "ERROR: $name did not become ready and healthy" >&2
  return 1
}

verify_stability() {
  local name="$1" running restarts health
  for _ in 1 2 3; do
    running="$(docker inspect -f '{{.State.Running}}' "$name" 2>/dev/null || true)"
    restarts="$(docker inspect -f '{{.RestartCount}}' "$name" 2>/dev/null || true)"
    health="$(docker inspect -f '{{.State.Health.Status}}' "$name" 2>/dev/null || true)"
    if [ "$running" != true ] || [ "$restarts" != 0 ] || [ "$health" != healthy ]; then
      echo "ERROR: $name failed stability verification" >&2
      return 1
    fi
    sleep 1
  done
}

OLD_EXISTS=false
OLD_WAS_RUNNING=false
OLD_HANDOVER_DONE=false
NEW_HANDOVER_DONE=false
CLEANUP_FAILED=false

rollback() {
  local failed=0
  if container_exists "$CANDIDATE_NAME"; then
    docker rm -f "$CANDIDATE_NAME" >/dev/null 2>&1 || failed=1
  fi
  if container_exists "$BACKUP_NAME"; then
    if container_exists "$BOT_NAME"; then
      docker rm -f "$BOT_NAME" >/dev/null 2>&1 || failed=1
    fi
    docker rename "$BACKUP_NAME" "$BOT_NAME" >/dev/null 2>&1 || failed=1
  elif [ "$OLD_HANDOVER_DONE" = true ] && [ "$CLEANUP_FAILED" != true ]; then
    failed=1
  elif [ "$OLD_EXISTS" != true ]; then
    failed=1
  fi
  if container_exists "$BOT_NAME"; then
    if [ "$OLD_WAS_RUNNING" = true ]; then
      container_running "$BOT_NAME" || docker start "$BOT_NAME" >/dev/null 2>&1 || failed=1
    elif container_running "$BOT_NAME"; then
      docker stop "$BOT_NAME" >/dev/null 2>&1 || failed=1
    fi
  fi
  return "$failed"
}

fail_deployment() {
  local reason="$1"
  echo "ERROR: $reason" >&2
  if ! rollback || [ "$CLEANUP_FAILED" = true ]; then
    echo "ERROR: ROLLBACK_FAILED: manual operator recovery is required" >&2
  fi
  return 1
}

verified_git_revision() {
  local revision status head
  if ! status="$(git status --porcelain=v1 --untracked-files=all 2>/dev/null)"; then
    echo "ERROR: cannot determine Git tree state" >&2
    return 1
  fi
  [ -z "$status" ] || {
    echo "ERROR: refusing provenance from a dirty Git tree" >&2
    return 1
  }
  head="$(git rev-parse --verify HEAD^{commit} 2>/dev/null)" || {
    echo "ERROR: cannot determine full Git revision" >&2
    return 1
  }
  [[ "$head" =~ ^[0-9a-f]{40}$ ]] || {
    echo "ERROR: Git HEAD is not an exact full SHA" >&2
    return 1
  }
  revision="${BALE_VERIFIED_SOURCE_SHA:-$head}"
  [[ "$revision" =~ ^[0-9a-f]{40}$ ]] || {
    echo "ERROR: Git revision is not an exact full SHA" >&2
    return 1
  }
  [ "$revision" = "$head" ] || {
    echo "ERROR: verified source SHA does not match Git HEAD" >&2
    return 1
  }
  printf '%s\n' "$head"
}

verify_image_labels() {
  local image="$1" expected_revision="$2" source revision
  source="$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.source"}}' "$image" 2>/dev/null || true)"
  revision="$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image" 2>/dev/null || true)"
  [ "$source" = "$SOURCE_URL" ] || {
    echo "ERROR: built image source label is missing or mismatched" >&2
    return 1
  }
  [ "$revision" = "$expected_revision" ] || {
    echo "ERROR: built image revision label is missing or mismatched" >&2
    return 1
  }
}

deploy_bot() {
  local git_rev
  git_rev="$(verified_git_revision)" || return 1
  preflight_database || return 1
  OLD_EXISTS=false
  OLD_WAS_RUNNING=false
  OLD_HANDOVER_DONE=false
  NEW_HANDOVER_DONE=false
  CLEANUP_FAILED=false
  if container_exists "$BOT_NAME"; then
    OLD_EXISTS=true
    OLD_WAS_RUNNING="$(container_running "$BOT_NAME" && printf true || printf false)"
  else
    echo "ERROR: no prior bot exists; automatic rollback is unavailable" >&2
    return 1
  fi
  if container_exists "$BACKUP_NAME"; then
    echo "ERROR: stale rollback container exists; refusing deployment" >&2
    return 1
  fi

  echo "building $IMAGE:$git_rev"
  docker build --build-arg "VCS_REF=${git_rev}" -t "$IMAGE:$git_rev" . || return 1
  verify_image_labels "$IMAGE:$git_rev" "$git_rev" || return 1

  if container_exists "$CANDIDATE_NAME"; then
    docker rm -f "$CANDIDATE_NAME" >/dev/null || return 1
  fi
  echo "creating candidate bot"
  if ! docker run -d \
    --name "$CANDIDATE_NAME" \
    --network "$NETWORK" \
    --restart on-failure:5 \
    --label "com.eventcoffee.service=bot" \
    --env-file "$RUNTIME_ENV" \
    "$IMAGE:$git_rev" >/dev/null; then
    fail_deployment "candidate bot start failed"
    return 1
  fi
  if ! wait_for_bot "$CANDIDATE_NAME" || ! verify_stability "$CANDIDATE_NAME"; then
    fail_deployment "candidate bot readiness, health, or stability failed"
    return 1
  fi

  if [ "$OLD_WAS_RUNNING" = true ] && ! docker stop "$BOT_NAME" >/dev/null; then
    fail_deployment "old bot stop failed"
    return 1
  fi
  if ! docker rename "$BOT_NAME" "$BACKUP_NAME" >/dev/null; then
    fail_deployment "old bot handover failed"
    return 1
  fi
  OLD_HANDOVER_DONE=true
  if ! docker rename "$CANDIDATE_NAME" "$BOT_NAME" >/dev/null; then
    fail_deployment "new bot handover failed"
    return 1
  fi
  NEW_HANDOVER_DONE=true
  if ! docker rm -f "$BACKUP_NAME" >/dev/null; then
    CLEANUP_FAILED=true
    fail_deployment "old bot cleanup failed"
    return 1
  fi
  echo "$BOT_NAME deployed from $git_rev"
}

with_lock() {
  command -v python3 >/dev/null 2>&1 || { echo "ERROR: python3 is required for safe lock acquisition" >&2; return 1; }
  export DOCKER NETWORK DB_CONTAINER BOT_NAME CANDIDATE_NAME BACKUP_NAME IMAGE SOURCE_URL RUNTIME_ENV LOCK_FILE
  export -f docker network_exists container_exists container_running validate_runtime_env \
    preflight_database wait_for_bot verify_stability rollback fail_deployment \
    verified_git_revision verify_image_labels deploy_bot stop_bot
  python3 - "$LOCK_FILE" "$@" <<'PY'
import fcntl
import os
import stat
import sys

path = sys.argv[1]
command = sys.argv[2:]
uid = os.getuid()

try:
    existing = os.lstat(path)
except FileNotFoundError:
    existing = None
except OSError as error:
    print(f"ERROR: deployment lock path cannot be inspected: {error}", file=sys.stderr)
    raise SystemExit(1)

if existing is not None:
    if stat.S_ISLNK(existing.st_mode) or not stat.S_ISREG(existing.st_mode):
        print("ERROR: deployment lock must be a regular file, not a symlink or special path", file=sys.stderr)
        raise SystemExit(1)
    if existing.st_uid not in (0, uid):
        print("ERROR: deployment lock owner is not trusted", file=sys.stderr)
        raise SystemExit(1)

try:
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
except OSError as error:
    print(f"ERROR: deployment lock is not a safe regular file: {error}", file=sys.stderr)
    raise SystemExit(1)

try:
    opened = os.fstat(fd)
    current = os.lstat(path)
    if (
        not stat.S_ISREG(opened.st_mode)
        or opened.st_uid not in (0, uid)
        or (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino)
    ):
        print("ERROR: deployment lock is not a trusted regular file", file=sys.stderr)
        raise SystemExit(1)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("ERROR: another Bale deployment is already running", file=sys.stderr)
        raise SystemExit(1)
    os.set_inheritable(fd, True)
    os.execvp("bash", ["bash", "-c", '"$@"', "bale-lock", *command])
finally:
    os.close(fd)
PY
}

up_bot() {
  validate_runtime_env && deploy_bot
}

stop_bot() {
  if container_exists "$BOT_NAME"; then docker rm -f "$BOT_NAME" >/dev/null; fi
  echo "Bale bot stopped; infrastructure preserved"
}

case "${1:-up}" in
  up)
    validate_runtime_env && with_lock deploy_bot
    ;;
  down)
    with_lock stop_bot
    ;;
  logs) docker logs -f --tail 50 "$BOT_NAME" ;;
  status) docker ps -a --filter "name=evcoffee-bale" --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}" ;;
  *) echo "Usage: $0 {up|down|logs|status}" >&2; exit 1 ;;
esac
