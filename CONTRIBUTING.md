# Contributing to esrsdata

Welcome to the `esrsdata` project! We appreciate your interest in contributing to the ESRS sustainability data processing pipeline. This guide covers project-specific conventions; setup and the verification gate are owned by [AGENTS.md](AGENTS.md) - see it first.

## Prerequisites

Before you begin, ensure you have the following installed:

- **Python**: Version 3.11 or higher (`>=3.11`).
- **uv**: We use `uv` for dependency management and fast environment setup. Follow the instructions on the [uv documentation](https://github.com/astral-sh/uv) to install it.

## Environment Setup and Verification

See [AGENTS.md](AGENTS.md) for `uv sync`, the optional `xbrl` extra, and the four verify
commands / `scripts/check.ps1` gate to run before opening a PR.

## How to Build

The project uses `hatch` as its build backend and is structured with a `src/` layout (`src/esrsdata`).

To build the project's wheel or sdist, you can use standard build tools (like `build`), or simply rely on `uv` to handle dependencies and execution. The primary focus during development is usually running the code directly from the `src/` directory.

For test taxonomy and how to write new tests, see [docs/testing-strategy.md](docs/testing-strategy.md).
For common failure modes (network blocks, stale `uv` shims, the expected `manifest` FAIL), see [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## How to Submit Changes

When you are ready to submit your changes, follow these guidelines:

1. **Verify Your Work**: Run the gate in [AGENTS.md](AGENTS.md) before opening a PR.
2. **Follow Conventions**:
   - Check the `AGENTS.md` file in the root directory for any additional instructions or constraints, including which directories and files not to touch.
   - Use **Conventional Commits** for your commit messages.
   - Keep your Pull Requests (PRs) small and focused on a specific issue or feature.
3. **Open a Pull Request**: Push your branch and open a PR. If a specific verification command cannot be run in your environment, state this explicitly in your PR description.

Thank you for contributing!
