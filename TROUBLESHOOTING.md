# Troubleshooting

This document covers common issues, error messages, their causes, and solutions when working with the `esrsdata` pipeline.

## Network & Fetching Errors

### `RuntimeError: giving up on <url> after X attempts`
**Cause**: The primary registry (`filings.xbrl.org`) is likely blocking your requests. They frequently block automated requests that do not provide contact information.
**Solution**: Set the `ESRSDATA_USER_AGENT` environment variable to identify yourself. This is an expectation of network etiquette.
```bash
export ESRSDATA_USER_AGENT="esrsdata/0.1 (you@example.org)"
```
You can also set this in `.env` (copy `.env.example`) if you are using a tool that loads it.
`.env` is for non-secret settings only - default URLs, retry/timeout tuning, a contact
address. Credentials never go in `.env`; on this machine they live in Windows Credential
Manager (`nqwrc/<NAME>`).

## Local Verification & Testing Errors

### `scripts/check.ps1` fails on the `manifest` step
**Cause**: This is the expected behavior on a fresh clone. The `manifest` check compares the `dist/` directory against `SHA256SUMS.txt`. The `dist/` directory contains build artifacts and is gitignored.
**Solution**: No action is required. This failure does not block local development.

### `uv run mypy` or `uv run pytest` prints `uv trampoline failed to canonicalize script path`
**Cause**: The `.exe` shims in `.venv\Scripts\` embed an absolute path to the interpreter that created them. Moving or renaming the project directory leaves every shim installed before the move pointing at a path that no longer exists. The venv still works - `.venv\Scripts\python.exe -m mypy` is unaffected, which is why `scripts/check.ps1` kept passing while the documented `uv run` commands did not run at all. This repository was renamed from `D:\work-esrsdata`, and the shims for `mypy` and `pytest` were still stale on 2026-09-09.
**Solution**: Reinstall the affected packages so their shims are rewritten:
```bash
uv sync --group dev --reinstall-package mypy --reinstall-package pytest
```
If more than a couple are stale, rebuild the environment: delete `.venv\` and run `uv sync --group dev`.

### `scripts/check.ps1` fails on `conversion_controls`
**Cause**: The `conversion_controls` step relies on Arelle to rerun extraction controls against the original XBRL files. Arelle is an optional, heavy dependency that is not installed by default.
**Solution**: If you need to run this specific check locally, install the optional `xbrl` extra:
```bash
uv sync --extra xbrl
```

## Runtime Behavior

### Application hangs after pressing Ctrl+C (KeyboardInterrupt)
**Cause**: When using `ThreadPoolExecutor` (or similar concurrency mechanisms) to process many documents, a generic user interrupt might not correctly shut down running threads if not explicitly caught.
**Solution**: Wait for the current running tasks to timeout, or forcefully terminate the process (`kill -9 <pid>`). If you are modifying code, ensure you wrap `ThreadPoolExecutor` blocks to explicitly catch `KeyboardInterrupt`, call `pool.shutdown(wait=False, cancel_futures=True)`, and re-raise the exception.
