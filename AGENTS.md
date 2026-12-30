# Repository Guidelines

## Before Starting Work

Always check whether a bug or feature is already fixed or in progress before writing code or opening a pull request:

1. Sync with the latest `main` branch (`git fetch origin main`) and base your changes on `origin/main`.
2. Review recent commits on `main` (`git log origin/main --oneline -n 30`).
3. Check open and recently merged pull requests and issues (`gh pr list --state all`, `gh issue list --state all`).

If the work is already covered or partially addressed, build on the existing commits/PRs instead of duplicating effort or introducing conflicts.

## Project Layout

- `main/` — Application source code (GUI, CLI, sync engines, translations, and assets).
- `tests/` — Automated unit and GUI tests.
- Root scripts (`build.py`, `build.spec`, `linux_packaging.py`, `pyproject.toml`) — Packaging and release configuration.

## Guidelines

- **Cross-platform support:** Keep changes compatible with Windows, Linux, and macOS (both standalone builds and Python package installs).
- **Localization:** Add translations for all supported languages whenever adding or changing user-facing text.
- **Testing:** Run the test suite before submitting changes (use `QT_QPA_PLATFORM=offscreen` for headless GUI tests) and add tests for bug fixes or new features. Ensure tests do not modify real user configuration or data files.
- **Clean diffs:** Keep pull requests focused on a single concern and avoid unrelated formatting or line-ending changes.
