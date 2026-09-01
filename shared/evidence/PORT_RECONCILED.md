PORT_RECONCILED

# Port Reconciliation & Alignment Report: Bale Coffee Bot vs Telegram Reference Baseline

- **Generated Timestamp:** 2026-09-01T16:45:00Z
- **Telegram Baseline Reference SHA:** `b6159d2d9216d821c0cfd2c34ae5b469ca99607d` (`/opt/data/projects/event-coffee-bot-v2`)
- **Bale Target Repository:** `/opt/data/projects/event-coffee-bot-bale` (Branch `main`)
- **Token Configuration Check:** Verified existence of token path `/opt/data/coding/secure/bale-coffee/runtime.env` without reading or exposing secrets.

---

## 1. Reconciliation Methodology & Artifact Boundaries

Reconciliation was computed using read-only Git object inspection (`git ls-tree -r` for baseline at commit `b6159d2d9216d821c0cfd2c34ae5b469ca99607d` and `git ls-files` for Bale tracked trees) and safe SHA comparison:
- All build artifacts (`.pytest_cache`, `__pycache__`, `.venv`, egg-info, temp files) and local untracked working files are excluded from core repository metrics to ensure deterministic accounting.
- Historical evidence files under `shared/evidence/` and task briefs under `shared/task-briefs/` in the Bale repository are accounted as documentation/evidence assets.

---

## 2. Tracked File Inventory & Structural Overlap

### High-Level Summary

| Metric | Count | % of Baseline (110) | % of Bale (55) |
|---|---|---|---|
| **Baseline Tracked Files** | 110 | 100.00% | - |
| **Bale Tracked Files** | 55 | 50.00% | 100.00% |
| **Common File Paths** | 27 | 24.55% | 49.09% |
| **Byte-Identical Common Files** | 1 | 0.91% | 1.82% (3.70% of common) |
| **Differing Common Files** | 26 | 23.64% | 47.27% (96.30% of common) |
| **Baseline-Only File Paths** | 83 | 75.45% | - |
| **Bale-Only File Paths** | 28 | - | 50.91% |

### Categorized Breakdown Table

| Category | Baseline Files | Bale Tracked Files | Common Paths | Byte-Identical | Differing | Baseline Only | Bale Only |
|---|---|---|---|---|---|---|---|
| **Root Config / Tooling** | 15 | 10 | 10 | 1 (`.python-version`) | 9 | 5 | 0 |
| **Documentation** | 17 | 4 | 0 | 0 | 0 | 17 | 4 |
| **App Core (`app/`)** | 11 | 6 | 6 | 0 | 6 | 5 | 0 |
| **Handlers (`app/handlers/`)** | 4 | 4 | 4 | 0 | 4 | 0 | 0 |
| **Database (`app/db/`)** | 3 | 3 | 3 | 0 | 3 | 0 | 0 |
| **Services (`app/services/`)** | 7 | 0 | 0 | 0 | 0 | 7 | 0 |
| **Operations / Scripts / Systemd** | 16 | 2 | 2 | 0 | 2 | 14 | 0 |
| **Tests (`tests/`)** | 37 | 8 | 2 | 0 | 2 | 35 | 6 |
| **Shared Evidence & Briefs** | 0 | 18 | 0 | 0 | 0 | 0 | 18 |
| **Total** | **110** | **55** | **27** | **1** | **26** | **83** | **28** |

---

## 3. Path-Level Details

### 3.1 Byte-Identical Common Files (1 path)
- `.python-version`

### 3.2 Differing Common Paths (26 paths)
- `.dockerignore`
- `.env.example`
- `.github/workflows/ci.yml`
- `.gitignore`
- `ARCHITECTURE.md`
- `Dockerfile`
- `README.md`
- `app/__init__.py`
- `app/bot.py`
- `app/config.py`
- `app/db/__init__.py`
- `app/db/engine.py`
- `app/db/models.py`
- `app/handlers/__init__.py`
- `app/handlers/customer.py`
- `app/handlers/errors.py`
- `app/handlers/manager.py`
- `app/health.py`
- `app/health_probe.py`
- `app/logging_setup.py`
- `backup.sh`
- `docker-run.sh`
- `pyproject.toml`
- `tests/__init__.py`
- `tests/conftest.py`
- `uv.lock`

### 3.3 Baseline-Only Paths (83 paths)
- **Root & Documentation (22):** `.project-complete`, `DECISIONS.md`, `E2E_REPORT.md`, `SECURITY_NOTES.md`, `TEST_REPORT.md`, `docs/engineering/ADMIN-CHECKOUT-DESIGN.md`, `docs/engineering/R0-DESIGN-PLAN.md`, `docs/engineering/R0-ENGINEERING-PLAN.md`, `docs/engineering/TASK-LEDGER.md`, `docs/engineering/evidence/admin-product.md`, `docs/engineering/evidence/baseline-review.md`, `docs/engineering/evidence/ci.md`, `docs/engineering/evidence/final-gates.md`, `docs/engineering/evidence/final-ux-remediation.md`, `docs/engineering/evidence/inc-01.md`, `docs/engineering/evidence/inc-02.md`, `docs/engineering/research/coffee-bot-ux-copy-audit.md`, `docs/operations/BACKUP-MANIFEST-SCHEMA.json`, `docs/operations/EXTERNAL-MONITOR-CONTRACT.md`, `docs/operations/MONITORING-BACKUP-RUNBOOK.md`, `docs/operations/RESEARCH-EVIDENCE.md`, `docs/operations/RESTORE-DRILL.md`
- **Application Core & Domain Services (12):** `app/edit_utils.py`, `app/keyboards.py`, `app/states.py`, `app/texts.py`, `app/validation.py`, `app/services/__init__.py`, `app/services/accounts.py`, `app/services/cart.py`, `app/services/catalog.py`, `app/services/checkout.py`, `app/services/products.py`, `app/services/purchase.py`
- **Operations, Systemd & Scripts (14):** `backups/.gitkeep`, `install-operations.sh`, `operations-status.sh`, `restore-drill.sh`, `uninstall-operations.sh`, `watchdog.sh`, `scripts/credentials.py`, `scripts/gdrive_sync.py`, `systemd/evcoffee-backup.service`, `systemd/evcoffee-backup.timer`, `systemd/evcoffee-restore-drill.service`, `systemd/evcoffee-restore-drill.timer`, `systemd/evcoffee-watchdog.service`, `systemd/evcoffee-watchdog.timer`
- **Regression Test Suites (35 test files):**
  - `tests/test_admin_customer_search_increment8.py`
  - `tests/test_admin_customer_xlsx_export_increment10.py`
  - `tests/test_admin_products.py`
  - `tests/test_backup.py`
  - `tests/test_cart.py`
  - `tests/test_catalog.py`
  - `tests/test_checkout.py`
  - `tests/test_checkout_edit_flow.py`
  - `tests/test_credentials.py`
  - `tests/test_customer_orders_admin_increment7.py`
  - `tests/test_customer_profile_increment6.py`
  - `tests/test_docker_run.py`
  - `tests/test_fsm_cancel.py`
  - `tests/test_functional_qa_remediation.py`
  - `tests/test_gdrive_sync.py`
  - `tests/test_grind_removal_increment4.py`
  - `tests/test_health_heartbeat.py`
  - `tests/test_health_probe.py`
  - `tests/test_inventory_lifecycle_increment3.py`
  - `tests/test_inventory_schema_increment1.py`
  - `tests/test_keyboards.py`
  - `tests/test_operations_artifacts.py`
  - `tests/test_order_tracking.py`
  - `tests/test_order_tracking_communication_increment11.py`
  - `tests/test_package_markup_increment9.py`
  - `tests/test_packaging.py`
  - `tests/test_product_pricing_increment2.py`
  - `tests/test_prompt_cleanup.py`
  - `tests/test_purchase.py`
  - `tests/test_receipt_consistency_increment5.py`
  - `tests/test_rendering.py`
  - `tests/test_restore_drill.py`
  - `tests/test_scheduler_install.py`
  - `tests/test_validation.py`
  - `tests/test_watchdog.py`

### 3.4 Bale-Only Paths (28 paths)
- **Documentation (4):** `docs/architecture.md`, `docs/discovery.md`, `docs/payment-api.md`, `docs/spec.md`
- **Shared Evidence & Briefs (18):** `shared/task-briefs/phase1-discovery-design.md`, `shared/task-briefs/phase2-inc1-scaffolding.md`, `shared/evidence/inc1-execution-output.jsonl`, `shared/evidence/inc1-execution-result.json`, `shared/evidence/inc1-exitcode`, `shared/evidence/inc1-fix-bash-syntax.log`, `shared/evidence/inc1-fix-docker-build.log`, `shared/evidence/inc1-fix-format.log`, `shared/evidence/inc1-fix-lint.log`, `shared/evidence/inc1-fix-mypy.log`, `shared/evidence/inc1-fix-summary.log`, `shared/evidence/inc1-fix-sync.log`, `shared/evidence/inc1-fix-test-results.log`, `shared/evidence/inc1-independent-review.json`, `shared/evidence/inc1-lint.txt`, `shared/evidence/inc1-mypy.txt`, `shared/evidence/inc1-plan-run.json`, `shared/evidence/inc1-test-results.txt`
- **Bale Unit Test Modules (6):** `tests/test_bot.py`, `tests/test_config.py`, `tests/test_engine.py`, `tests/test_health.py`, `tests/test_models.py`, `tests/test_operations.py`

---

## 4. Duplicate Scaffold & Domain Implementation Disposition

1. **Evidence and Task Briefs:**
   - All `shared/evidence/*` and `shared/task-briefs/*` artifacts are **preserved verbatim** as historical compliance and review records.
2. **Parallel Scaffold vs Production Code:**
   - Any interim or duplicate scaffolding in Bale across domain, services, inventory, admin, customer, backup, and monitoring that diverged from the verified baseline is **superseded**.
   - The battle-tested, accepted Telegram domain logic (`app/services/*`, `app/validation.py`, `app/texts.py`, `app/keyboards.py`, `app/edit_utils.py`, `app/states.py`) must be cleanly ported into this separate Bale repository rather than reinvented from scratch.

---

## 5. Regression Test Count & Comparison

- **Baseline Regression Test Suites:** 35 `test_*.py` files (total 37 test files including `conftest.py` and `__init__.py`).
- **Current Bale Tracked Test Modules:** 6 `test_*.py` files (`test_bot.py`, `test_config.py`, `test_engine.py`, `test_health.py`, `test_models.py`, `test_operations.py` + `conftest.py` + `__init__.py` = 8 total tracked test files).
- **Target Regression Porting Requirement:** The 35 baseline regression test suites must be systematically adapted and incorporated to maintain identical business logic fidelity.

---

## 6. Remaining Work Enumeration

### 6.1 Thin Adapter Work
- **Bale Custom Transport:** Configure aiogram `TelegramAPIServer` pointing to `https://tapi.bale.ai/bot{token}/{method}` and file endpoint `https://tapi.bale.ai/file/bot{token}/{path}`.
- **Message & Keyboard Adapters:** Ensure inline keyboard layouts, photo uploads, callback query formats, and caption lengths conform to Bale API constraints.
- **Error & Exception Wrapping:** Adapt error handlers and webhook/polling health probes for Bale network idiosyncrasies.

### 6.2 Payment Engine Work
- **Rail A (Manual Card-to-Card Receipt Flow):** Photo upload handling, maximum 2 receipt attempts, multi-admin broadcast, and two-stage accept/reject workflow.
- **Rail B (Bale Native Payment API):** Integration with `sendInvoice`, `pre_checkout_query` verification, `successful_payment` handling, and server-side `inquireTransaction` reconciliation.

---

## 7. Safety, Security & Operational Invariants

1. **Admin Authorization:** Candidate admin ID `12345678` is **UNVERIFIED**.
2. **Bootstrap Status:** Admin bootstrap mechanism is **LOCKED**.
3. **Enrollment Policy:** Public enrollment / self-registration is strictly **FORBIDDEN**.
4. **Payment Environment:** Payment processing is configured for **SANDBOX / MOCK ONLY** with **NO LIVE CHARGES**.

---

## 8. Blockers & Pre-conditions

- None for port reconciliation. Porting execution can proceed directly from baseline SHA `b6159d2d9216d821c0cfd2c34ae5b469ca99607d`.
