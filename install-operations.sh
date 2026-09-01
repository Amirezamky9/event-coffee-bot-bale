#!/usr/bin/env bash
#
# EVCOFFEE Operations Installer — Idempotent Target-Server Scheduler Configuration
# Supports:
#   1. Systemd User Units / Timers (preferred if systemctl --user is available)
#   2. System-wide /etc/cron.d (if writable / root)
#   3. User crontab with unique marker block (preserves unrelated entries)
#
# Subcommands:
#   preflight                  non-mutating validation of prerequisites & paths
#   dry-run [--mode MODE]      display target configuration without mutating
#   install [--mode MODE]      install scheduler units/crontab entries
#   status                     read-back scheduler status
#   run {watchdog|backup|drill|status} manual execution helper
#   uninstall                  remove scheduler units/crontab entries
#   rollback                   alias for uninstall
#
# Subsystem Status:
#   SCHEDULER_INSTALLED | SCHEDULER_INSTALL_PENDING | NOT_INSTALLED_BY_OWNER_DECISION

set -euo pipefail

cd "$(dirname "$0")"

PROJECT_DIR="$(pwd)"
OPERATIONS_STATE_DIR="${OPERATIONS_STATE_DIR:-${HOME}/.local/state/evcoffee-bale-operations}"
SYSTEMD_USER_DIR="${SYSTEMD_USER_DIR:-${HOME}/.config/systemd/user}"
CRON_D_TARGET="${CRON_D_TARGET:-/etc/cron.d/evcoffee-bale-operations}"
CRON_MARKER_START="# >>> EVCOFFEE-OPERATIONS-START >>>"
CRON_MARKER_END="# <<< EVCOFFEE-OPERATIONS-END <<<"
BACKUP_KEY_FILE="${BACKUP_KEY_FILE:-/opt/data/keys/backup.key}"
GDRIVE_TOKEN_FILE="${GDRIVE_TOKEN_FILE:-/opt/data/google_token.json}"
GDRIVE_CLIENT_SECRET_FILE="${GDRIVE_CLIENT_SECRET_FILE:-/opt/data/google_client_secret.json}"
DB_NAME="${EVCOFFEE_DB_NAME:-evcoffee-bale-db}"
BOT_NAME="${EVCOFFEE_BOT_NAME:-evcoffee-bale-bot}"

OWNED_SYSTEMD_UNITS=(
  "evcoffee-watchdog.service"
  "evcoffee-watchdog.timer"
  "evcoffee-backup.service"
  "evcoffee-backup.timer"
  "evcoffee-restore-drill.service"
  "evcoffee-restore-drill.timer"
)

ensure_secure_dir() {
  local dir="$1"
  if [ ! -d "$dir" ]; then
    mkdir -p "$dir"
  fi
  chmod 700 "$dir" 2>/dev/null || true
}

create_pre_install_snapshot() {
  ensure_secure_dir "$OPERATIONS_STATE_DIR"
  local snapshot_dir="${OPERATIONS_STATE_DIR}/snapshot-$(date -u +%Y%m%d%H%M%S)"
  mkdir -p "$snapshot_dir"
  chmod 700 "$snapshot_dir" 2>/dev/null || true

  # 1. Snapshot systemd unit files if present
  local systemd_snap="${snapshot_dir}/systemd"
  mkdir -p "$systemd_snap"
  chmod 700 "$systemd_snap" 2>/dev/null || true
  local has_systemd_snap=0
  for u in "${OWNED_SYSTEMD_UNITS[@]}"; do
    if [ -f "${SYSTEMD_USER_DIR}/${u}" ]; then
      cp -p "${SYSTEMD_USER_DIR}/${u}" "${systemd_snap}/${u}"
      has_systemd_snap=1
    fi
  done
  if [ "$has_systemd_snap" -eq 1 ]; then
    echo "systemd_present=1" >> "${snapshot_dir}/meta"
  fi

  # 2. Snapshot /etc/cron.d file if present
  if [ -f "$CRON_D_TARGET" ]; then
    cp -p "$CRON_D_TARGET" "${snapshot_dir}/crond-target"
    echo "crond_present=1" >> "${snapshot_dir}/meta"
  fi

  # 3. Snapshot full user crontab atomically if crontab is available
  if command -v crontab >/dev/null 2>&1; then
    if crontab -l 2>/dev/null > "${snapshot_dir}/crontab.bak"; then
      echo "crontab_present=1" >> "${snapshot_dir}/meta"
    else
      echo "crontab_empty=1" >> "${snapshot_dir}/meta"
      rm -f "${snapshot_dir}/crontab.bak"
    fi
  fi

  # Point latest symlink or record file
  echo "$snapshot_dir" > "${OPERATIONS_STATE_DIR}/latest_snapshot"
  chmod 600 "${OPERATIONS_STATE_DIR}/latest_snapshot" 2>/dev/null || true
}

restore_snapshot() {
  if [ ! -f "${OPERATIONS_STATE_DIR}/latest_snapshot" ]; then
    echo "ERROR: No snapshot found to rollback in ${OPERATIONS_STATE_DIR}." >&2
    return 1
  fi
  local snapshot_dir
  snapshot_dir="$(cat "${OPERATIONS_STATE_DIR}/latest_snapshot" 2>/dev/null || true)"
  if [ -z "$snapshot_dir" ] || [ ! -d "$snapshot_dir" ]; then
    echo "ERROR: Latest snapshot directory not found: ${snapshot_dir}" >&2
    return 1
  fi

  echo "Restoring state from snapshot: ${snapshot_dir}..."

  # 1. Restore systemd units
  if [ -d "${snapshot_dir}/systemd" ]; then
    for u in "${OWNED_SYSTEMD_UNITS[@]}"; do
      if [ -f "${snapshot_dir}/systemd/${u}" ]; then
        mkdir -p "$SYSTEMD_USER_DIR"
        cp -p "${snapshot_dir}/systemd/${u}" "${SYSTEMD_USER_DIR}/${u}"
      else
        rm -f "${SYSTEMD_USER_DIR}/${u}"
      fi
    done
    if command -v systemctl >/dev/null 2>&1; then
      systemctl --user daemon-reload 2>/dev/null || true
    fi
  fi

  # 2. Restore /etc/cron.d
  if [ -f "${snapshot_dir}/crond-target" ]; then
    if [ -w "$CRON_D_TARGET" ] || [ -w "$(dirname "$CRON_D_TARGET")" ]; then
      cp -p "${snapshot_dir}/crond-target" "$CRON_D_TARGET"
    fi
  elif [ -f "$CRON_D_TARGET" ]; then
    if [ -w "$CRON_D_TARGET" ] || [ -w "$(dirname "$CRON_D_TARGET")" ]; then
      rm -f "$CRON_D_TARGET"
    fi
  fi

  # 3. Restore user crontab
  if command -v crontab >/dev/null 2>&1; then
    if [ -f "${snapshot_dir}/crontab.bak" ]; then
      crontab "${snapshot_dir}/crontab.bak"
    elif grep -q "crontab_empty=1" "${snapshot_dir}/meta" 2>/dev/null; then
      crontab -r 2>/dev/null || true
    fi
  fi

  echo "Rollback completed successfully."
  return 0
}

preflight_check() {
  local failed=0

  # 1. Check project operational scripts and executable bits
  for f in watchdog.sh backup.sh restore-drill.sh docker-run-bale.sh; do
    if [ ! -f "$PROJECT_DIR/$f" ]; then
      echo "ERROR: Missing required operational script: $PROJECT_DIR/$f" >&2
      failed=1
    elif [ ! -x "$PROJECT_DIR/$f" ]; then
      echo "ERROR: Required operational script is not executable: $PROJECT_DIR/$f" >&2
      failed=1
    fi
  done

  # 2. Check docker command and verify access with non-mutating info command
  if ! command -v docker >/dev/null 2>&1; then
    echo "ERROR: docker command not found. Docker runtime is required." >&2
    failed=1
  elif ! docker info >/dev/null 2>&1; then
    echo "ERROR: Cannot access Docker daemon via 'docker info'." >&2
    failed=1
  fi

  # 3. Check scheduler capability
  local has_systemd=0
  local has_crond=0
  local has_crontab=0

  if command -v systemctl >/dev/null 2>&1 && systemctl --user list-units >/dev/null 2>&1; then
    has_systemd=1
  fi
  if [ -w "$(dirname "$CRON_D_TARGET")" ] 2>/dev/null; then
    has_crond=1
  fi
  if command -v crontab >/dev/null 2>&1; then
    has_crontab=1
  fi

  if [ "$has_systemd" -eq 0 ] && [ "$has_crond" -eq 0 ] && [ "$has_crontab" -eq 0 ]; then
    echo "ERROR: No supported scheduler mechanism found (systemd user bus, /etc/cron.d, or crontab)." >&2
    failed=1
  fi

  # 4. Check backup encryption key presence, permissions (mode 0600/0400), and size (min 16 bytes)
  if [ ! -f "$BACKUP_KEY_FILE" ]; then
    echo "ERROR: Backup encryption key missing: $BACKUP_KEY_FILE" >&2
    failed=1
  else
    local key_mode key_size
    key_mode="$(stat -c '%a' "$BACKUP_KEY_FILE" 2>/dev/null || stat -f '%Lp' "$BACKUP_KEY_FILE" 2>/dev/null || true)"
    key_size="$(stat -c '%s' "$BACKUP_KEY_FILE" 2>/dev/null || stat -f '%z' "$BACKUP_KEY_FILE" 2>/dev/null || wc -c < "$BACKUP_KEY_FILE" || echo 0)"
    if [ -n "$key_mode" ]; then
      case "$key_mode" in
        600|400)
          ;;
        *)
          echo "ERROR: Backup key permissions insecure ($key_mode). Required mode 0600 or 0400: $BACKUP_KEY_FILE" >&2
          failed=1
          ;;
      esac
    fi
    if [ "$key_size" -lt 16 ]; then
      echo "ERROR: Backup encryption key too short (${key_size} bytes, min 16 required): $BACKUP_KEY_FILE" >&2
      failed=1
    fi
  fi

  # 5. Check Drive credentials and client secrets (never printing contents)
  if [ ! -f "$GDRIVE_TOKEN_FILE" ]; then
    echo "ERROR: Google Drive token credential missing: $GDRIVE_TOKEN_FILE" >&2
    failed=1
  else
    local token_mode
    token_mode="$(stat -c '%a' "$GDRIVE_TOKEN_FILE" 2>/dev/null || stat -f '%Lp' "$GDRIVE_TOKEN_FILE" 2>/dev/null || true)"
    if [ -n "$token_mode" ]; then
      case "$token_mode" in
        600|400)
          ;;
        *)
          echo "ERROR: Google Drive token permissions insecure ($token_mode). Required mode 0600 or 0400: $GDRIVE_TOKEN_FILE" >&2
          failed=1
          ;;
      esac
    fi
  fi

  if [ ! -f "$GDRIVE_CLIENT_SECRET_FILE" ]; then
    echo "ERROR: Google Drive client secret file missing: $GDRIVE_CLIENT_SECRET_FILE" >&2
    failed=1
  else
    local secret_mode
    secret_mode="$(stat -c '%a' "$GDRIVE_CLIENT_SECRET_FILE" 2>/dev/null || stat -f '%Lp' "$GDRIVE_CLIENT_SECRET_FILE" 2>/dev/null || true)"
    if [ -n "$secret_mode" ]; then
      case "$secret_mode" in
        600|400)
          ;;
        *)
          echo "ERROR: Google Drive client secret permissions insecure ($secret_mode). Required mode 0600 or 0400: $GDRIVE_CLIENT_SECRET_FILE" >&2
          failed=1
          ;;
      esac
    fi
  fi

  # 6. Check expected DB/container configuration names
  if [ -z "$DB_NAME" ] || [ -z "$BOT_NAME" ]; then
    echo "ERROR: Container configuration names EVCOFFEE_DB_NAME/EVCOFFEE_BOT_NAME cannot be empty." >&2
    failed=1
  fi

  # 7. Check disk space (>= 2GB on project partition)
  local df_line avail_kb
  if df_line="$(df -Pk "$PROJECT_DIR" 2>/dev/null | awk 'NR==2 {print $2, $4}')"; then
    avail_kb="$(echo "$df_line" | awk '{print $2}')"
    if [ -n "$avail_kb" ]; then
      local avail_mb=$(( avail_kb / 1024 ))
      if [ "$avail_mb" -lt 2048 ]; then
        echo "ERROR: Insufficient disk space on project mount: ${avail_mb}MB available (< 2048MB required)." >&2
        failed=1
      fi
    fi
  fi

  if [ "$failed" -ne 0 ]; then
    echo "Preflight check failed." >&2
    return 1
  fi
  echo "Preflight check passed successfully."
  return 0
}

generate_crond_content() {
  cat <<EOF
# /etc/cron.d/evcoffee-bale-operations
# Automated scheduled operations for EVENT Coffee Bale Store
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin

# 1. Host Watchdog & Health Probe (Every 2 minutes)
*/2 * * * * root cd ${PROJECT_DIR} && ./watchdog.sh >/dev/null 2>&1

# 2. Hardened Database Backup (Daily at 03:00 UTC)
0 3 * * * root cd ${PROJECT_DIR} && ./backup.sh dump >/dev/null 2>&1

# 3. Automated Restore Drill (Monthly on the 1st at 04:00 UTC)
0 4 1 * * root cd ${PROJECT_DIR} && ./restore-drill.sh run >/dev/null 2>&1
EOF
}

generate_user_crontab_block() {
  cat <<EOF
${CRON_MARKER_START}
# Automated scheduled operations for EVENT Coffee Bale Store
*/2 * * * * cd ${PROJECT_DIR} && ./watchdog.sh >/dev/null 2>&1
0 3 * * * cd ${PROJECT_DIR} && ./backup.sh dump >/dev/null 2>&1
0 4 1 * * cd ${PROJECT_DIR} && ./restore-drill.sh run >/dev/null 2>&1
${CRON_MARKER_END}
EOF
}

generate_systemd_units() {
  local target_dir="${1:-$SYSTEMD_USER_DIR}"
  mkdir -p "$target_dir"

  # Render watchdog service & timer
  cat <<EOF > "$target_dir/evcoffee-watchdog.service"
[Unit]
Description=EVENT Coffee Host Watchdog & Health Probe
After=docker.service
Wants=docker.service

[Service]
Type=oneshot
WorkingDirectory=${PROJECT_DIR}
ExecStart=/bin/bash ${PROJECT_DIR}/watchdog.sh
StandardOutput=journal
StandardError=journal
EOF

  cat <<EOF > "$target_dir/evcoffee-watchdog.timer"
[Unit]
Description=Run EVENT Coffee Host Watchdog every 2 minutes

[Timer]
OnBootSec=1min
OnUnitActiveSec=2min
Persistent=true

[Install]
WantedBy=timers.target
EOF

  # Render backup service & timer
  cat <<EOF > "$target_dir/evcoffee-backup.service"
[Unit]
Description=EVENT Coffee Hardened Daily Database Backup
After=docker.service
Wants=docker.service

[Service]
Type=oneshot
WorkingDirectory=${PROJECT_DIR}
ExecStart=/bin/bash ${PROJECT_DIR}/backup.sh dump
StandardOutput=journal
StandardError=journal
EOF

  cat <<EOF > "$target_dir/evcoffee-backup.timer"
[Unit]
Description=Run EVENT Coffee Daily Backup at 03:00 UTC

[Timer]
OnCalendar=*-*-* 03:00:00 UTC
Persistent=true

[Install]
WantedBy=timers.target
EOF

  # Render restore drill service & timer
  cat <<EOF > "$target_dir/evcoffee-restore-drill.service"
[Unit]
Description=EVENT Coffee Monthly Isolated Restore Drill
After=docker.service
Wants=docker.service

[Service]
Type=oneshot
WorkingDirectory=${PROJECT_DIR}
ExecStart=/bin/bash ${PROJECT_DIR}/restore-drill.sh run
StandardOutput=journal
StandardError=journal
EOF

  cat <<EOF > "$target_dir/evcoffee-restore-drill.timer"
[Unit]
Description=Run EVENT Coffee Monthly Restore Drill on 1st at 04:00 UTC

[Timer]
OnCalendar=*-*-01 04:00:00 UTC
Persistent=true

[Install]
WantedBy=timers.target
EOF
}

check_scheduler_status() {
  local installed=0
  if command -v systemctl >/dev/null 2>&1; then
    if systemctl --user is-active --quiet evcoffee-watchdog.timer 2>/dev/null || \
       [ -f "${SYSTEMD_USER_DIR}/evcoffee-watchdog.timer" ]; then
      echo "Status: SCHEDULER_INSTALLED (systemd user timers active/configured)"
      return 0
    fi
  fi
  if [ -f "$CRON_D_TARGET" ]; then
    echo "Status: SCHEDULER_INSTALLED (${CRON_D_TARGET} present)"
    return 0
  fi
  if command -v crontab >/dev/null 2>&1 && crontab -l 2>/dev/null | grep -q "$CRON_MARKER_START"; then
    echo "Status: SCHEDULER_INSTALLED (User crontab marker block active)"
    return 0
  fi

  echo "Status: SCHEDULER_INSTALL_PENDING"
  return 0
}

# Parse subcommands
ACTION="${1:-install}"
if [ "$ACTION" = "--dry-run" ]; then
  ACTION="dry-run"
fi

shift || true

MODE="auto"
while [ $# -gt 0 ]; do
  case "$1" in
    --mode)
      MODE="$2"
      shift 2
      ;;
    *)
      shift
      ;;
  esac
done

case "$ACTION" in
  preflight)
    preflight_check
    exit $?
    ;;

  dry-run)
    echo "=== Dry Run: Target Scheduler Configuration ==="
    if [ "$MODE" = "systemd" ] || ([ "$MODE" = "auto" ] && command -v systemctl >/dev/null 2>&1 && systemctl --user list-units >/dev/null 2>&1); then
      echo "Target: Systemd User Timers (${SYSTEMD_USER_DIR})"
      echo "Files to generate:"
      echo "  - evcoffee-watchdog.service / .timer (every 2min: ${PROJECT_DIR}/watchdog.sh)"
      echo "  - evcoffee-backup.service / .timer (daily 03:00 UTC: ${PROJECT_DIR}/backup.sh dump)"
      echo "  - evcoffee-restore-drill.service / .timer (monthly 1st 04:00 UTC: ${PROJECT_DIR}/restore-drill.sh run)"
    elif [ "$MODE" = "crond" ] || ([ "$MODE" = "auto" ] && [ -w "$(dirname "$CRON_D_TARGET")" ] 2>/dev/null); then
      echo "Target: ${CRON_D_TARGET}"
      generate_crond_content
    else
      echo "Target: User Crontab (Marker Block)"
      generate_user_crontab_block
    fi
    echo "Status: SCHEDULER_INSTALL_PENDING (Dry run completed without modifications)"
    exit 0
    ;;

  status)
    check_scheduler_status
    exit 0
    ;;

  run)
    TASK="${1:-status}"
    case "$TASK" in
      watchdog)
        exec ./watchdog.sh
        ;;
      backup)
        exec ./backup.sh dump
        ;;
      drill)
        exec ./restore-drill.sh run
        ;;
      status)
        exec ./operations-status.sh
        ;;
      *)
        echo "Usage: ./install-operations.sh run {watchdog|backup|drill|status}" >&2
        exit 1
        ;;
    esac
    ;;

  uninstall)
    exec ./uninstall-operations.sh
    ;;

  rollback)
    restore_snapshot
    exit $?
    ;;

  install)
    # Fail closed: run preflight checks before any mutation
    if ! preflight_check; then
      echo "ERROR: Preflight validation failed. Aborting installation." >&2
      exit 1
    fi

    # Snapshot existing state before any mutation
    create_pre_install_snapshot

    # Strategy 1: Systemd User Timers (preferred)
    if [ "$MODE" = "systemd" ] || ([ "$MODE" = "auto" ] && command -v systemctl >/dev/null 2>&1 && systemctl --user list-units >/dev/null 2>&1); then
      echo "Installing systemd user timers to ${SYSTEMD_USER_DIR}..."
      if ! generate_systemd_units "$SYSTEMD_USER_DIR"; then
        echo "ERROR: Failed to generate systemd units. Restoring snapshot..." >&2
        restore_snapshot || true
        exit 1
      fi
      if command -v systemctl >/dev/null 2>&1; then
        if ! systemctl --user daemon-reload; then
          echo "ERROR: systemctl daemon-reload failed. Restoring snapshot..." >&2
          restore_snapshot || true
          exit 1
        fi
        if ! systemctl --user enable --now evcoffee-watchdog.timer evcoffee-backup.timer evcoffee-restore-drill.timer; then
          echo "ERROR: systemctl enable/start failed. Restoring snapshot..." >&2
          restore_snapshot || true
          exit 1
        fi
      fi
      echo "Status: SCHEDULER_INSTALLED (systemd user timers installed)"
      exit 0
    fi

    # Strategy 2: /etc/cron.d if writable
    if ([ "$MODE" = "auto" ] || [ "$MODE" = "crond" ]) && [ -w "$(dirname "$CRON_D_TARGET")" ] 2>/dev/null; then
      echo "Installing scheduler crontab to ${CRON_D_TARGET}..."
      if ! generate_crond_content > "${CRON_D_TARGET}.tmp"; then
        echo "ERROR: Failed to generate crond content. Restoring snapshot..." >&2
        rm -f "${CRON_D_TARGET}.tmp"
        restore_snapshot || true
        exit 1
      fi
      chmod 644 "${CRON_D_TARGET}.tmp"
      if ! mv "${CRON_D_TARGET}.tmp" "${CRON_D_TARGET}"; then
        echo "ERROR: Failed to move crond file. Restoring snapshot..." >&2
        rm -f "${CRON_D_TARGET}.tmp"
        restore_snapshot || true
        exit 1
      fi
      echo "Status: SCHEDULER_INSTALLED (Cron jobs installed at ${CRON_D_TARGET})"
      exit 0
    fi

    # Strategy 3: User crontab with marker block
    if command -v crontab >/dev/null 2>&1; then
      echo "Installing scheduler into user crontab with marker isolation..."
      existing_crontab="$(crontab -l 2>/dev/null || true)"

      clean_crontab="$(echo "$existing_crontab" | awk "
        /${CRON_MARKER_START}/ { skip=1; next }
        /${CRON_MARKER_END}/ { skip=0; next }
        !skip { print }
      ")"

      new_crontab_file="$(mktemp /tmp/evcoffee-crontab.XXXXXX)"
      if [ -n "$clean_crontab" ]; then
        printf '%s\n\n' "$clean_crontab" > "$new_crontab_file"
      else
        : > "$new_crontab_file"
      fi
      generate_user_crontab_block >> "$new_crontab_file"

      if ! crontab "$new_crontab_file"; then
        echo "ERROR: crontab installation failed. Restoring snapshot..." >&2
        rm -f "$new_crontab_file"
        restore_snapshot || true
        exit 1
      fi
      rm -f "$new_crontab_file"
      echo "Status: SCHEDULER_INSTALLED (User crontab updated with marker block)"
      exit 0
    fi

    echo "ERROR: Neither systemd user bus, /etc/cron.d write access, nor crontab command is available." >&2
    echo "Status: SCHEDULER_INSTALL_PENDING"
    exit 1
    ;;

  *)
    echo "Usage: ./install-operations.sh {preflight|dry-run|install|status|run|rollback|uninstall} [--mode {auto|systemd|crond|user-cron}]" >&2
    exit 1
    ;;
esac
