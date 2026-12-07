# AGENTS.md

ESRS sustainability data pipeline. Python >= 3.11, `uv`, hatch build, src layout (`src/esrsdata`).

## Setup
- `uv sync --group dev`
- Optional XBRL extra (Arelle) is heavy: `uv sync --extra xbrl`. Not needed for tests.

## Verify before opening a PR
- `uv run ruff check .`
- `uv run ruff format --check .` (formatting is enforced; `uv run ruff format .` clears it)
- `uv run mypy` (bare: it reads src, tests and scripts from pyproject)
- `uv run pytest -q`
- `scripts/check.ps1` is the full local gate (Windows) and runs all four plus the census verifier. Its verifier needs artifacts a clone lacks; the `manifest` FAIL is expected.
- `.github/workflows/ci.yml` runs on GitHub-hosted `ubuntu-latest` (push to `main`, every PR) and checks `ruff check .`, `ruff format --check .`, `mypy`, and offline `pytest -m "not network"`. The local gate also runs the census verifier.

## Conventions
- Do not modify `data/`, `research/` or `private/` unless the task says so.
- Published figures in CENSUS.md are derived; do not hand-edit them.
- Conventional commits. Small, focused PRs.

## Never touch (auto-merge policy)
PRs are merged by a script. It merges only PRs with at most 15 files and 800 changed lines that do not touch: `.github/`, `pyproject.toml`, `uv.lock`, `requirements*.txt`, `.env*`, `Dockerfile`, `docker-compose*`, any `*.lock`. A PR that touches them is not reviewed and is closed after 72h. Do not edit them; if a task needs it, do the rest and say so in the PR description. Never rebase or force-push an existing branch.
