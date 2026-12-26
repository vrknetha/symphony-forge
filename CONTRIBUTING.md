# Contributing to SymphonyForge

Thanks for your interest in contributing to SymphonyForge. This guide covers local setup, fast test runs, repository conventions, and how pull requests from forks are reviewed and merged.

## Local setup

You need Python 3.11+, `git`, `uv` (<https://docs.astral.sh/uv/>), and optionally the GitHub CLI (`gh`).

```sh
git clone https://github.com/knacklabs/symphonyforge.git
cd symphonyforge
uv sync --frozen --python 3.11
uv run --frozen --python 3.11 forge --version
```

## Running tests quickly

The full suite contains thousands of subprocess-level integration tests and is designed to run in parallel across CI groups. **Do not run plain `uv run pytest` serially** — it takes hours.

Use these fast commands during development instead:

- **Single test file or test case (seconds):**
  ```sh
  uv run --frozen --python 3.11 pytest -q tests/test_worker_env_allowlist.py
  uv run --frozen --python 3.11 pytest -q tests/test_file_queue_order.py -k move
  ```
- **Only tests affected by your changes:**
  ```sh
  uv run --frozen --python 3.11 forge test --change
  ```
- **Repository architecture and rule ratchets (required on every PR):**
  ```sh
  uv run --frozen --python 3.11 pytest -q \
    tests/test_rules.py::test_4_one_test_per_rule \
    tests/test_rules.py::test_5_forge_stays_small
  ```
- **Parallel local run (when you want broad coverage):**
  ```sh
  uv run --frozen --python 3.11 pytest tests -q -n auto --timeout=150 --timeout-method=thread
  ```
- **Offline test tool cache:** See [Run the contributor tests offline](README.md#run-the-contributor-tests-offline).

Real Codex smoke tests require `FORGE_LIVE_CODEX=1` and are not run locally by default.

## Opening a pull request (including from a fork)

1. Fork the repository and create a topic branch off `main`.
2. Keep each pull request focused on one change so it is easy to review and revert.
3. Run the relevant targeted tests plus both checks in `tests/test_rules.py` above.
4. Open a pull request against `main` describing what changed, why, and which tests you ran.

### Note for external fork pull requests

Internal branches in this repository use Forge's own workflow (`forge fix start` / `forge close`), which records review metadata checked by `forge-pr-check`. **External contributors do not need to install or run Forge's internal workflow to open a PR:**

- Open a regular pull request from your fork with a clear description and passing local tests.
- A maintainer will review the change, approve GitHub Actions workflows to run CI, and either run the Forge review check or cherry-pick/wrap the branch so `forge-pr-check` and `tests` complete cleanly.

## Code and repository conventions

- **Architecture and layering:** Dependencies flow strictly `state -> git -> adapters -> workflows` with zero import cycles (verified by `scripts/check_forge_imports.py`). See [ARCHITECTURE.md](ARCHITECTURE.md).
- **Module size cap:** Keep Python modules under 1,200 lines (`test_5_forge_stays_small` enforces this).
- **One behavior test per rule:** Test CLI behavior, hooks, and refusal messages through real subprocesses where possible, avoiding test-only production seams (`test_4_one_test_per_rule` checks rule labels).
- **Ship reusable rules in templates:** Process or guide updates that apply to Forge users belong in `src/forge/templates/` (and synced via `forge sync`), not only in this repo's `AGENTS.md`.
- **Plain English:** Keep user-facing messages, refusal next steps, board labels, and PR summaries clear and free of unnecessary jargon or raw hashes.

## Security issues

Do not open public pull requests or issues for security vulnerabilities. Follow [SECURITY.md](SECURITY.md) to report them privately.
