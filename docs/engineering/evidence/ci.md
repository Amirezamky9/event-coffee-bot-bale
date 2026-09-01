# INC-05 Implementation & Verification Evidence: GitHub Actions CI Pipeline

**Document ID:** `INC-05-EVIDENCE`
**Execution Timestamp:** 2026-08-30
**Target Environment:** Python 3.12.14 · GitHub Actions runner (`ubuntu-latest`) · uv · ruff · mypy · pytest
**Scope:** `.github/workflows/ci.yml`

---

## 1. Implementation Summary

To ensure automated verification of code quality, type soundness, and test suite passing across all commits and pull requests:
1. **Workflow Configuration (`.github/workflows/ci.yml`):**
   - **Triggers:** `push` on `main`, `master`, and `work/**`; `pull_request` on `main`, `master`.
   - **Runner:** `ubuntu-latest`.
   - **Action Pins:** `actions/checkout@v4`, `astral-sh/setup-uv@v5` with `enable-cache: true`, `actions/setup-python@v5` with Python `3.12`.
   - **Dependency Sync:** Uses `uv sync --frozen` for reproducible, deterministic installation from `uv.lock` without secrets.
   - **Automated Verification Pipeline:**
     1. `uv run ruff check app/ tests/` (linter & import sorting rules).
     2. `uv run mypy app/` (strict static typing).
     3. `uv run pytest` (full automated test suite).
2. **Scope Boundaries:**
   - No production secrets or live credentials required or referenced.
   - No deployment steps or external pushes.
   - Zero application code modifications required for compatibility.

---

## 2. Local Verification Commands & Real Execution Output

All commands executed in the local repository environment matching the exact CI pipeline definitions.

### Command 1: Linter Check (ruff)
- **Command:** `uv run ruff check app/ tests/`
- **Exit Code:** `0`
- **Output:**
```
All checks passed!
```

### Command 2: Static Type Check (mypy)
- **Command:** `uv run mypy app/`
- **Exit Code:** `0`
- **Output:**
```
Success: no issues found in 23 source files
```

### Command 3: Test Suite (pytest)
- **Command:** `uv run pytest`
- **Exit Code:** `0`
- **Output:**
```
============================= test session starts ==============================
platform linux -- Python 3.12.14, pytest-9.1.1, pluggy-1.6.0
rootdir: /opt/data/projects/event-coffee-bot-v2
configfile: pyproject.toml
testpaths: tests
plugins: asyncio-1.4.0
asyncio: mode=Mode.AUTO, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collected 140 items

tests/test_admin_products.py .............                               [  9%]
tests/test_cart.py .......                                               [ 14%]
tests/test_catalog.py .......                                            [ 19%]
tests/test_checkout.py ..........                                        [ 26%]
tests/test_checkout_edit_flow.py ......                                  [ 30%]
tests/test_fsm_cancel.py ......                                          [ 35%]
tests/test_keyboards.py ...........................                      [ 54%]
tests/test_order_tracking.py .......                                     [ 59%]
tests/test_purchase.py ...................                               [ 72%]
tests/test_rendering.py ....                                             [ 75%]
tests/test_validation.py ..................................              [100%]

============================= 140 passed in 6.62s ==============================
```

---

## 3. Remote CI Status & Verification Invariants

- **Remote CI Status:** `REMOTE_CI_PENDING` (No git push authorized in current session).
- **Workflow Path:** `.github/workflows/ci.yml`
- **Pipeline Invariants Verified:**
  - Strict Python 3.12 version pinning matching `pyproject.toml`.
  - Deterministic lockfile sync with `uv sync --frozen`.
  - Full test suite execution across all 11 test modules with 140 unit and integration tests passing.
