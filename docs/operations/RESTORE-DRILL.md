# Automated Restore Drill Procedure & Acceptance Specification

**Target:** Monthly verification of EVENT Coffee PostgreSQL backups  
**Cadence:** Monthly (1st of every month at 04:00 UTC)  
**Tool:** `restore-drill.sh`  

---

## 1. Safety & Blast Radius Guarantees

1. **Ephemeral Resources Only:** Every drill runs inside an ephemeral, uniquely-tagged PostgreSQL container (`evcoffee-drill-db-<uuid>`) connected to an isolated bridge network (`evcoffee-drill-net-<uuid>`).
2. **Production Volume Protection:** The Bale production volume `evcoffee-bale-pgdata` is NEVER mounted, read, or modified by the restore drill script.
3. **No Telegram Poller Execution:** The drill verifies only the database storage layer. It never launches a bot poller with production credentials, avoiding Telegram HTTP 409 poller conflicts.
4. **Guaranteed Cleanup:** The script registers a POSIX shell `trap` ensuring that temporary containers, networks, volumes, and decrypted dump files are unconditionally removed upon script exit (whether successful, failed, or interrupted).

---

## 2. Procedure Steps

1. **Archive Selection & Integrity:**
   - Finds the most recent `.dump` or `.dump.enc` file in `backups/`.
   - If encrypted, verifies encryption key exists (`/opt/data/keys/backup.key` or `$BACKUP_ENCRYPTION_KEY`). If missing, exits with `RESTORE_DRILL_BLOCKED_ENCRYPTION_KEY`.
   - Matches SHA-256 against the corresponding `.manifest.json`.

2. **Decryption (if encrypted):**
   - Decrypts via OpenSSL AES-256-CBC into a temporary directory with `chmod 0700`.

3. **Structural Validation:**
   - Runs `pg_restore --list` to verify archive table-of-contents without restoring.

4. **Ephemeral Database Spin-up:**
   - Launches PostgreSQL 16 Alpine container with matching database name and user.
   - Waits for `pg_isready` readiness check.

5. **Restoration:**
   - Restores archive using `pg_restore -U event -d event`.

6. **Automated Smoke Queries & Acceptance Criteria:**
   - Table existence check: `users`, `products`, `orders`, `order_items`, `payment_receipts`, `order_events`.
   - Non-zero count check on reference tables (e.g. `products`).
   - Foreign key and index presence check.
   - Read-only test query: `SELECT count(*) FROM orders WHERE status = 'delivered'`.

7. **Receipt Generation:**
   - Records duration (RTO), timestamp, tested archive name, and status (`RESTORE_DRILL_PASSED` or `RESTORE_DRILL_FAILED`) to `/opt/data/monitoring/restore_drill.json`.

---

## 3. Subsystem Status Semantics

- `RESTORE_DRILL_PASSED`: Full restore drill succeeded, smoke queries passed, and receipt recorded.
- `RESTORE_DRILL_FAILED`: Error occurred during decryption, container startup, pg_restore, or smoke testing.
- `RESTORE_DRILL_BLOCKED_ENCRYPTION_KEY`: Backup is encrypted but no decryption key was available.
- `DRILL_PENDING`: Default state before first drill is executed.
