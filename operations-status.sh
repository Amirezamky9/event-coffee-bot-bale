#!/usr/bin/env bash
#
# EVCOFFEE Operations Status — Comprehensive status of all monitoring & backup subsystems
#
# Usage:
#   ./operations-status.sh
#
# Subsystem Status Values:
#   [1] Docker Stack:      Stack health inspect
#   [2] Backup Status:     BACKUP_VALIDATED_LOCAL | BACKUP_CORRUPTED | BACKUP_FAILED_DISK
#   [3] Watchdog State:    WATCHDOG_ARMED | ALERT_ACTIVE | LOCK_CONTENTION
#   [4] Restore Drill:     RESTORE_DRILL_PASSED | RESTORE_DRILL_FAILED | DRILL_PENDING
#   [5] Scheduler Status:  SCHEDULER_INSTALLED | NOT_INSTALLED_BY_OWNER_DECISION | SCHEDULER_INSTALL_PENDING
#   [6] External Monitor:  EXTERNAL_MONITOR_PENDING

set -euo pipefail

cd "$(dirname "$0")"

SCHEDULER_OWNER_DECISION_FILE="${SCHEDULER_OWNER_DECISION_FILE:-/opt/data/event-coffee-scheduler-owner-decision.md}"
SYSTEMD_USER_DIR="${SYSTEMD_USER_DIR:-${HOME}/.config/systemd/user}"
CRON_D_TARGET="${CRON_D_TARGET:-/etc/cron.d/evcoffee-bale-operations}"


echo "=========================================================="
echo "   EVENT Coffee Bale Store Operations Status"

echo "Bale stack is managed by ./docker-run-bale.sh; local Bale operational helpers are used here."
echo "=========================================================="

# 1. Stack Status
echo -e "\n[1] Docker Stack Status:"
./docker-run-bale.sh status || echo "Docker check failed"

# Non-Bale platform scripts in this repository are intentionally out of scope.
# This status path never invokes them.

# 2. Backup Status
echo -e "\n[2] Local Backup & Manifest Status:"
./backup.sh status || echo "No backup status available"

# 3. Watchdog State
echo -e "\n[3] Watchdog State Engine:"
./watchdog.sh status || echo "No watchdog state available"

# 4. Restore Drill Receipt
echo -e "\n[4] Restore Drill Receipt:"
./restore-drill.sh status || echo "No restore drill receipt available"

# 5. Operations Scheduler Status
echo -e "\n[5] Operations Scheduler Status:"
CRON_MARKER_START="# >>> EVCOFFEE-OPERATIONS-START >>>"
if [ -f "$SCHEDULER_OWNER_DECISION_FILE" ] || [ "${SCHEDULER_OWNER_DECISION:-0}" = "1" ]; then
  echo "Status: NOT_INSTALLED_BY_OWNER_DECISION (Deferred to target server; see ${SCHEDULER_OWNER_DECISION_FILE})"
elif command -v systemctl >/dev/null 2>&1 && (systemctl --user is-active --quiet evcoffee-watchdog.timer 2>/dev/null || [ -f "${SYSTEMD_USER_DIR}/evcoffee-watchdog.timer" ]); then
  echo "Status: SCHEDULER_INSTALLED (systemd user timers active/configured)"
elif [ -f "$CRON_D_TARGET" ]; then
  echo "Status: SCHEDULER_INSTALLED (${CRON_D_TARGET} present)"
elif command -v crontab >/dev/null 2>&1 && crontab -l 2>/dev/null | grep -q "$CRON_MARKER_START"; then
  echo "Status: SCHEDULER_INSTALLED (User crontab marker block active)"
else
  echo "Status: SCHEDULER_INSTALL_PENDING (Install via ./install-operations.sh)"
fi

# 6. External Monitor Status
echo -e "\n[6] External Monitor Status:"
echo "Status: EXTERNAL_MONITOR_PENDING (See docs/operations/EXTERNAL-MONITOR-CONTRACT.md)"
echo "=========================================================="
