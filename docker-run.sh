#!/usr/bin/env bash
#
# Idempotent local stack runner for the EVENT Coffee bot.
#
#   ./docker-run.sh up      build + run postgres + bot
#   ./docker-run.sh down    stop and remove containers + network
#
# No docker-compose plugin, no --privileged, no host network, no socket mount.
# Postgres listens on localhost:15439 (non-default to avoid conflicts).

set -euo pipefail

cd "$(dirname "$0")"

DOCKER="${DOCKER:-docker}"
NETWORK="evcoffee-v2-net"
DB_NAME="evcoffee-v2-db"
BOT_NAME="evcoffee-v2-bot"
DB_PORT="${EVCOFFEE_DB_PORT:-15439}"
# Default fallback credentials for local development only. In production,
# POSTGRES_PASSWORD must be explicitly provided in the environment.
APP_ENV="${APP_ENV:-development}"
if [ "$APP_ENV" = "production" ] && [ -z "${POSTGRES_PASSWORD:-}" ]; then
  echo "ERROR: POSTGRES_PASSWORD must be set when APP_ENV=production" >&2
  exit 1
fi
PGUSER="event"
PGPASSWORD="${POSTGRES_PASSWORD:-event_dev_pw}"
DB="event"
GIT_REV="$(git rev-parse --short HEAD 2>/dev/null || echo "unknown")"

command -v "$DOCKER" >/dev/null 2>&1 || { echo "docker not found: $DOCKER"; exit 1; }

cmd="${1:-up}"

docker() { command "$DOCKER" "$@"; }

network_exists() { docker network inspect "$NETWORK" >/dev/null 2>&1; }
container_exists() { docker container inspect "$1" >/dev/null 2>&1; }
container_running() { docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null | grep -q true; }

ensure_network() {
  if ! network_exists; then
    echo "creating network $NETWORK"
    docker network create "$NETWORK"
  else
    echo "network $NETWORK already exists"
  fi
}

run_db() {
  ensure_network
  if container_exists "$DB_NAME"; then
    # Convergence for existing container: safely update restart policy
    docker update --restart unless-stopped "$DB_NAME" >/dev/null 2>&1 || true

    # Check if container has healthcheck configured
    local hc
    hc="$(docker inspect -f '{{json .Config.Healthcheck}}' "$DB_NAME" 2>/dev/null || echo "null")"
    if [ "$hc" = "null" ] || [ -z "$hc" ]; then
      echo "WARNING: $DB_NAME exists without Docker HEALTHCHECK. Docker CLI does not support adding healthchecks to existing containers via 'docker update'. Container must be recreated during maintenance to attach HEALTHCHECK."
    fi

    if ! container_running "$DB_NAME"; then
      echo "starting existing db container $DB_NAME"
      docker start "$DB_NAME"
    else
      echo "db container $DB_NAME already running"
    fi
  else
    echo "creating db container $DB_NAME"
    docker run -d --name "$DB_NAME" \
      --network "$NETWORK" \
      --restart unless-stopped \
      --label "com.eventcoffee.service=database" \
      --label "com.eventcoffee.git_rev=${GIT_REV}" \
      --health-cmd "pg_isready -U ${PGUSER} -d ${DB}" \
      --health-interval 10s \
      --health-timeout 5s \
      --health-retries 5 \
      --health-start-period 10s \
      -p "${DB_PORT}:5432" \
      -e POSTGRES_USER="$PGUSER" \
      -e POSTGRES_PASSWORD="$PGPASSWORD" \
      -e POSTGRES_DB="$DB" \
      -v evcoffee-v2-pgdata:/var/lib/postgresql/data \
      postgres:16-alpine
  fi

  echo "waiting for postgres to accept connections..."
  for _ in $(seq 1 60); do
    if docker exec "$DB_NAME" pg_isready -U "$PGUSER" -d "$DB" >/dev/null 2>&1; then
      echo "postgres is ready"
      return 0
    fi
    sleep 1
  done
  echo "postgres did not become ready in time" >&2
  exit 1
}

run_bot() {
  if [ ! -f .env ]; then
    echo ".env missing — copy .env.example to .env first" >&2
    exit 1
  fi
  ensure_network
  if container_exists "$BOT_NAME"; then
    echo "removing old bot container $BOT_NAME"
    docker rm -f "$BOT_NAME"
  fi
  echo "building bot image"
  docker build -t evcoffee-v2-bot:latest .
  echo "starting bot container $BOT_NAME"
  docker run -d --name "$BOT_NAME" \
    --network "$NETWORK" \
    --restart unless-stopped \
    --label "com.eventcoffee.service=bot" \
    --label "com.eventcoffee.git_rev=${GIT_REV}" \
    --env-file .env \
    -e DATABASE_URL="postgresql+asyncpg://${PGUSER}:${PGPASSWORD}@${DB_NAME}:5432/${DB}" \
    evcoffee-v2-bot:latest
  echo "bot started — follow logs with: $DOCKER logs -f $BOT_NAME"
}

down() {
  for c in "$BOT_NAME" "$DB_NAME"; do
    if container_exists "$c"; then
      echo "removing container $c"
      docker rm -f "$c" >/dev/null 2>&1 || true
    fi
  done
  if network_exists; then
    echo "removing network $NETWORK"
    docker network rm "$NETWORK" >/dev/null 2>&1 || true
  fi
  echo "stack is down (data volume evcoffee-v2-pgdata kept)"
}

check_status() {
  echo "Checking stack status..."
  if container_exists "$DB_NAME"; then
    local db_running db_restart db_hc
    db_running="$(docker inspect -f '{{.State.Running}}' "$DB_NAME" 2>/dev/null || echo "false")"
    db_restart="$(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$DB_NAME" 2>/dev/null || echo "unknown")"
    db_hc="$(docker inspect -f '{{json .Config.Healthcheck}}' "$DB_NAME" 2>/dev/null || echo "null")"
    echo "DB container ($DB_NAME): running=$db_running restart=$db_restart healthcheck=$([ "$db_hc" != "null" ] && echo "yes" || echo "no")"
  else
    echo "DB container ($DB_NAME): not found"
  fi

  if container_exists "$BOT_NAME"; then
    local bot_running bot_restart bot_hc
    bot_running="$(docker inspect -f '{{.State.Running}}' "$BOT_NAME" 2>/dev/null || echo "false")"
    bot_restart="$(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$BOT_NAME" 2>/dev/null || echo "unknown")"
    bot_hc="$(docker inspect -f '{{json .Config.Healthcheck}}' "$BOT_NAME" 2>/dev/null || echo "null")"
    echo "Bot container ($BOT_NAME): running=$bot_running restart=$bot_restart healthcheck=$([ "$bot_hc" != "null" ] && echo "yes" || echo "no")"
  else
    echo "Bot container ($BOT_NAME): not found"
  fi
}

case "$cmd" in
  up)
    run_db
    run_bot
    ;;
  down)
    down
    ;;
  check|status)
    check_status
    ;;
  *)
    echo "usage: $0 {up|down|check|status}" >&2
    exit 1
    ;;
esac
