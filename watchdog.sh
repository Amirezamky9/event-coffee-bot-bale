#!/usr/bin/env bash
#
# EVCOFFEE Host Watchdog & Deterministic Alert State Engine
#
# Usage:
#   ./watchdog.sh            run all checks once, update state file, trigger alerts if needed
#   ./watchdog.sh status     print current watchdog state JSON
#
# Subsystem Exit Codes:
#   0: OK (all checks pass)
#   1: WARNING / Degraded (stale backup/drill, restart count delta, warning thresholds)
#   2: CRITICAL (container down, health probe failed, DB query failed, disk/RAM critical)
#   3: EXECUTION / Lock error (lock contention, missing required tools)
#
# Alert Routing:
#   Bale-native alerts use the configured Bale Bot API; failures remain non-fatal.
#   Secondary Route:  SECONDARY_ALERT_PENDING

set -euo pipefail

cd "$(dirname "$0")"

DOCKER="${DOCKER:-docker}"
CURL="${CURL:-curl}"
BOT_NAME="${EVCOFFEE_BOT_NAME:-evcoffee-bale-bot}"
DB_NAME="${EVCOFFEE_DB_NAME:-evcoffee-bale-db}"
PGUSER="${EVCOFFEE_PGUSER:-event}"
if [ -z "${POSTGRES_PASSWORD:-}" ]; then
  echo "ERROR: POSTGRES_PASSWORD must be set" >&2; exit 3
fi
PGPASSWORD="${POSTGRES_PASSWORD}"
DB="${EVCOFFEE_PGDATABASE:-event}"
BACKUP_DIR="${BACKUP_DIR:-backups}"

WATCHDOG_STATE_FILE="${WATCHDOG_STATE_FILE:-/opt/data/monitoring/watchdog_state.json}"
WATCHDOG_LOCK_FILE="${WATCHDOG_LOCK_FILE:-.watchdog.lock}"
WATCHDOG_TMP_DIR="${WATCHDOG_TMP_DIR:-.watchdog-tmp}"
mkdir -p "$WATCHDOG_TMP_DIR" 2>/dev/null || true
WATCHDOG_MIN_DISK_MB="${WATCHDOG_MIN_DISK_MB:-2048}"
WATCHDOG_MIN_DISK_PERCENT="${WATCHDOG_MIN_DISK_PERCENT:-15}"
WATCHDOG_MIN_RAM_MB="${WATCHDOG_MIN_RAM_MB:-256}"
WATCHDOG_BACKUP_MAX_AGE_HOURS="${WATCHDOG_BACKUP_MAX_AGE_HOURS:-26}"
WATCHDOG_DRILL_MAX_AGE_DAYS="${WATCHDOG_DRILL_MAX_AGE_DAYS:-35}"
WATCHDOG_COOLDOWN_MINUTES="${WATCHDOG_COOLDOWN_MINUTES:-60}"
WATCHDOG_RECOVERY_SUCCESS_COUNT="${WATCHDOG_RECOVERY_SUCCESS_COUNT:-1}"
BALE_ALERT_ADMIN_ID="${BALE_ALERT_ADMIN_ID:-7248312557}"
BALE_ALERT_TOKEN="${BALE_ALERT_TOKEN:-}"
BALE_API_BASE="${BALE_API_BASE-https://tapi.bale.ai}"
RESTORE_DRILL_RECEIPT_FILE="${RESTORE_DRILL_RECEIPT_FILE:-/opt/data/monitoring/restore_drill.json}"

command -v "$DOCKER" >/dev/null 2>&1 || { echo "ERROR: docker not found: $DOCKER" >&2; exit 3; }

docker() { command "$DOCKER" "$@"; }
iso_timestamp_utc() { date -u +"%Y-%m-%dT%H:%M:%SZ"; }

acquire_lock() {
  local lockfile="$1"
  if command -v flock >/dev/null 2>&1; then
    exec 9>"$lockfile"
    if ! flock -n 9; then
      echo "ERROR: Watchdog lock contention on $lockfile (LOCK_CONTENTION)" >&2
      exit 3
    fi
  fi
}

# Send a text alert through the configured Bale Bot API and keep failures generic.
send_alert() {
  local message="$1"
  local alert_log="${WATCHDOG_ALERT_LOG:-/var/log/evcoffee-bale-watchdog-alerts.log}"
  local alert_line="[$(date -u +%Y-%m-%dT%H:%M:%SZ)] ALERT: $message"
  echo "$alert_line" >> "$alert_log" 2>/dev/null || true
  echo "ALERT: $message" >&2

  if [ -z "$BALE_ALERT_TOKEN" ] || ! python3 - "$BALE_API_BASE" <<'PY'
import sys
from urllib.parse import urlsplit

base = urlsplit(sys.argv[1])
sys.exit(0 if base.scheme in {"http", "https"} and base.hostname and not base.query and not base.fragment and not base.username and not base.password else 1)
PY
  then
    echo "Bale alert transport disabled: invalid configuration" >&2
    return 0
  fi

  local endpoint response_file curl_error_file http_code curl_status
  mkdir -p "$WATCHDOG_TMP_DIR"
  chmod 700 "$WATCHDOG_TMP_DIR"

  if [ -z "$BALE_ALERT_ADMIN_ID" ]; then
    echo "Bale alert transport disabled: invalid configuration" >&2
    return 0
  fi
  endpoint="${BALE_API_BASE%/}/bot${BALE_ALERT_TOKEN}/sendMessage"
  response_file="$(mktemp "$WATCHDOG_TMP_DIR/evcoffee-bale-alert.XXXXXX")"
  curl_error_file="$(mktemp "$WATCHDOG_TMP_DIR/evcoffee-bale-alert-error.XXXXXX")"
  http_code=""
  if http_code="$("$CURL" --silent --show-error --max-time 10 \
      --output "$response_file" --write-out '%{http_code}' \
      --data-urlencode "chat_id=$BALE_ALERT_ADMIN_ID" \
      --data-urlencode "text=$message" "$endpoint" 2>"$curl_error_file")"; then
    curl_status=0
  else
    curl_status=$?
  fi
  rm -f "$response_file" "$curl_error_file"

  if [ "$curl_status" -ne 0 ]; then
    echo "Bale alert transport failed" >&2
  elif [ "$http_code" = "409" ]; then
    echo "Bale alert conflict (HTTP 409)" >&2
  elif [[ "$http_code" != 2?? ]]; then
    echo "Bale alert transport failed (HTTP error)" >&2
  fi
  return 0
}

# Check disk space
check_disk() {
  local target_dir="${1:-.}"
  local min_mb="${2:-2048}"
  local min_percent="${3:-15}"
  local df_line
  df_line="$(df -Pk "$target_dir" 2>/dev/null | awk 'NR==2 {print $2, $4}')" || return 1
  local total_kb avail_kb
  total_kb="$(echo "$df_line" | awk '{print $1}')"
  avail_kb="$(echo "$df_line" | awk '{print $2}')"
  [ -z "$total_kb" ] || [ -z "$avail_kb" ] && return 1
  local avail_mb=$(( avail_kb / 1024 ))
  local avail_percent=0
  if [ "$total_kb" -gt 0 ]; then
    avail_percent=$(( (avail_kb * 100) / total_kb ))
  fi
  if [ "$avail_mb" -lt "$min_mb" ] || [ "$avail_percent" -lt "$min_percent" ]; then
    return 1
  fi
  return 0
}

# Check available memory
check_ram() {
  local min_mb="${1:-256}"
  local avail_mb=0
  if [ -f /proc/meminfo ]; then
    local avail_kb
    avail_kb="$(grep -i MemAvailable /proc/meminfo 2>/dev/null | awk '{print $2}' || true)"
    if [ -n "$avail_kb" ] && [ "$avail_kb" -gt 0 ] 2>/dev/null; then
      avail_mb=$(( avail_kb / 1024 ))
    fi
  elif command -v free >/dev/null 2>&1; then
    avail_mb="$(free -m 2>/dev/null | awk 'NR==2 {print $7}' || true)"
  fi
  if [ -n "$avail_mb" ] && [ "$avail_mb" -gt 0 ] 2>/dev/null; then
    if [ "$avail_mb" -lt "$min_mb" ]; then
      return 1
    fi
  fi
  return 0
}

# Read previous state file safely using python
read_previous_state() {
  local state_file="$1"
  if [ -f "$state_file" ] && [ -r "$state_file" ]; then
    python3 -c "
import json, sys
try:
    with open('$state_file') as f:
        data = json.load(f)
    print(json.dumps(data))
except Exception:
    print('{}')
" 2>/dev/null || echo "{}"
  else
    echo "{}"
  fi
}

run_watchdog() {
  local db_env_file=""
  trap '[ -n "${db_env_file:-}" ] && rm -f "$db_env_file" 2>/dev/null || true' EXIT
  acquire_lock "$WATCHDOG_LOCK_FILE"

  local utc_now
  utc_now="$(iso_timestamp_utc)"

  # Load previous state
  local prev_state_json
  prev_state_json="$(read_previous_state "$WATCHDOG_STATE_FILE")"

  # 1 & 2: Bot container presence, running & healthcheck
  local bot_running="false"
  local bot_health="unknown"
  local bot_restarts=0
  if docker inspect -f '{{.State.Running}}' "$BOT_NAME" 2>/dev/null | grep -q true; then
    bot_running="true"
    bot_health="$(docker inspect -f '{{.State.Health.Status}}' "$BOT_NAME" 2>/dev/null || echo "unknown")"
    bot_restarts="$(docker inspect -f '{{.RestartCount}}' "$BOT_NAME" 2>/dev/null || echo 0)"
  fi

  # 3: DB container presence, running & healthcheck
  local db_running="false"
  local db_health="unknown"
  local db_restarts=0
  if docker inspect -f '{{.State.Running}}' "$DB_NAME" 2>/dev/null | grep -q true; then
    db_running="true"
    db_health="$(docker inspect -f '{{.State.Health.Status}}' "$DB_NAME" 2>/dev/null || echo "unknown")"
    db_restarts="$(docker inspect -f '{{.RestartCount}}' "$DB_NAME" 2>/dev/null || echo 0)"
  fi

  # 4: Bot internal health probe
  local bot_probe="failed"
  if [ "$bot_running" = "true" ]; then
    if docker exec "$BOT_NAME" python -m app.health_probe >/dev/null 2>&1; then
      bot_probe="ok"
    elif docker exec "$BOT_NAME" python3 -m app.health_probe >/dev/null 2>&1; then
      bot_probe="ok"
    fi
  fi

  # 5: DB connectivity probe (pg_isready) & query probe (SELECT 1)
  local db_isready="failed"
  local db_query="failed"
  local db_env_file=""
  if [ "$db_running" = "true" ]; then
    if docker exec "$DB_NAME" pg_isready -U "$PGUSER" -d "$DB" >/dev/null 2>&1; then
      db_isready="ok"
    fi

    # Pass PGPASSWORD via mode-600 temporary env-file to prevent exposure in process argv
    db_env_file="$(mktemp "$WATCHDOG_TMP_DIR/evcoffee-wdenv.XXXXXX")"
    chmod 600 "$db_env_file"
    printf 'PGPASSWORD=%s\n' "$PGPASSWORD" > "$db_env_file"
    if docker exec -i "$DB_NAME" sh -c 'IFS= read -r env_assignment && export "$env_assignment" && exec "$@"' sh psql -U "$PGUSER" -d "$DB" -c "SELECT 1;" < "$db_env_file" >/dev/null 2>&1; then
      db_query="ok"
    fi
    rm -f "$db_env_file"
    db_env_file=""
  fi

  # 6 & 7: Disk and RAM
  local disk_ok="true"
  if ! check_disk "." "$WATCHDOG_MIN_DISK_MB" "$WATCHDOG_MIN_DISK_PERCENT"; then
    disk_ok="false"
  fi

  local ram_ok="true"
  if ! check_ram "$WATCHDOG_MIN_RAM_MB"; then
    ram_ok="false"
  fi

  # 8: Backup freshness & manifest validation
  local backup_fresh="false"
  local latest_manifest
  latest_manifest="$(ls -1t "$BACKUP_DIR"/evcoffee-*.manifest.json 2>/dev/null | head -n1 || true)"
  if [ -n "$latest_manifest" ] && [ -f "$latest_manifest" ]; then
    backup_fresh="$(python3 -c "
import json, datetime, sys
try:
    with open('$latest_manifest') as f:
        m = json.load(f)
    ts_str = m.get('utc_timestamp')
    if ts_str:
        dt = datetime.datetime.fromisoformat(ts_str.replace('Z', '+00:00'))
        age_hours = (datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds() / 3600.0
        if age_hours <= float('$WATCHDOG_BACKUP_MAX_AGE_HOURS'):
            print('true')
            sys.exit(0)
except Exception:
    pass
print('false')
" 2>/dev/null || echo "false")"
  fi

  # 9: Restore drill freshness (if artifact exists)
  local restore_drill_fresh="true"
  if [ -f "$RESTORE_DRILL_RECEIPT_FILE" ]; then
    restore_drill_fresh="$(python3 -c "
import json, datetime, sys
try:
    with open('$RESTORE_DRILL_RECEIPT_FILE') as f:
        m = json.load(f)
    ts_str = m.get('utc_timestamp')
    if ts_str:
        dt = datetime.datetime.fromisoformat(ts_str.replace('Z', '+00:00'))
        age_days = (datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds() / 86400.0
        if age_days > float('$WATCHDOG_DRILL_MAX_AGE_DAYS') or m.get('status') != 'RESTORE_DRILL_PASSED':
            print('false')
            sys.exit(0)
except Exception:
    pass
print('true')
" 2>/dev/null || echo "true")"
  fi

  # Evaluate failed checks, warning checks, outage grouping, and status
  local eval_result
  eval_result="$(python3 -c "
import json, sys, datetime

prev = json.loads('''$prev_state_json''')
bot_running = ('$bot_running' == 'true')
bot_health = '$bot_health'
bot_restarts = int('$bot_restarts')
db_running = ('$db_running' == 'true')
db_health = '$db_health'
db_restarts = int('$db_restarts')
bot_probe = ('$bot_probe' == 'ok')
db_isready = ('$db_isready' == 'ok')
db_query = ('$db_query' == 'ok')
disk_ok = ('$disk_ok' == 'true')
ram_ok = ('$ram_ok' == 'true')
backup_fresh = ('$backup_fresh' == 'true')
restore_drill_fresh = ('$restore_drill_fresh' == 'true')

failed_checks = []
warning_checks = []
outage_group = None

# Critical checks
if not bot_running:
    failed_checks.append('bot_container')
if not db_running:
    failed_checks.append('db_container')

if not bot_running and not db_running:
    outage_group = 'STACK_DOWN'

if bot_running and bot_health == 'unhealthy':
    failed_checks.append('bot_docker_unhealthy')

if bot_running and not bot_probe:
    failed_checks.append('bot_health')

if db_running and db_health == 'unhealthy':
    failed_checks.append('db_docker_unhealthy')

if db_running and not db_isready:
    failed_checks.append('db_isready')

if db_running and not db_query:
    failed_checks.append('db_query')

if not disk_ok:
    failed_checks.append('host_disk')
if not ram_ok:
    failed_checks.append('host_ram')

# Warnings
if not backup_fresh:
    warning_checks.append('backup_freshness')
if not restore_drill_fresh:
    warning_checks.append('restore_drill_freshness')

# Restart count delta check
last_bot_restarts = prev.get('last_bot_restart_count')
last_db_restarts = prev.get('last_db_restart_count')
if last_bot_restarts is not None and bot_restarts > last_bot_restarts:
    warning_checks.append('restart_delta')
if last_db_restarts is not None and db_restarts > last_db_restarts:
    warning_checks.append('restart_delta')

# Overall status determination
if failed_checks:
    overall_status = 'CRITICAL'
    exit_code = 2
elif warning_checks:
    overall_status = 'WARNING'
    exit_code = 1
else:
    overall_status = 'OK'
    exit_code = 0

prev_status = prev.get('overall_status', 'OK')
prev_successes = prev.get('consecutive_successes', 0)
last_alert_at_str = prev.get('last_alert_at')

if overall_status == 'OK':
    consecutive_successes = prev_successes + 1
else:
    consecutive_successes = 0

# Deduplication & Alerting decision
should_alert = False
alert_type = None # 'ALERT' or 'RECOVERY'

if overall_status in ('WARNING', 'CRITICAL'):
    if prev_status == 'OK':
        # Transition to failure
        should_alert = True
        alert_type = 'ALERT'
    elif prev_status != overall_status and overall_status == 'CRITICAL':
        # Escalation to CRITICAL
        should_alert = True
        alert_type = 'ALERT'
    else:
        # Cooldown check
        if last_alert_at_str:
            try:
                last_alert_at = datetime.datetime.fromisoformat(last_alert_at_str.replace('Z', '+00:00'))
                cooldown_sec = float('$WATCHDOG_COOLDOWN_MINUTES') * 60.0
                time_since_alert = (datetime.datetime.now(datetime.timezone.utc) - last_alert_at).total_seconds()
                if time_since_alert >= cooldown_sec:
                    should_alert = True
                    alert_type = 'ALERT'
            except Exception:
                should_alert = True
                alert_type = 'ALERT'
        else:
            should_alert = True
            alert_type = 'ALERT'
elif overall_status == 'OK' and prev_status in ('WARNING', 'CRITICAL'):
    if consecutive_successes >= int('$WATCHDOG_RECOVERY_SUCCESS_COUNT'):
        should_alert = True
        alert_type = 'RECOVERY'

new_state = {
    'utc_timestamp': '$utc_now',
    'overall_status': overall_status,
    'exit_code': exit_code,
    'failed_checks': failed_checks,
    'warning_checks': warning_checks,
    'outage_group': outage_group,
    'consecutive_successes': consecutive_successes,
    'last_bot_restart_count': bot_restarts,
    'last_db_restart_count': db_restarts,
    'last_alert_at': '$utc_now' if should_alert else last_alert_at_str,
    'last_alert_status': overall_status if should_alert else prev.get('last_alert_status'),
    'secondary_alert_status': 'SECONDARY_ALERT_PENDING',
    'details': {
        'bot_running': bot_running,
        'bot_health': bot_health,
        'bot_probe': bot_probe,
        'db_running': db_running,
        'db_health': db_health,
        'db_isready': db_isready,
        'db_query': db_query,
        'disk_ok': disk_ok,
        'ram_ok': ram_ok,
        'backup_fresh': backup_fresh,
        'restore_drill_fresh': restore_drill_fresh
    },
    '_decision': {
        'should_alert': should_alert,
        'alert_type': alert_type
    }
}
print(json.dumps(new_state))
")"

  # Write state file atomically
  local state_dir
  state_dir="$(dirname "$WATCHDOG_STATE_FILE")"
  mkdir -p "$state_dir"
  local tmp_state="${WATCHDOG_STATE_FILE}.tmp.$$"
  echo "$eval_result" | python3 -c "
import json, sys
data = json.load(sys.stdin)
del data['_decision']
with open('$tmp_state', 'w') as f:
    json.dump(data, f, indent=2)
"
  mv "$tmp_state" "$WATCHDOG_STATE_FILE"

  # Handle alerting if decision was positive
  local should_alert alert_type overall_status exit_code
  should_alert="$(echo "$eval_result" | python3 -c "import json, sys; print(json.load(sys.stdin)['_decision']['should_alert'])")"
  alert_type="$(echo "$eval_result" | python3 -c "import json, sys; print(json.load(sys.stdin)['_decision']['alert_type'])")"
  overall_status="$(echo "$eval_result" | python3 -c "import json, sys; print(json.load(sys.stdin)['overall_status'])")"
  exit_code="$(echo "$eval_result" | python3 -c "import json, sys; print(json.load(sys.stdin)['exit_code'])")"

  if [ "$should_alert" = "True" ]; then
    local msg=""
    if [ "$alert_type" = "RECOVERY" ]; then
      msg="[EVCOFFEE WATCHDOG RECOVERED] All systems healthy. Status: OK. Timestamp: $utc_now"
    else
      local fails warns grp
      fails=$(printf '%s' "$eval_result" | python3 -c 'import json,sys; print(",".join(json.load(sys.stdin)["failed_checks"]))')
      warns=$(printf '%s' "$eval_result" | python3 -c 'import json,sys; print(",".join(json.load(sys.stdin)["warning_checks"]))')
      grp=$(printf '%s' "$eval_result" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("outage_group") or "NONE")')
      msg="[EVCOFFEE WATCHDOG ALERT] Status: $overall_status. Failed: [${fails}]. Warnings: [${warns}]. Outage Group: ${grp}. Timestamp: $utc_now"
    fi
    send_alert "$msg" || true
  fi

  echo "Watchdog status: $overall_status (exit code $exit_code)"
  exit "$exit_code"
}

cmd="${1:-check}"

case "$cmd" in
  check|run)
    run_watchdog
    ;;
  status)
    if [ -f "$WATCHDOG_STATE_FILE" ]; then
      cat "$WATCHDOG_STATE_FILE"
    else
      echo "No watchdog state file found at $WATCHDOG_STATE_FILE"
    fi
    ;;
  *)
    echo "usage: $0 {check|status}" >&2
    exit 3
    ;;
esac
