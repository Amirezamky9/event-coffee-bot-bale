# Research Evidence & Architectural Decision Summary

**Provenance Path:** `/opt/data/event-coffee-monitoring-backup-research.md`  
**Date:** 2026-09-01  
**Source:** Upstream Monitoring & Backup Research Report  
**System:** EVENT Coffee Bale Store (v2) (`event-coffee-bot-bale`)
**Upstream reference:** The source report is retained as research attribution only; its provider-specific operational instructions are not applicable to this Bale deployment.
**Attribution note:** Historical provider terminology in the source report is not an instruction.

---

## 1. Architectural Decisions

1. **In-Host Observability:** Lightweight, low-overhead native checks (`HEALTHCHECK` in Dockerfile, `unless-stopped` restart policy, and periodic host watchdog script via scheduler).
2. **Off-Host Observability:** Independent external monitor (e.g. Uptime Kuma) probing synthetic low-information `/health` endpoint over separate network/account.
3. **Alerting Strategy:** Direct Bale Bot API alerts to the configured Bale admin runtime destination with state deduplication, grouping, and cooldown (60m). All messages scrubbed of tokens, passwords, customer PII, and raw stack traces. Secondary fallback route deferred to `SECONDARY_ALERT_PENDING`.
4. **Backup Pipeline:** Daily consistent online backup using `pg_dump -Fc` to same-filesystem temporary file, SHA-256 integrity verification, `pg_restore --list` structural TOC validation, atomic rename, OpenSSL AES-256-CBC/PBKDF2 symmetric encryption, and secret-free JSON manifest generation.
5. **Retention Policy:** 14 daily, 8 weekly (Sundays), 6 monthly (1st of month). Pruning runs **only** after local and off-host backups are validated; at least one valid backup is always retained.
6. **Restore Verification:** Monthly automated restore drill in an isolated, ephemeral PostgreSQL container to prove real data restorability and measure RTO without mutating production volumes or starting a second Bale poller.

---

## 2. Rejected Heavy Stack

The following components were evaluated and explicitly rejected for the current 2-CPU, ~3 GiB RAM host:
- **Prometheus + Alertmanager + Grafana + cAdvisor / node-exporter:** Too heavy memory footprint and maintenance overhead for a 2-container deployment.
- **OpenTelemetry / Distributed Tracing:** Unnecessary complexity and high cardinality risk.
- **Continuous WAL Streaming (pgBackRest / Barman):** Overkill for 24-hour RPO requirements.
- **Continuous Background Alerting Daemons:** Simple scheduled watchdog scripts with state persistence provide lower resource consumption and fail-safe predictability.

---

## 3. Explicit Subsystem Status Semantics

To prevent false confidence and ensure transparency across operations tooling:

- **Local Backup Status:**
  - `BACKUP_VALIDATED_LOCAL`: `pg_dump -Fc` succeeded, non-empty, SHA-256 computed, and `pg_restore --list` passed.
  - `BACKUP_CORRUPTED`: Dump command failed, produced 0 bytes, or `pg_restore --list` failed.
  - `BACKUP_FAILED_DISK`: Insufficient host disk space prior to dump.
- **Encryption Status:**
  - `ENCRYPTION_SUCCESS`: Archive encrypted via AES-256-CBC/PBKDF2 with validated key.
  - `ENCRYPTION_KEY_BLOCKED`: Key file (`/opt/data/keys/backup.key`) or env key missing; plaintext dump kept locally.
- **Off-Host Sync Status:**
  - `OFF_HOST_SYNCED`: Archive successfully transferred and verified at off-host target.
  - `OFF_HOST_BACKUP_BLOCKED_CREDENTIAL`: No pre-authorized off-host storage credentials available.
- **Watchdog Status:**
  - `WATCHDOG_ARMED`: All 9 host checks passed (Exit code 0).
  - `ALERT_ACTIVE`: One or more checks failed; deduplicated alert dispatched (Exit code 1 or 2).
  - `LOCK_CONTENTION`: Another watchdog run is in progress (Exit code 3).
- **Restore Drill Status:**
  - `RESTORE_DRILL_PASSED`: Backup decrypted, restored to ephemeral DB, and passed schema/smoke queries.
  - `RESTORE_DRILL_FAILED`: Restoration, schema integrity, or smoke query failed.
  - `RESTORE_DRILL_BLOCKED_ENCRYPTION_KEY`: Cannot decrypt backup archive due to missing key.
  - `DRILL_PENDING`: No restore drill has been executed yet.
- **External Monitor Status:**
  - `EXTERNAL_MONITOR_PENDING`: External monitor contract documented; off-host probe setup pending operator action.
- **Scheduler Install Status:**
  - `SCHEDULER_INSTALLED`: Systemd timer or cron job installed and active on target server.
  - `NOT_INSTALLED_BY_OWNER_DECISION`: Target-server installer package delivered; scheduler omitted on current host per explicit owner decision (/opt/data/event-coffee-scheduler-owner-decision.md).
  - `SCHEDULER_INSTALL_PENDING`: Scheduler templates ready; installation pending operator execution.

---

## 4. Operational & Security Constraints

- **Zero PII & Secrets:** No Bale bot tokens, database passwords, customer names, phone numbers, postal addresses, or payment receipt photos in logs, manifests, watchdog alerts, or telemetry.
- **Single Poller Rule:** Exactly one long-polling Bale bot instance per Bale bot token. Restore drills must never start a poller with production credentials.
- **Volume Protection:** `evcoffee-bale-pgdata` is production-critical and must never be mounted by drill containers or deleted by automated scripts.
- **Locking & Concurrency:** All backup, watchdog, and restore scripts acquire non-blocking file locks (`flock`) to prevent concurrent execution races.
