# Increment 1 recovery audit

- Plan: `bale-port-v2-baseline-sync-20260901`
- Target: `/opt/data/projects/event-coffee-bot-bale` (`main`)
- Baseline: `/opt/data/projects/event-coffee-bot-v2` at `b6159d2d9216d821c0cfd2c34ae5b469ca99607d`
- Secret handling: protected `runtime.env` was not opened, read, printed, logged, hashed, or modified; no live call, commit, push, payment, or deployment was performed.

## Recovery and reconciliation

- Restored the authoritative Bale model schema, including `User.platform_user_id`, relationships, and `BalePaymentTransaction`.
- Restored the deleted tracked `tests/test_models.py` with the authoritative model/relationship coverage.
- Reconciled internal service, handler, and test ORM references to `platform_user_id`; retained `tg_id` as the intentional public service argument and serialized/customer-callback field.
- Added the missing additive `payment_method` and `bale_transaction_id` migrations so existing SQLite/PostgreSQL schemas load the restored model without dropping data.
- Kept ahead-of-phase ported functionality; did not modify `shared/evidence/PORT_RECONCILED.md` or unrelated evidence.

## Checks and exact results

| Command | Result |
|---|---|
| `.venv/bin/pytest tests/test_models.py tests/test_cart.py tests/test_checkout.py` | exit 0; 23 passed |
| `.venv/bin/pytest` | exit 0; 425 passed |
| `.venv/bin/ruff format --check .` | exit 0; 97 files already formatted |
| `.venv/bin/ruff check .` | exit 0; all checks passed |
| `.venv/bin/mypy --strict app` | exit 0; no issues found in 25 source files |
| `git -C /opt/data/projects/event-coffee-bot-v2 rev-parse HEAD` | `b6159d2d9216d821c0cfd2c34ae5b469ca99607d` |
| `git -C /opt/data/projects/event-coffee-bot-v2 diff --quiet b6159d2d9216d821c0cfd2c34ae5b469ca99607d --` | exit 0; Telegram baseline clean |

## Blocker state

No recovery blockers remain. Full tests, focused tests, formatting, lint, and strict mypy all pass. Payment/deployment work may proceed to its separately authorized phase.

**INC1_RECOVERY_DONE**
