#!/usr/bin/env bash
#
# EVCOFFEE DB backup — Hardened custom-format pg_dump, verification, encryption,
# status manifest generation, and 14d/8w/6m retention management.
#
# Usage:
#   ./backup.sh            take one atomic validated backup now (dump)
#   ./backup.sh dump       take one atomic validated backup now
#   ./backup.sh list       show recent backup files with sizes and dates
#   ./backup.sh validate   check the newest dump is restorable (pg_restore --list)
#   ./backup.sh status     show status of the newest backup and manifest
#   ./backup.sh prune      run retention policy pruning (safe mode)
#
# Subsystem Status Values:
#   Local status:      BACKUP_VALIDATED_LOCAL | BACKUP_CORRUPTED | BACKUP_FAILED_DISK
#   Encryption status: ENCRYPTION_SUCCESS | ENCRYPTION_KEY_BLOCKED
#   Off-host status:   OFF_HOST_SYNCED | OFF_HOST_BACKUP_BLOCKED_CREDENTIAL
#   Retention status:  RETENTION_PRUNED | RETENTION_DEFERRED_OFF_HOST_BLOCKED | RETENTION_NO_PRUNE_NEEDED

set -euo pipefail

cd "$(dirname "$0")"

DOCKER="${DOCKER:-docker}"
APP_ENV="${APP_ENV:-development}"
if [ "$APP_ENV" = "production" ] && [ -z "${POSTGRES_PASSWORD:-}" ]; then
  echo "ERROR: POSTGRES_PASSWORD must be set when APP_ENV=production" >&2
  exit 1
fi
DB_NAME="${EVCOFFEE_DB_NAME:-evcoffee-bale-db}"
BOT_NAME="${EVCOFFEE_BOT_NAME:-evcoffee-bale-bot}"
PGUSER="${EVCOFFEE_PGUSER:-event}"
if [ -z "${POSTGRES_PASSWORD:-}" ]; then
  echo "ERROR: POSTGRES_PASSWORD must be set" >&2; exit 1
fi
PGPASSWORD="${POSTGRES_PASSWORD}"
DB="${EVCOFFEE_PGDATABASE:-event}"
BACKUP_DIR="${BACKUP_DIR:-backups}"
BACKUP_LOCK_FILE="${BACKUP_LOCK_FILE:-/tmp/evcoffee-backup.lock}"
BACKUP_MIN_DISK_MB="${BACKUP_MIN_DISK_MB:-500}"
BACKUP_MIN_DISK_PERCENT="${BACKUP_MIN_DISK_PERCENT:-10}"
BACKUP_KEY_FILE="${BACKUP_KEY_FILE:-/opt/data/keys/backup.key}"
GDRIVE_SYNC_ENABLED="${GDRIVE_SYNC_ENABLED:-0}"
GDRIVE_TOKEN_FILE="${GDRIVE_TOKEN_FILE:-/opt/data/google_token.json}"
GDRIVE_CLIENT_SECRET_FILE="${GDRIVE_CLIENT_SECRET_FILE:-/opt/data/google_client_secret.json}"
GDRIVE_ROOT_FOLDER_ID="${GDRIVE_ROOT_FOLDER_ID:-14KBouI_Swnhb39WcZ2CARX_bT1BelqIO}"
GDRIVE_SUBFOLDER="${GDRIVE_SUBFOLDER:-Monitoring/Backups}"

mkdir -p "$BACKUP_DIR"

command -v "$DOCKER" >/dev/null 2>&1 || { echo "docker not found: $DOCKER" >&2; exit 1; }

docker() { command "$DOCKER" "$@"; }
timestamp_utc() { date -u +%Y%m%d-%H%M%S; }
iso_timestamp_utc() { date -u +"%Y-%m-%dT%H:%M:%SZ"; }

acquire_lock() {
  local lockfile="$1"
  if command -v flock >/dev/null 2>&1; then
    exec 9>"$lockfile"
    if ! flock -n 9; then
      echo "ERROR: Another backup process holds lock $lockfile (LOCK_CONTENTION)" >&2
      exit 3
    fi
  fi
}

check_disk_preflight() {
  local target_dir="$1"
  local min_mb="$2"
  local min_percent="$3"

  local df_line
  df_line="$(df -Pk "$target_dir" | awk 'NR==2 {print $2, $4}')"
  local total_kb avail_kb
  total_kb="$(echo "$df_line" | awk '{print $1}')"
  avail_kb="$(echo "$df_line" | awk '{print $2}')"

  local avail_mb=$(( avail_kb / 1024 ))
  local avail_percent=0
  if [ "$total_kb" -gt 0 ]; then
    avail_percent=$(( (avail_kb * 100) / total_kb ))
  fi

  if [ "$avail_mb" -lt "$min_mb" ] || [ "$avail_percent" -lt "$min_percent" ]; then
    echo "ERROR: Insufficient disk space on $target_dir: ${avail_mb}MB (${avail_percent}%) available, required >= ${min_mb}MB and >= ${min_percent}% free (BACKUP_FAILED_DISK)" >&2
    exit 1
  fi
}

compute_sha256() {
  local file="$1"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$file" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$file" | awk '{print $1}'
  else
    openssl dgst -sha256 "$file" | awk '{print $NF}'
  fi
}

# Setup key file path safely without exposing secret in process arguments
prepare_key_file() {
  local out_var="$1"
  if [ -n "${BACKUP_ENCRYPTION_KEY:-}" ]; then
    local tmp_key
    tmp_key="$(mktemp "${BACKUP_DIR}/.key.XXXXXX")"
    chmod 600 "$tmp_key"
    printf '%s' "$BACKUP_ENCRYPTION_KEY" > "$tmp_key"
    eval "$out_var=\"$tmp_key\""
    return 0
  fi
  if [ -f "$BACKUP_KEY_FILE" ] && [ -r "$BACKUP_KEY_FILE" ]; then
    eval "$out_var=\"$BACKUP_KEY_FILE\""
    return 0
  fi
  return 1
}

# Retention classification (14 daily, 8 weekly/Sunday, 6 monthly/1st)
# Evaluates existing .dump / .dump.enc files and prunes redundant archives
run_retention_prune() {
  local dir="$1"
  local can_prune="${2:-false}"

  local files=()
  while IFS= read -r f; do
    [ -n "$f" ] && files+=("$f")
  done < <(ls -1t "$dir"/evcoffee-*.dump "$dir"/evcoffee-*.dump.enc 2>/dev/null || true)

  local total_files=${#files[@]}
  if [ "$total_files" -le 1 ]; then
    echo "Retention: $total_files backup(s) found. No pruning performed (safety guarantee)."
    return 0
  fi

  if [ "$can_prune" != "true" ] && [ "${TEST_ONLY_ALLOW_UNSYNCED_PRUNE:-0}" != "1" ]; then
    echo "Retention: Pruning deferred because off-host backup is not synced (RETENTION_DEFERRED_OFF_HOST_BLOCKED)."
    return 0
  fi

  # ponytail: retention filter using bash date parsing; upgrade to python helper if calendar edge cases expand.
  local keep_files=()
  local daily_count=0
  local weekly_count=0
  local monthly_count=0

  for f in "${files[@]}"; do
    local fname
    fname="$(basename "$f")"
    local datestr
    datestr="$(echo "$fname" | sed -E 's/^evcoffee-([0-9]{8})-[0-9]{6}.*$/\1/')"
    if [ ${#datestr} -ne 8 ]; then
      keep_files+=("$f")
      continue
    fi

    local year="${datestr:0:4}"
    local month="${datestr:4:2}"
    local day="${datestr:6:2}"

    # Daily bucket (keep newest 14)
    if [ "$daily_count" -lt 14 ]; then
      keep_files+=("$f")
      daily_count=$((daily_count + 1))
      continue
    fi

    # Check day of week (Sunday = 0 or 7 in date format)
    local dow
    dow="$(date -d "${year}-${month}-${day}" +%u 2>/dev/null || python3 -c "import datetime; print(datetime.date($year, int('$month'), int('$day')).isoweekday())" 2>/dev/null || echo 0)"
    if [ "$dow" = "7" ] && [ "$weekly_count" -lt 8 ]; then
      keep_files+=("$f")
      weekly_count=$((weekly_count + 1))
      continue
    fi

    # Check day of month (1st of month)
    if [ "$day" = "01" ] && [ "$monthly_count" -lt 6 ]; then
      keep_files+=("$f")
      monthly_count=$((monthly_count + 1))
      continue
    fi

    # Otherwise mark for prune
    echo "Pruning expired backup: $f"
    rm -f "$f"
    local base="${f%.dump}"
    base="${base%.enc}"
    rm -f "${base}.manifest.json"
  done
}

cmd="${1:-dump}"

case "$cmd" in
  dump)
    acquire_lock "$BACKUP_LOCK_FILE"
    check_disk_preflight "$BACKUP_DIR" "$BACKUP_MIN_DISK_MB" "$BACKUP_MIN_DISK_PERCENT"

    if ! docker container inspect "$DB_NAME" >/dev/null 2>&1; then
      echo "ERROR: db container $DB_NAME not found — is the stack up?" >&2
      exit 1
    fi

    ts="$(timestamp_utc)"
    tmp_file="$BACKUP_DIR/.tmp.evcoffee-${ts}.dump"
    tmp_enc="$BACKUP_DIR/.tmp.evcoffee-${ts}.dump.enc"
    tmp_list="$BACKUP_DIR/.tmp.evcoffee-${ts}.list"
    tmp_env=""
    final_dump="$BACKUP_DIR/evcoffee-${ts}.dump"
    final_enc="$BACKUP_DIR/evcoffee-${ts}.dump.enc"
    manifest_file="$BACKUP_DIR/evcoffee-${ts}.manifest.json"
    temp_key_file=""

    # Trap cleanup of temporary files
    trap 'rm -f "$tmp_file" "$tmp_enc" "$tmp_list" 2>/dev/null || true; [ -n "$tmp_env" ] && rm -f "$tmp_env" 2>/dev/null || true; [ -n "$temp_key_file" ] && [ "$temp_key_file" != "$BACKUP_KEY_FILE" ] && rm -f "$temp_key_file" 2>/dev/null || true' EXIT

    tmp_env="$(mktemp "${BACKUP_DIR}/.tmp.env.XXXXXX")"
    chmod 600 "$tmp_env"
    printf 'PGPASSWORD=%s\n' "$PGPASSWORD" > "$tmp_env"

    echo "Taking online database dump: $DB from $DB_NAME..."
    if ! docker exec --env-file "$tmp_env" "$DB_NAME" \
      pg_dump -U "$PGUSER" -Fc "$DB" > "$tmp_file"; then
      echo "ERROR: pg_dump execution failed (BACKUP_CORRUPTED)" >&2
      exit 1
    fi
    rm -f "$tmp_env"
    tmp_env=""

    # Verify file is not empty
    if [ ! -s "$tmp_file" ]; then
      echo "ERROR: pg_dump produced an empty 0-byte file (BACKUP_CORRUPTED)" >&2
      exit 1
    fi

    echo "Validating archive structure via pg_restore --list..."
    if ! docker exec -i "$DB_NAME" pg_restore --list -f - < "$tmp_file" > "$tmp_list" 2>&1; then
      echo "ERROR: pg_restore validation failed for temporary dump (BACKUP_CORRUPTED)" >&2
      exit 1
    fi

    # Compute SHA256 of raw dump
    raw_sha256="$(compute_sha256 "$tmp_file")"
    raw_bytes="$(wc -c < "$tmp_file" | tr -d ' ')"

    # Atomic rename to final dump
    mv "$tmp_file" "$final_dump"
    chmod 600 "$final_dump" 2>/dev/null || true
    local_status="BACKUP_VALIDATED_LOCAL"
    echo "Status: $local_status (file: $final_dump, bytes: $raw_bytes, sha256: $raw_sha256)"

    # Symmetric encryption check (OpenSSL AES-256-CBC with PBKDF2 via secure keyfile)
    encryption_status="ENCRYPTION_KEY_BLOCKED"
    enc_sha256=""
    enc_bytes=0
    effective_enc_file=""

    if prepare_key_file temp_key_file; then
      echo "Encrypting backup archive with OpenSSL AES-256-CBC/PBKDF2..."
      if openssl enc -aes-256-cbc -pbkdf2 -salt -in "$final_dump" -out "$tmp_enc" -pass "file:$temp_key_file"; then
        if [ -s "$tmp_enc" ]; then
          mv "$tmp_enc" "$final_enc"
          chmod 600 "$final_enc" 2>/dev/null || true
          encryption_status="ENCRYPTION_SUCCESS"
          effective_enc_file="$final_enc"
          enc_sha256="$(compute_sha256 "$final_enc")"
          enc_bytes="$(wc -c < "$final_enc" | tr -d ' ')"
          echo "Status: $encryption_status (file: $final_enc, bytes: $enc_bytes, sha256: $enc_sha256)"
          # Plaintext local dump is cleanly removed once encrypted archive is verified
          rm -f "$final_dump"
        else
          echo "WARNING: OpenSSL encryption produced 0-byte output." >&2
        fi
      else
        echo "WARNING: OpenSSL encryption command failed." >&2
      fi
    else
      echo "Notice: No encryption key provided ($BACKUP_KEY_FILE or BACKUP_ENCRYPTION_KEY). Plaintext dump retained locally (ENCRYPTION_KEY_BLOCKED)."
    fi

    # Off-host Google Drive sync check (Fail-closed interface)
    off_host_status="OFF_HOST_BACKUP_BLOCKED_CREDENTIAL"
    target_upload_file="${effective_enc_file:-$final_dump}"

    # Attempt Drive upload only if enabled, token file exists and encryption succeeded
    if [ "$GDRIVE_SYNC_ENABLED" = "1" ] && [ "$encryption_status" = "ENCRYPTION_SUCCESS" ] && [ -f "$GDRIVE_TOKEN_FILE" ] && [ -r "$GDRIVE_TOKEN_FILE" ]; then
      echo "Attempting off-host Google Drive sync for $(basename "$target_upload_file")..."
      upload_output=""
      if upload_output="$(python3 -c "
import sys, json
from pathlib import Path
sys.path.insert(0, '$(pwd)')
from scripts.gdrive_sync import sync_backup_file

try:
    res = sync_backup_file(
        local_path=Path('$target_upload_file'),
        folder_path='$GDRIVE_SUBFOLDER',
        root_folder_id='$GDRIVE_ROOT_FOLDER_ID',
        token_path=Path('$GDRIVE_TOKEN_FILE'),
        client_secret_path=Path('$GDRIVE_CLIENT_SECRET_FILE'),
    )
    print(json.dumps(res))
except Exception as e:
    sys.stderr.write(f'Drive sync failed: {e.__class__.__name__}\n')
    sys.exit(1)
" 2>&1)"; then
        off_host_status="OFF_HOST_SYNCED"
        echo "Status: OFF_HOST_SYNCED (Drive file uploaded and remote retention evaluated)."
      else
        off_host_status="OFF_HOST_BACKUP_BLOCKED_CREDENTIAL"
        echo "Notice: Off-host Google Drive sync failed or credentials invalid (OFF_HOST_BACKUP_BLOCKED_CREDENTIAL)."
      fi
    else
      echo "Notice: Off-host credentials or encryption not active (OFF_HOST_BACKUP_BLOCKED_CREDENTIAL)."
    fi

    # Retention decision
    if [ "$off_host_status" = "OFF_HOST_SYNCED" ]; then
      retention_status="RETENTION_PRUNED"
      run_retention_prune "$BACKUP_DIR" true
    else
      retention_status="RETENTION_DEFERRED_OFF_HOST_BLOCKED"
      run_retention_prune "$BACKUP_DIR" false
    fi

    # Metadata & Git commit
    git_sha="$(git rev-parse HEAD 2>/dev/null || echo "unknown")"
    db_image_digest="$(docker inspect --format='{{index .RepoDigests 0}}' "$DB_NAME" 2>/dev/null || echo "unknown")"
    bot_image_digest="$(docker inspect --format='{{index .RepoDigests 0}}' "$BOT_NAME" 2>/dev/null || echo "unknown")"
    utc_now="$(iso_timestamp_utc)"

    # Write secret-free atomic manifest using safe env serialization
    tmp_manifest="${manifest_file}.tmp"
    MANIFEST_TMP_FILE="$tmp_manifest" \
    MANIFEST_UTC_NOW="$utc_now" \
    MANIFEST_FINAL_DUMP="$final_dump" \
    MANIFEST_RAW_BYTES="$raw_bytes" \
    MANIFEST_RAW_SHA256="$raw_sha256" \
    MANIFEST_LOCAL_STATUS="$local_status" \
    MANIFEST_ENCRYPTION_STATUS="$encryption_status" \
    MANIFEST_EFFECTIVE_ENC_FILE="$effective_enc_file" \
    MANIFEST_ENC_BYTES="$enc_bytes" \
    MANIFEST_ENC_SHA256="$enc_sha256" \
    MANIFEST_OFF_HOST_STATUS="$off_host_status" \
    MANIFEST_RETENTION_STATUS="$retention_status" \
    MANIFEST_GIT_SHA="$git_sha" \
    MANIFEST_DB_IMAGE_DIGEST="$db_image_digest" \
    MANIFEST_BOT_IMAGE_DIGEST="$bot_image_digest" \
    MANIFEST_DB="$DB" \
    python3 -c "
import json, os
data = {
    'utc_timestamp': os.environ.get('MANIFEST_UTC_NOW'),
    'backup_file': os.environ.get('MANIFEST_FINAL_DUMP') if os.path.exists(os.environ.get('MANIFEST_FINAL_DUMP', '')) else None,
    'bytes': int(os.environ['MANIFEST_RAW_BYTES']) if os.environ.get('MANIFEST_RAW_BYTES') else None,
    'sha256': os.environ.get('MANIFEST_RAW_SHA256'),
    'local_status': os.environ.get('MANIFEST_LOCAL_STATUS'),
    'encryption_status': os.environ.get('MANIFEST_ENCRYPTION_STATUS'),
    'encrypted_file': os.environ.get('MANIFEST_EFFECTIVE_ENC_FILE') if os.environ.get('MANIFEST_EFFECTIVE_ENC_FILE') else None,
    'bytes_enc': int(os.environ['MANIFEST_ENC_BYTES']) if os.environ.get('MANIFEST_ENC_BYTES') and int(os.environ['MANIFEST_ENC_BYTES']) > 0 else None,
    'sha256_enc': os.environ.get('MANIFEST_ENC_SHA256') if os.environ.get('MANIFEST_ENC_SHA256') else None,
    'off_host_status': os.environ.get('MANIFEST_OFF_HOST_STATUS'),
    'retention_status': os.environ.get('MANIFEST_RETENTION_STATUS'),
    'git_release_sha': os.environ.get('MANIFEST_GIT_SHA'),
    'db_image_digest': os.environ.get('MANIFEST_DB_IMAGE_DIGEST'),
    'bot_image_digest': os.environ.get('MANIFEST_BOT_IMAGE_DIGEST'),
    'artifacts_inventory': {
        'database_target': os.environ.get('MANIFEST_DB'),
        'runbook_reference': 'docs/operations/EXTERNAL-MONITOR-CONTRACT.md'
    }
}
with open(os.environ['MANIFEST_TMP_FILE'], 'w') as f:
    json.dump(data, f, indent=2)
"
    mv "$tmp_manifest" "$manifest_file"
    chmod 600 "$manifest_file" 2>/dev/null || true
    echo "Manifest written: $manifest_file"
    ;;

  list)
    files="$(ls -1t "$BACKUP_DIR"/evcoffee-*.dump "$BACKUP_DIR"/evcoffee-*.dump.enc 2>/dev/null || true)"
    if [ -z "$files" ]; then
      echo "no backups found in $BACKUP_DIR"
    else
      echo "=== Recent Backups in $BACKUP_DIR ==="
      ls -lht "$BACKUP_DIR"/evcoffee-*.dump "$BACKUP_DIR"/evcoffee-*.dump.enc 2>/dev/null || true
    fi
    ;;

  validate)
    latest="$(ls -1t "$BACKUP_DIR"/evcoffee-*.dump "$BACKUP_DIR"/evcoffee-*.dump.enc 2>/dev/null | head -n1 || true)"
    if [ -z "$latest" ]; then
      echo "no backup found to validate in $BACKUP_DIR" >&2
      exit 1
    fi
    echo "Validating newest archive: $latest"

    tmp_list="$BACKUP_DIR/.tmp.validate.list"
    tmp_dec=""
    temp_key_file=""
    trap 'rm -f "$tmp_list" "$tmp_dec" 2>/dev/null || true; [ -n "$temp_key_file" ] && [ "$temp_key_file" != "$BACKUP_KEY_FILE" ] && rm -f "$temp_key_file" 2>/dev/null || true' EXIT

    target_archive="$latest"
    if [[ "$latest" == *.enc ]]; then
      if ! prepare_key_file temp_key_file; then
        echo "ERROR: Cannot validate encrypted archive $latest without encryption key (ENCRYPTION_KEY_BLOCKED)" >&2
        exit 1
      fi
      tmp_dec="$(mktemp "${BACKUP_DIR}/.tmp.dec.XXXXXX")"
      if ! openssl enc -d -aes-256-cbc -pbkdf2 -in "$latest" -out "$tmp_dec" -pass "file:$temp_key_file"; then
        echo "ERROR: Decryption failed for $latest (BACKUP_CORRUPTED)" >&2
        exit 1
      fi
      target_archive="$tmp_dec"
    fi

    if ! docker exec -i "$DB_NAME" pg_restore --list -f - < "$target_archive" > "$tmp_list" 2>&1; then
      echo "ERROR: Validation failed for $latest (BACKUP_CORRUPTED)" >&2
      exit 1
    fi

    echo "OK: $latest is a verified valid PostgreSQL custom-format archive (BACKUP_VALIDATED_LOCAL)."
    ;;

  status)
    latest_manifest="$(ls -1t "$BACKUP_DIR"/evcoffee-*.manifest.json 2>/dev/null | head -n1 || true)"
    if [ -z "$latest_manifest" ]; then
      echo "no backup manifest found in $BACKUP_DIR"
      exit 0
    fi
    echo "=== Newest Backup Manifest: $latest_manifest ==="
    cat "$latest_manifest"
    ;;

  prune)
    acquire_lock "$BACKUP_LOCK_FILE"
    run_retention_prune "$BACKUP_DIR" false
    ;;

  *)
    echo "usage: $0 {dump|list|validate|status|prune}" >&2
    exit 1
    ;;
esac
