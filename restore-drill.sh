#!/usr/bin/env bash
#
# EVCOFFEE Monthly Automated Restore Drill Engine
#
# Usage:
#   ./restore-drill.sh            execute full isolated restore drill on latest backup
#   ./restore-drill.sh status     show status of last completed restore drill receipt
#
# Subsystem Status Values:
#   RESTORE_DRILL_PASSED | RESTORE_DRILL_FAILED | RESTORE_DRILL_BLOCKED_ENCRYPTION_KEY | DRILL_PENDING
#
# Safety Guarantees:
#   - Runs only in isolated, uniquely named ephemeral container (evcoffee-drill-db-*)
#   - Never touches production volume (evcoffee-bale-pgdata) or production network
#   - Never executes secondary bot poller
#   - Full cleanup of container, network, volume, and plaintext dump on exit via trap

set -euo pipefail

cd "$(dirname "$0")"

DOCKER="${DOCKER:-docker}"
BACKUP_DIR="${BACKUP_DIR:-backups}"
BACKUP_KEY_FILE="${BACKUP_KEY_FILE:-/opt/data/keys/backup.key}"
GDRIVE_TOKEN_FILE="${GDRIVE_TOKEN_FILE:-/opt/data/google_token.json}"
GDRIVE_CLIENT_SECRET_FILE="${GDRIVE_CLIENT_SECRET_FILE:-/opt/data/google_client_secret.json}"
GDRIVE_ROOT_FOLDER_ID="${GDRIVE_ROOT_FOLDER_ID:-14KBouI_Swnhb39WcZ2CARX_bT1BelqIO}"
GDRIVE_SUBFOLDER="${GDRIVE_SUBFOLDER:-Monitoring/Backups}"
DRILL_LOCK_FILE="${DRILL_LOCK_FILE:-/tmp/evcoffee-restore-drill.lock}"
DRILL_RECEIPT_FILE="${DRILL_RECEIPT_FILE:-/opt/data/monitoring/restore_drill.json}"
POSTGRES_IMAGE="${POSTGRES_IMAGE:-postgres:16-alpine}"

command -v "$DOCKER" >/dev/null 2>&1 || { echo "ERROR: docker not found: $DOCKER" >&2; exit 3; }

docker() { command "$DOCKER" "$@"; }
iso_timestamp_utc() { date -u +"%Y-%m-%dT%H:%M:%SZ"; }

acquire_lock() {
  local lockfile="$1"
  if command -v flock >/dev/null 2>&1; then
    exec 9>"$lockfile"
    if ! flock -n 9; then
      echo "ERROR: Restore drill lock contention on $lockfile (LOCK_CONTENTION)" >&2
      exit 3
    fi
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

# ponytail: record receipt via python json atomic write; fail closed if receipt cannot be saved
record_receipt() {
  local status="$1"
  local backup_file="$2"
  local duration_s="$3"
  local rto_s="$4"
  local error_msg="${5:-}"

  local receipt_dir
  receipt_dir="$(dirname "$DRILL_RECEIPT_FILE")"
  mkdir -p "$receipt_dir"

  local tmp_receipt="${DRILL_RECEIPT_FILE}.tmp.$$"
  local utc_now
  utc_now="$(iso_timestamp_utc)"

  RECEIPT_TMP="$tmp_receipt" \
  RECEIPT_DEST="$DRILL_RECEIPT_FILE" \
  RECEIPT_UTC="$utc_now" \
  RECEIPT_STATUS="$status" \
  RECEIPT_BACKUP="$backup_file" \
  RECEIPT_DUR="$duration_s" \
  RECEIPT_RTO="$rto_s" \
  RECEIPT_ERR="$error_msg" \
  python3 -c "
import json, os, sys
data = {
    'utc_timestamp': os.environ.get('RECEIPT_UTC'),
    'status': os.environ.get('RECEIPT_STATUS'),
    'tested_backup_file': os.environ.get('RECEIPT_BACKUP'),
    'duration_seconds': float(os.environ.get('RECEIPT_DUR', 0)),
    'rto_seconds': float(os.environ.get('RECEIPT_RTO', 0)),
    'error_message': os.environ.get('RECEIPT_ERR') or None,
    'verification_scope': {
        'ephemeral_container_isolated': True,
        'production_volume_protected': True,
        'schema_and_query_smoke_passed': os.environ.get('RECEIPT_STATUS') == 'RESTORE_DRILL_PASSED'
    }
}
try:
    with open(os.environ['RECEIPT_TMP'], 'w') as f:
        json.dump(data, f, indent=2)
    os.replace(os.environ['RECEIPT_TMP'], os.environ['RECEIPT_DEST'])
except Exception as e:
    sys.stderr.write(f'ERROR: Failed to write receipt: {e}\n')
    sys.exit(1)
"
}

verify_manifest_checksum() {
  local archive_path="$1"
  local manifest_path
  local is_enc=0

  if [[ "$archive_path" == *.enc ]]; then
    is_enc=1
    manifest_path="${archive_path%.dump.enc}.manifest.json"
  else
    manifest_path="${archive_path%.dump}.manifest.json"
  fi

  if [ -f "$manifest_path" ] && [ -r "$manifest_path" ]; then
    echo "Verifying SHA-256 against manifest: $manifest_path..."
    local computed_hash
    computed_hash="$(compute_sha256 "$archive_path")"

    local expected_hash
    expected_hash="$(MANIFEST_PATH="$manifest_path" IS_ENC="$is_enc" python3 -c "
import json, os, sys
try:
    with open(os.environ['MANIFEST_PATH']) as f:
        m = json.load(f)
    if os.environ.get('IS_ENC') == '1':
        print(m.get('sha256_enc') or m.get('sha256') or '')
    else:
        print(m.get('sha256') or '')
except Exception:
    sys.exit(1)
" 2>/dev/null || echo "")"

    if [ -n "$expected_hash" ]; then
      if [ "$computed_hash" != "$expected_hash" ]; then
        echo "ERROR: SHA-256 mismatch for $archive_path (computed: $computed_hash, expected: $expected_hash)" >&2
        return 1
      fi
      echo "OK: SHA-256 verified successfully against manifest ($computed_hash)."
    fi
  fi
  return 0
}

cmd="${1:-run}"

case "$cmd" in
  status)
    if [ -f "$DRILL_RECEIPT_FILE" ]; then
      cat "$DRILL_RECEIPT_FILE"
    else
      echo "Status: DRILL_PENDING (No restore drill receipt found at $DRILL_RECEIPT_FILE)"
    fi
    exit 0
    ;;

  run)
    acquire_lock "$DRILL_LOCK_FILE"
    start_time="$(date +%s)"

    # Setup isolated scratch directory early for downloads/decryption
    scratch_dir="$(mktemp -d "${BACKUP_DIR}/.drill.XXXXXX")"
    chmod 700 "$scratch_dir"
    drill_id="$(basename "$scratch_dir" | sed 's/\.drill\.//')"
    drill_db_container="evcoffee-drill-db-${drill_id}"
    drill_net="evcoffee-drill-net-${drill_id}"
    drill_vol="evcoffee-drill-vol-${drill_id}"
    drill_env_file=""
    temp_key_file=""
    decrypted_dump=""

    # Trap unconditional cleanup of ephemeral drill resources
    trap '
      echo "Cleaning up ephemeral restore drill resources..."
      [ -n "$drill_env_file" ] && rm -f "$drill_env_file" 2>/dev/null || true
      rm -rf "$scratch_dir" 2>/dev/null || true
      [ -n "$temp_key_file" ] && [ "$temp_key_file" != "$BACKUP_KEY_FILE" ] && rm -f "$temp_key_file" 2>/dev/null || true
      docker rm -f "$drill_db_container" >/dev/null 2>&1 || true
      docker volume rm -f "$drill_vol" >/dev/null 2>&1 || true
      docker network rm "$drill_net" >/dev/null 2>&1 || true
    ' EXIT

    # 1. Locate newest backup archive (from remote Drive if configured or fallback to local)
    latest_archive=""
    if [ "${RESTORE_DRILL_FROM_REMOTE:-0}" = "1" ]; then
      echo "Attempting to download latest backup from Google Drive ($GDRIVE_SUBFOLDER)..."
      download_file="${scratch_dir}/downloaded_remote_backup.dump.enc"
      if [ -f "$GDRIVE_TOKEN_FILE" ] && [ -r "$GDRIVE_TOKEN_FILE" ] && python3 -c "
import sys
from pathlib import Path
sys.path.insert(0, '$(pwd)')
from scripts.gdrive_sync import GoogleDriveClient

try:
    c = GoogleDriveClient(
        token_path=Path('$GDRIVE_TOKEN_FILE'),
        client_secret_path=Path('$GDRIVE_CLIENT_SECRET_FILE'),
        root_folder_id='$GDRIVE_ROOT_FOLDER_ID',
    )
    folder_id = c.find_or_create_folder_path('$GDRIVE_SUBFOLDER'.split('/'))
    files = c.list_files_in_folder(folder_id)
    if not files:
        sys.exit(1)
    # Sort newest first
    files.sort(key=lambda x: x.get('name', ''), reverse=True)
    target = files[0]
    dest = Path('$download_file')
    c.download_file(target['id'], dest)
    print(f'Downloaded {target[\"name\"]} (id: {target[\"id\"]})')
except Exception as e:
    sys.stderr.write(f'Download failed: {e}\n')
    sys.exit(1)
"; then
        latest_archive="$download_file"
        echo "Successfully downloaded remote backup for restore drill: $latest_archive"
      else
        echo "Notice: Remote download failed or no remote backups found; checking local backups..."
      fi
    fi

    if [ -z "$latest_archive" ]; then
      latest_archive="$(ls -1t "$BACKUP_DIR"/evcoffee-*.dump "$BACKUP_DIR"/evcoffee-*.dump.enc 2>/dev/null | head -n1 || true)"
    fi

    if [ -z "$latest_archive" ]; then
      echo "ERROR: No backup archive found in $BACKUP_DIR to run drill" >&2
      record_receipt "RESTORE_DRILL_FAILED" "none" 0 0 "No backup archive found"
      exit 1
    fi

    echo "Found newest backup archive for drill: $latest_archive"

    # 2. Verify checksum against manifest before decryption/restoration
    if ! verify_manifest_checksum "$latest_archive"; then
      echo "ERROR: SHA-256 checksum verification failed for $latest_archive (RESTORE_DRILL_FAILED)" >&2
      record_receipt "RESTORE_DRILL_FAILED" "$latest_archive" 0 0 "SHA-256 checksum mismatch"
      exit 1
    fi

    # 3. Decrypt if needed
    target_dump="$latest_archive"
    if [[ "$latest_archive" == *.enc ]]; then
      if ! prepare_key_file temp_key_file; then
        echo "ERROR: Backup is encrypted but decryption key is missing (RESTORE_DRILL_BLOCKED_ENCRYPTION_KEY)" >&2
        record_receipt "RESTORE_DRILL_BLOCKED_ENCRYPTION_KEY" "$latest_archive" 0 0 "Encryption key missing"
        exit 1
      fi

      decrypted_dump="${scratch_dir}/decrypted.dump"
      touch "$decrypted_dump"
      chmod 600 "$decrypted_dump"
      echo "Decrypting archive for drill verification..."
      if ! openssl enc -d -aes-256-cbc -pbkdf2 -in "$latest_archive" -out "$decrypted_dump" -pass "file:$temp_key_file"; then
        echo "ERROR: Decryption failed for $latest_archive (RESTORE_DRILL_FAILED)" >&2
        record_receipt "RESTORE_DRILL_FAILED" "$latest_archive" 0 0 "OpenSSL decryption failed"
        exit 1
      fi
      target_dump="$decrypted_dump"
    fi

    # 4. Structural list check
    echo "Running structural validation (pg_restore --list)..."
    toc_file="${scratch_dir}/toc.list"
    # ponytail: use containerized pg_restore --list to inspect TOC without restoration
    if ! docker run --rm -i "$POSTGRES_IMAGE" pg_restore --list -f - < "$target_dump" > "$toc_file" 2>&1; then
      echo "ERROR: pg_restore --list structural validation failed (RESTORE_DRILL_FAILED)" >&2
      record_receipt "RESTORE_DRILL_FAILED" "$latest_archive" 0 0 "pg_restore --list failed"
      exit 1
    fi

    # 5. Spawn isolated ephemeral PostgreSQL container with generated password via mode-600 env file
    echo "Launching ephemeral PostgreSQL container: $drill_db_container..."
    docker network create "$drill_net" >/dev/null
    docker volume create "$drill_vol" >/dev/null

    # Generate ephemeral random password for drill database
    drill_pw="$(openssl rand -hex 16 2>/dev/null || date +%s%N)"
    drill_env_file="${scratch_dir}/.drill.env"
    touch "$drill_env_file"
    chmod 600 "$drill_env_file"
    cat <<EOF > "$drill_env_file"
POSTGRES_USER=event
POSTGRES_PASSWORD=${drill_pw}
POSTGRES_DB=event
PGPASSWORD=${drill_pw}
EOF

    docker run -d \
      --name "$drill_db_container" \
      --network "$drill_net" \
      -v "${drill_vol}:/var/lib/postgresql/data" \
      --label "com.eventcoffee.drill=true" \
      --env-file "$drill_env_file" \
      "$POSTGRES_IMAGE" >/dev/null

    # Wait for database readiness
    echo "Waiting for ephemeral database readiness..."
    ready=0
    for _ in $(seq 1 30); do
      if docker exec "$drill_db_container" pg_isready -U event -d event >/dev/null 2>&1; then
        ready=1
        break
      fi
      sleep 1
    done

    if [ "$ready" -ne 1 ]; then
      echo "ERROR: Ephemeral database failed to become ready (RESTORE_DRILL_FAILED)" >&2
      record_receipt "RESTORE_DRILL_FAILED" "$latest_archive" 0 0 "DB readiness probe timed out"
      exit 1
    fi

    # 6. Restore database from dump
    echo "Restoring database archive into ephemeral container..."
    restore_start="$(date +%s)"
    if ! docker exec -i --env-file "$drill_env_file" "$drill_db_container" \
      pg_restore -U event -d event --clean --if-exists < "$target_dump" >/dev/null 2>&1; then
      echo "ERROR: pg_restore execution failed in ephemeral container (RESTORE_DRILL_FAILED)" >&2
      record_receipt "RESTORE_DRILL_FAILED" "$latest_archive" 0 0 "pg_restore execution failed"
      exit 1
    fi
    restore_end="$(date +%s)"
    rto_s=$(( restore_end - restore_start ))

    # 7. Execute smoke and schema verification queries (tables, constraints/indexes, and SELECT 1)
    echo "Executing schema and smoke verification queries..."

    # Table count check
    tables_count="$(docker exec --env-file "$drill_env_file" "$drill_db_container" \
      psql -U event -d event -t -A -c "
        SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public';
      " 2>/dev/null || echo "0")"
    tables_count="$(echo "$tables_count" | tr -d '[:space:]')"

    if ! [[ "$tables_count" =~ ^[0-9]+$ ]] || [ "$tables_count" -lt 1 ]; then
      echo "ERROR: Table count verification failed ($tables_count tables found) (RESTORE_DRILL_FAILED)" >&2
      record_receipt "RESTORE_DRILL_FAILED" "$latest_archive" 0 0 "Zero public tables restored"
      exit 1
    fi

    # Constraint & Index presence check
    constraints_count="$(docker exec --env-file "$drill_env_file" "$drill_db_container" \
      psql -U event -d event -t -A -c "
        SELECT (SELECT count(*) FROM information_schema.table_constraints WHERE table_schema = 'public') +
               (SELECT count(*) FROM pg_indexes WHERE schemaname = 'public');
      " 2>/dev/null || echo "0")"
    constraints_count="$(echo "$constraints_count" | tr -d '[:space:]')"

    if ! [[ "$constraints_count" =~ ^[0-9]+$ ]] || [ "$constraints_count" -lt 1 ]; then
      echo "ERROR: Schema constraints/index count verification failed ($constraints_count constraints/indexes found) (RESTORE_DRILL_FAILED)" >&2
      record_receipt "RESTORE_DRILL_FAILED" "$latest_archive" 0 0 "Zero constraints or indexes found"
      exit 1
    fi

    # Read-only query probe
    smoke_probe="$(docker exec --env-file "$drill_env_file" "$drill_db_container" \
      psql -U event -d event -t -A -c "
        SELECT 1;
      " 2>/dev/null || echo "0")"
    smoke_probe="$(echo "$smoke_probe" | tr -d '[:space:]')"

    if [ "$smoke_probe" != "1" ]; then
      echo "ERROR: Read-only SELECT 1 query probe failed (RESTORE_DRILL_FAILED)" >&2
      record_receipt "RESTORE_DRILL_FAILED" "$latest_archive" 0 0 "Read-only query probe failed"
      exit 1
    fi

    end_time="$(date +%s)"
    total_duration=$(( end_time - start_time ))

    echo "OK: Restore drill passed successfully in ${total_duration}s (RTO: ${rto_s}s, tables: ${tables_count}, constraints/indexes: ${constraints_count}) (RESTORE_DRILL_PASSED)."
    record_receipt "RESTORE_DRILL_PASSED" "$latest_archive" "$total_duration" "$rto_s" ""
    ;;

  *)
    echo "usage: $0 {run|status}" >&2
    exit 1
    ;;
esac
