#!/usr/bin/env bash
#
# EVCOFFEE Operations Uninstaller — Clean removal of scheduled operations
# Supports:
#   1. Systemd User Units / Timers
#   2. System-wide /etc/cron.d
#   3. User crontab with marker isolation
#
# Usage:
#   ./uninstall-operations.sh [--dry-run]

set -euo pipefail

cd "$(dirname "$0")"

DRY_RUN=0
if [ "${1:-}" = "--dry-run" ]; then
  DRY_RUN=1
fi

SYSTEMD_USER_DIR="${SYSTEMD_USER_DIR:-${HOME}/.config/systemd/user}"
CRON_D_TARGET="${CRON_D_TARGET:-/etc/cron.d/evcoffee-bale-operations}"
CRON_MARKER_START="# >>> EVCOFFEE-OPERATIONS-START >>>"
CRON_MARKER_END="# <<< EVCOFFEE-OPERATIONS-END <<<"

if [ "$DRY_RUN" -eq 1 ]; then
  echo "Dry run: would clean systemd user units, ${CRON_D_TARGET}, and user crontab marker blocks"
  exit 0
fi

# 1. Clean systemd user timers & services
if command -v systemctl >/dev/null 2>&1; then
  # Only attempt to stop/disable if systemd user units or timers are present/active
  has_active_units=0
  for unit in evcoffee-watchdog.timer evcoffee-backup.timer evcoffee-restore-drill.timer \
              evcoffee-watchdog.service evcoffee-backup.service evcoffee-restore-drill.service; do
    if [ -f "${SYSTEMD_USER_DIR}/${unit}" ] || systemctl --user is-active --quiet "$unit" 2>/dev/null; then
      has_active_units=1
      break
    fi
  done

  if [ "$has_active_units" -eq 1 ]; then
    systemctl --user disable --now evcoffee-watchdog.timer evcoffee-backup.timer evcoffee-restore-drill.timer
    systemctl --user stop evcoffee-watchdog.service evcoffee-backup.service evcoffee-restore-drill.service 2>/dev/null || true
  fi
fi

for unit in evcoffee-watchdog.service evcoffee-watchdog.timer \
            evcoffee-backup.service evcoffee-backup.timer \
            evcoffee-restore-drill.service evcoffee-restore-drill.timer; do
  if [ -f "${SYSTEMD_USER_DIR}/${unit}" ]; then
    rm -f "${SYSTEMD_USER_DIR}/${unit}"
    echo "Removed systemd unit ${unit} from ${SYSTEMD_USER_DIR}."
  fi
done

if command -v systemctl >/dev/null 2>&1 && [ "${has_active_units:-0}" -eq 1 ]; then
  systemctl --user daemon-reload
fi

# 2. Clean /etc/cron.d target if writable
if [ -f "$CRON_D_TARGET" ]; then
  if [ -w "$CRON_D_TARGET" ] || [ -w "$(dirname "$CRON_D_TARGET")" ]; then
    rm -f "$CRON_D_TARGET"
    echo "Removed scheduled operations configuration from ${CRON_D_TARGET}."
  else
    echo "Notice: Cannot remove ${CRON_D_TARGET} (no write permissions)." >&2
  fi
fi

# 3. Clean user crontab marker block preserving unrelated jobs
if command -v crontab >/dev/null 2>&1; then
  existing_crontab="$(crontab -l 2>/dev/null || true)"
  if echo "$existing_crontab" | grep -q "$CRON_MARKER_START"; then
    echo "Removing EVCOFFEE marker block from user crontab..."
    clean_crontab="$(echo "$existing_crontab" | awk "
      /${CRON_MARKER_START}/ { skip=1; next }
      /${CRON_MARKER_END}/ { skip=0; next }
      !skip { print }
    " | sed '/^[[:space:]]*$/d')"

    new_crontab_file="$(mktemp /tmp/evcoffee-crontab.XXXXXX)"
    if [ -n "$clean_crontab" ]; then
      printf '%s\n' "$clean_crontab" > "$new_crontab_file"
      crontab "$new_crontab_file"
    else
      crontab -r 2>/dev/null || true
    fi
    rm -f "$new_crontab_file"
    echo "User crontab cleaned."
  fi
fi
