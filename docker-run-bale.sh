#!/usr/bin/env bash
#
# Idempotent local stack runner for the Bale EVENT Coffee bot.
#
#   ./docker-run-bale.sh up      build + run postgres + bot
#   ./docker-run-bale.sh down    stop and remove containers + network
#   ./docker-run-bale.sh logs    tail bot logs
#   ./docker-run-bale.sh status  show container status
#
# Separate from Telegram (evcoffee-v2) — different network, ports, containers.

set -euo pipefail

cd "$(dirname "$0")"

DOCKER="${DOCKER:-docker}"
NETWORK="evcoffee-bale-net"
DB_NAME="evcoffee-bale-db"
DB_VOLUME="evcoffee-bale-pgdata"
BOT_NAME="evcoffee-bale-bot"
DB_PORT="${EVCOFFEE_BALE_DB_PORT:-15440}"
PGUSER="event"
DB="event"
APP_ENV="${APP_ENV:-development}"
RUNTIME_ENV="${BALE_RUNTIME_ENV:-/opt/data/coding/secure/bale-coffee/runtime.env}"

command -v "$DOCKER" >/dev/null 2>&1 || { echo "docker not found: $DOCKER"; exit 1; }
docker() { command "$DOCKER" "$@"; }

network_exists() { docker network inspect "$NETWORK" >/dev/null 2>&1; }
container_exists() { docker container inspect "$1" >/dev/null 2>&1; }
container_running() { docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null | grep -q true; }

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
  if [ -z "$owner" ] || { [ "$owner" != "0" ] && [ "$owner" != "$current_uid" ]; }; then
    echo "ERROR: runtime env owner is not trusted" >&2
    return 1
  fi
}

preserve_existing_db_storage() {
  local mount
  mount="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Type}}|{{.Name}}|{{.Source}}{{end}}{{end}}' "$1" 2>/dev/null || true)"
  if [ -z "$mount" ]; then
    echo "ERROR: cannot verify $1 database storage; refusing to replace it" >&2
    return 1
  fi
  case "$mount" in
    volume\|\|*)
      echo "WARNING: $1 uses an anonymous data volume; automatic anonymous-to-named migration is refused, preserving $1 and its data volume" ;;
    volume\|"$DB_VOLUME"\|*) ;;
    volume\|*)
      echo "WARNING: $1 uses storage that is not named $DB_VOLUME (possibly anonymous); automatic anonymous-to-named migration is refused, preserving $1 and its data volume" ;;
    *)
      echo "WARNING: $1 uses existing storage ($mount); preserving it and refusing database replacement" ;;
  esac
}

ensure_network() {
  if ! network_exists; then
    echo "creating network $NETWORK"
    docker network create "$NETWORK"
  else
    echo "network $NETWORK already exists"
  fi
}

ensure_db_network() {
  local members
  members="$(docker network inspect -f '{{json .Containers}}' "$NETWORK" 2>/dev/null || true)"
  if printf '%s' "$members" | grep -q "\"$DB_NAME\""; then
    return 0
  fi
  if ! docker network connect "$NETWORK" "$DB_NAME"; then
    echo "ERROR: cannot connect $DB_NAME to $NETWORK" >&2
    return 1
  fi
}

wait_for_db() {
  local health
  health="$(docker inspect -f '{{.State.Health.Status}}' "$DB_NAME" 2>/dev/null || true)"
  if [ -z "$health" ] || [ "$health" = "none" ] || [ "$health" = "<no value>" ]; then
    if docker exec "$DB_NAME" pg_isready -U "$PGUSER" -d "$DB" >/dev/null 2>&1; then
      echo "postgres ready (legacy container without Docker healthcheck)"
      return 0
    fi
    echo "ERROR: postgres is not ready" >&2
    return 1
  fi
  echo "waiting for postgres to be healthy..."
  for i in $(seq 1 30); do
    if docker inspect -f '{{.State.Health.Status}}' "$DB_NAME" 2>/dev/null | grep -q healthy; then
      echo "postgres healthy"
      return 0
    fi
    if [ "$i" -eq 30 ]; then
      echo "ERROR: postgres did not become healthy in 30s" >&2
      return 1
    fi
    sleep 1
  done
}

cmd_up() {
  if [ -z "${POSTGRES_PASSWORD:-}" ]; then
    echo "ERROR: POSTGRES_PASSWORD must be set when APP_ENV=$APP_ENV" >&2
    return 1
  fi
  validate_runtime_env
  command -v python3 >/dev/null 2>&1 || { echo "ERROR: python3 not found" >&2; return 1; }
  local DATABASE_PASSWORD_ENCODED
  DATABASE_PASSWORD_ENCODED="$(PGPASSWORD="${POSTGRES_PASSWORD}" python3 -c 'import os, urllib.parse; print(urllib.parse.quote(os.environ["PGPASSWORD"], safe=""))')"

  ensure_network

  # --- Postgres ---
  if container_exists "$DB_NAME"; then
    preserve_existing_db_storage "$DB_NAME"
    if container_running "$DB_NAME"; then
      echo "$DB_NAME already running"
    else
      echo "starting existing $DB_NAME"
      docker start "$DB_NAME"
    fi
    ensure_db_network
  else
    echo "creating $DB_NAME on port $DB_PORT"
    docker run -d \
      --name "$DB_NAME" \
      --network "$NETWORK" \
      --restart unless-stopped \
      -e POSTGRES_USER="$PGUSER" \
      -e POSTGRES_PASSWORD="${POSTGRES_PASSWORD}" \
      -e POSTGRES_DB="$DB" \
      -p "${DB_PORT}:5432" \
      -v "${DB_VOLUME}:/var/lib/postgresql/data" \
      --health-cmd="pg_isready -U $PGUSER -d $DB" \
      --health-interval=10s \
      --health-timeout=5s \
      --health-retries=5 \
      --health-start-period=10s \
      postgres:16-alpine
  fi

  wait_for_db

  # Validate before stopping a healthy bot; the file contents are never read here.
  validate_runtime_env

  echo "building evcoffee-bale-bot:$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
  local image="evcoffee-bale-bot:$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
  docker build -t "$image" .

  if container_running "$BOT_NAME"; then
    echo "stopping existing $BOT_NAME for restart"
    docker stop "$BOT_NAME"
    docker rm "$BOT_NAME"
  elif container_exists "$BOT_NAME"; then
    docker rm "$BOT_NAME"
  fi

  echo "starting $BOT_NAME"
  docker run -d \
    --name "$BOT_NAME" \
    --network "$NETWORK" \
    --env-file "$RUNTIME_ENV" \
    -e DATABASE_URL="postgresql+asyncpg://${PGUSER}:${DATABASE_PASSWORD_ENCODED}@${DB_NAME}:5432/${DB}" \
    -e TEST_DATABASE_URL="sqlite+aiosqlite:///:memory:" \
    -e LOG_LEVEL=INFO \
    -e HEALTH_PROBE_ENABLED=true \
    -e HEALTH_HOST=0.0.0.0 \
    -e HEALTH_PORT=8080 \
    --restart=on-failure:5 \
    "$image"

  echo "waiting for bot to be healthy..."
  for i in $(seq 1 30); do
    if docker inspect -f '{{.State.Health.Status}}' "$BOT_NAME" 2>/dev/null | grep -qx healthy; then
      echo "$BOT_NAME is healthy"
      break
    fi
    if [ "$i" -eq 30 ]; then
      echo "ERROR: $BOT_NAME did not become healthy in 30s" >&2
      return 1
    fi
    sleep 1
  done

  echo ""
  echo "=== Bale Stack Status ==="
  docker ps --filter "name=evcoffee-bale" --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
  echo ""
  echo "Bot restart count: $(docker inspect -f '{{.RestartCount}}' "$BOT_NAME" 2>/dev/null || echo 'N/A')"
}

cmd_down() {
  echo "stopping and removing Bale containers..."
  docker stop "$BOT_NAME" 2>/dev/null || true
  docker rm "$BOT_NAME" 2>/dev/null || true
  echo "preserving $DB_NAME and its data volume"
  if network_exists; then
    docker network rm "$NETWORK" 2>/dev/null || true
  fi
  echo "Bale stack stopped"
}

cmd_logs() { docker logs -f --tail 50 "$BOT_NAME"; }

cmd_status() {
  echo "=== Bale Stack Status ==="
  docker ps -a --filter "name=evcoffee-bale" --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
  echo ""
  if container_exists "$BOT_NAME"; then
    echo "Bot restart count: $(docker inspect -f '{{.RestartCount}}' "$BOT_NAME" 2>/dev/null)"
    echo "Bot health: $(docker inspect -f '{{.State.Health.Status}}' "$BOT_NAME" 2>/dev/null)"
  fi
}

cmd="${1:-up}"
case "$cmd" in
  up) cmd_up ;;
  down) cmd_down ;;
  logs) cmd_logs ;;
  status) cmd_status ;;
  *) echo "Usage: $0 {up|down|logs|status}"; exit 1 ;;
esac
