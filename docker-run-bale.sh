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
PGPASSWORD="${POSTGRES_PASSWORD:-event_dev_pw}"
DB="event"
GIT_REV="$(git rev-parse --short HEAD 2>/dev/null || echo "unknown")"
IMAGE="evcoffee-bale-bot:${GIT_REV}"
RUNTIME_ENV="/opt/data/coding/secure/bale-coffee/runtime.env"

command -v "$DOCKER" >/dev/null 2>&1 || { echo "docker not found: $DOCKER"; exit 1; }

cmd="${1:-up}"

docker() { command "$DOCKER" "$@"; }

network_exists() { docker network inspect "$NETWORK" >/dev/null 2>&1; }
container_exists() { docker container inspect "$1" >/dev/null 2>&1; }
container_running() { docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null | grep -q true; }

preserve_existing_db_storage() {
  local mount
  mount="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Type}}|{{.Name}}|{{.Source}}{{end}}{{end}}' "$1" 2>/dev/null || true)"
  if [ -z "$mount" ]; then
    echo "ERROR: cannot verify $1 database storage; refusing to replace it" >&2
    return 1
  fi
  case "$mount" in
    volume\|\|*)
      echo "WARNING: $1 uses an anonymous data volume; automatic anonymous-to-named migration is refused, preserving $1 and its data volume"
      ;;
    volume\|"$DB_VOLUME"\|*)
      ;;
    volume\|*)
      echo "WARNING: $1 uses storage that is not named $DB_VOLUME (possibly anonymous); automatic anonymous-to-named migration is refused, preserving $1 and its data volume"
      ;;
    *)
      echo "WARNING: $1 uses existing storage ($mount); preserving it and refusing database replacement"
      ;;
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

cmd_up() {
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
  else
    echo "creating $DB_NAME on port $DB_PORT"
    docker run -d \
      --name "$DB_NAME" \
      --network "$NETWORK" \
      -e POSTGRES_USER="$PGUSER" \
      -e POSTGRES_PASSWORD="$PGPASSWORD" \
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

  echo "waiting for postgres to be healthy..."
  for i in $(seq 1 30); do
    if docker inspect -f '{{.State.Health.Status}}' "$DB_NAME" 2>/dev/null | grep -q healthy; then
      echo "postgres healthy"
      break
    fi
    if [ "$i" -eq 30 ]; then
      echo "ERROR: postgres did not become healthy in 30s" >&2
      exit 1
    fi
    sleep 1
  done

  # --- Build bot image ---
  echo "building $IMAGE"
  docker build -t "$IMAGE" .

  # --- Bot ---
  if container_running "$BOT_NAME"; then
    echo "stopping existing $BOT_NAME for restart"
    docker stop "$BOT_NAME"
    docker rm "$BOT_NAME"
  elif container_exists "$BOT_NAME"; then
    docker rm "$BOT_NAME"
  fi

  if [ ! -f "$RUNTIME_ENV" ]; then
    echo "ERROR: runtime env not found at $RUNTIME_ENV" >&2
    exit 1
  fi

  echo "starting $BOT_NAME"
  docker run -d \
    --name "$BOT_NAME" \
    --network "$NETWORK" \
    --env-file "$RUNTIME_ENV" \
    -e DATABASE_URL="postgresql+asyncpg://${PGUSER}:${PGPASSWORD}@${DB_NAME}:5432/${DB}" \
    -e TEST_DATABASE_URL="sqlite+aiosqlite:///:memory:" \
    -e LOG_LEVEL=INFO \
    -e HEALTH_PROBE_ENABLED=true \
    -e HEALTH_HOST=0.0.0.0 \
    -e HEALTH_PORT=8080 \
    --restart=on-failure:5 \
    "$IMAGE"

  echo "waiting for bot to be healthy..."
  for i in $(seq 1 30); do
    if docker inspect -f '{{.State.Health.Status}}' "$BOT_NAME" 2>/dev/null | grep -q healthy; then
      echo "$BOT_NAME is healthy"
      break
    fi
    if [ "$i" -eq 30 ]; then
      echo "WARNING: bot did not become healthy in 30s, checking logs..."
      docker logs --tail 20 "$BOT_NAME"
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

cmd_logs() {
  docker logs -f --tail 50 "$BOT_NAME"
}

cmd_status() {
  echo "=== Bale Stack Status ==="
  docker ps -a --filter "name=evcoffee-bale" --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
  echo ""
  if container_exists "$BOT_NAME"; then
    echo "Bot restart count: $(docker inspect -f '{{.RestartCount}}' "$BOT_NAME" 2>/dev/null)"
    echo "Bot health: $(docker inspect -f '{{.State.Health.Status}}' "$BOT_NAME" 2>/dev/null)"
  fi
}

case "$cmd" in
  up)     cmd_up ;;
  down)   cmd_down ;;
  logs)   cmd_logs ;;
  status) cmd_status ;;
  *)      echo "Usage: $0 {up|down|logs|status}"; exit 1 ;;
esac
