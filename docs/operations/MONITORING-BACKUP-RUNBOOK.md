# Operations Runbook: Monitoring, Backups & Recovery

**Target Environment:** EVENT Coffee Bale Store
**Primary Host:** Linux (Docker runtime)
**Primary Operator / Admin:** configured Bale admin (runtime-only)

---

## 1. Daily Operations & Routine Commands

### 1.1 Local Database Backup
To take an immediate, verified local backup:
```bash
./backup.sh dump
```
- Performs disk preflight check (requires $\ge 500\text{ MB}$ and $\ge 10\%$ free).
- Takes consistent snapshot with `pg_dump -Fc`.
- Validates archive structure via `pg_restore --list`.
- Calculates SHA-256 and records secret-free JSON manifest.
- Encrypts via AES-256-CBC if key is available (`/opt/data/keys/backup.key`).

To inspect backup history and status:
```bash
./backup.sh list      # list all backup archives with sizes and timestamps
./backup.sh validate  # decrypt (if needed) and run pg_restore --list on newest backup
./backup.sh status    # display manifest details of the newest backup
./backup.sh prune     # run 14d/8w/6m retention evaluator safely
```

### 1.2 Host Watchdog Check
To run the 9-point host watchdog probe manually:
```bash
./watchdog.sh
```
Checks evaluated:
1. `bot_container_running`
2. `bot_docker_healthy`
3. `bot_restart_count`
4. `bot_heartbeat_fresh` (last update/poll $\le 180\text{s}$)
5. `db_query_probe` (`SELECT 1` query)
6. `host_disk_space` ($\ge 2\text{ GB}$ and $\ge 15\%$ free)
7. `host_ram_available` ($\ge 256\text{ MB}$ available)
8. `backup_freshness` (latest backup $\le 26\text{ hours}$ old)
9. `restore_drill_freshness` (latest drill $\le 35\text{ days}$ old)

To view current watchdog state:
```bash
./watchdog.sh status
```

---

## 2. Restore Drill & Disaster Recovery

### 2.1 Monthly Restore Drill
Automated restore drills verify backup archives without risking production data:
```bash
./restore-drill.sh
```
- Finds the newest backup archive in `backups/`.
- Verifies SHA-256 integrity against the manifest.
- Decrypts into an isolated temporary directory (`chmod 0700`).
- Launches an ephemeral PostgreSQL container (`evcoffee-drill-db-*`) on an isolated network.
- Restores database contents via `pg_restore`.
- Executes read-only schema, table row count, constraint, and index validation queries.
- Records atomic receipt to `/opt/data/monitoring/restore_drill.json`.
- Guaranteed automatic cleanup of all temporary containers, networks, volumes, and plaintext dumps on script exit (`trap`).

### 2.2 Production Disaster Recovery (Rollback / Restore)
In the event of total database corruption or hardware failure:

1. **Stop Polling Immediately:**
   ```bash
   ./docker-run-bale.sh down
   ```
2. **Select Valid Backup:**
   Identify the latest verified backup from `./backup.sh list` or `/opt/data/monitoring/watchdog_state.json`.
3. **Decrypt Backup:**
   ```bash
   openssl enc -d -aes-256-cbc -pbkdf2 -in backups/evcoffee-<ts>.dump.enc -out /tmp/restore.dump -pass file:/opt/data/keys/backup.key
   ```
4. **Prepare the Existing Database:**
   ```bash
   # The routine runner is bot-only; it preserves evcoffee-bale-pgdata, the existing DB, network, and volume.
   ./docker-run-bale.sh up
   Any database replacement or reconnect requires a separately approved operator procedure.
5. **Restore Dump:**
   ```bash
   docker exec -i evcoffee-bale-db pg_restore -U event -d event --clean --if-exists < restore.dump
   rm -f restore.dump
   ```
6. **Verify Data & Start Bot:**
   ```bash
   docker exec evcoffee-bale-db psql -U event -d event -c "SELECT count(*) FROM products;"
   ./docker-run-bale.sh status
   ```

The runner intentionally does not delete or replace a live database container or volume. Any destructive recovery requires a separately approved operator procedure outside the routine Bale runner.

---

## 3. Safe Credential & Encryption Key Provisioning

### 3.1 Backup Encryption Key
1. Generate a secure 256-bit symmetric key:
   ```bash
   mkdir -p /opt/data/keys
   chmod 700 /opt/data/keys
   openssl rand -base64 32 > /opt/data/keys/backup.key
   chmod 600 /opt/data/keys/backup.key
   ```
2. Once provisioned, `./backup.sh` will automatically encrypt dumps (`ENCRYPTION_SUCCESS`) and delete local plaintext files.

### 3.2 Off-Host Google Drive Sync (Optional)
1. Place pre-authorized service account / OAuth token in an isolated configuration file.
2. Status will transition from `OFF_HOST_BACKUP_BLOCKED_CREDENTIAL` to `OFF_HOST_SYNCED` once the adapter is active.

---

## 4. Current Subsystem Status Summary

| Subsystem | Current Status | Action Required |
|---|---|---|
| Bot & Heartbeat | `OPERATIONAL` | Managed via `./docker-run-bale.sh` |
| Local Backup | `BACKUP_VALIDATED_LOCAL` | Fully operational via `./backup.sh` |
| Encryption | `ENCRYPTION_SUCCESS` / `ENCRYPTION_KEY_BLOCKED` | Provision `/opt/data/keys/backup.key` |
| Off-Host Sync | `OFF_HOST_SYNCED` / `OFF_HOST_BACKUP_BLOCKED_CREDENTIAL` | Configure off-host storage credentials |
| Watchdog | `WATCHDOG_ARMED` | Fully operational via `./watchdog.sh` |
| Restore Drill | `RESTORE_DRILL_PASSED` / `DRILL_PENDING` | Run `./restore-drill.sh` monthly |
| Scheduler | `NOT_INSTALLED_BY_OWNER_DECISION` | Installer package ready for target server |
| External Monitor | `EXTERNAL_MONITOR_PENDING` | Follow `EXTERNAL-MONITOR-CONTRACT.md` |

---

## 5. Target-Server Scheduler Setup Runbook & Acceptance Checklist

When deploying EVENT Coffee v2 to a target server where cron or systemd scheduling is authorized:

### 5.1 Target-Server Deployment Order
1. **Repository Setup:** Clone repository to target directory.
2. **Environment & Secrets:** Provision `.env`, backup encryption key (`/opt/data/keys/backup.key`, mode `0600`), and optional Drive credentials (`/opt/data/google_token.json`, mode `0600`).
3. **No Automatic OS Package Installation:** The installer **never** installs or modifies OS packages automatically (apt, yum, pacman, etc.). System packages (`docker`, `systemd`, `cron`) must be installed beforehand by the target-server administrator.
4. **Preflight Validation:** Run non-mutating preflight checks to validate scripts, permissions, Docker daemon access, encryption key security, container names, and disk space:
   ```bash
   ./install-operations.sh preflight
   ```
5. **Dry-Run Inspection:** Preview the exact generated unit files or crontab marker blocks:
   ```bash
   ./install-operations.sh dry-run --mode auto
   ```
6. **Installation Execution:** Install scheduled operations (fails closed if preflight fails):
   ```bash
   ./install-operations.sh install
   ```
7. **Read-Back Verification:** Verify scheduler status and manual dispatch helpers:
   ```bash
   ./install-operations.sh status
   ./install-operations.sh run watchdog
   ```

### 5.2 Post-Installation Acceptance Checklist
Verify each item below on the target host:
- [ ] Preflight validation passes with exit code 0 (`./install-operations.sh preflight`).
- [ ] No automatic OS package installation was attempted.
- [ ] `./install-operations.sh status` reports `Status: SCHEDULER_INSTALLED`.
- [ ] Unrelated user crontab entries and unrelated systemd units remain intact.
- [ ] `./install-operations.sh run watchdog` executes successfully with exit code 0.
- [ ] `./install-operations.sh run backup` executes successfully and produces a valid manifest.
- [ ] `./operations-status.sh` reports `SCHEDULER_INSTALLED` on the target host (and `NOT_INSTALLED_BY_OWNER_DECISION` on the owner-decision host).
- [ ] External monitor status remains tracked (`EXTERNAL_MONITOR_PENDING` until remote probe is armed).
- [ ] `./install-operations.sh uninstall` (or `rollback`) cleanly removes only EVENT Coffee units/entries while preserving unrelated entries.
