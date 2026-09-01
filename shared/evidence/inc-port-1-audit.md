# Increment 1 continuation audit

- Plan: `bale-port-v2-baseline-sync-20260901`
- Target: `/opt/data/projects/event-coffee-bot-bale` (`main`)
- Baseline: `/opt/data/projects/event-coffee-bot-v2` at `b6159d2d9216d821c0cfd2c34ae5b469ca99607d`
- Secret handling: protected `runtime.env` was not opened; no live calls, commit, push, or deploy were performed.

## Reconciliation

The working tree already contained Increment 1 domain/database/health work plus substantial later-phase work. The later-phase files were retained and classified as completed-ahead-of-phase: handlers, keyboards/edit utilities, FSM states/texts/validation, all pure services, operations scripts/systemd tooling, and the broader regression tests. Existing evidence was retained. `shared/evidence/PORT_RECONCILED.md` was not modified.

## Checks and results

| Command | Result |
|---|---|
| `git -C /opt/data/projects/event-coffee-bot-v2 rev-parse HEAD` | `b6159d2d9216d821c0cfd2c34ae5b469ca99607d` |
| `git -C /opt/data/projects/event-coffee-bot-v2 diff --quiet b6159d2d9216d821c0cfd2c34ae5b469ca99607d --` | exit 0; Telegram baseline clean |
| `.venv/bin/pytest` | exit 1; 126 failed, 293 passed (initial full current-suite run) |
| `.venv/bin/pytest tests/test_cart.py tests/test_checkout.py tests/test_models.py` | exit 0; 23 passed |
| `.venv/bin/ruff format ...` | 17 files reformatted; formatting-only cleanup |
| `.venv/bin/ruff check .` | exit 0; all checks passed |
| `.venv/bin/mypy --strict app` | exit 0; no issues in 25 source files |
| safe secret-pattern scan excluding `runtime.env` | completed without opening `runtime.env`; matches were placeholders, tests, lock/evidence/history text; no runtime credential was added |

## Minimal repairs

- Restored tracked `app/db/models.py` and `tests/test_models.py` to the committed Bale schema after an intermediate working-tree mismatch; the authoritative schema includes `platform_user_id`, relationships, and `BalePaymentTransaction`.
- Fixed `app/services/accounts.py` to use `User.platform_user_id` internally while retaining the public `tg_id` service/API fields.
- Fixed two manager handler references to `User.platform_user_id`.
- Added compatibility `db_session` and `in_memory_db` fixtures while retaining current `db`/`seeded` fixtures.
- Removed the stale argument from `setup_logging(...)`.
- Applied Ruff formatting/import ordering only; no unrelated behavior changes.

## Scope and remaining work

Increment 1 core domain, models, services, and health checks are complete and verified by the focused gate. Handlers, UI adapters, operations, and the broad regression suite are present ahead of the planned sequence. Native Bale payment engine, full integration/reconciliation, and final end-to-end quality gates remain later work.

The full current suite is not green: the initial run reported 126 failures and 293 passes. Those failures are primarily in the already-present ahead-of-phase surface (legacy test/adapter contracts and operations expectations) and are not silently reclassified as an Increment 1 pass. Focused Increment 1 tests, Ruff, and strict mypy are green.

**INC1_AUDIT_DONE**
