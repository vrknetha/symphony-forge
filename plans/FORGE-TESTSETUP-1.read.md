---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-07T01:53:34.976381+00:00
seconds: 58.589
read_hash: 0279afb9c3ee91cedf2ea7b65967612acb14fa7c
round: 2
passed: yes
doc_seen: 0279afb9c3ee91cedf2ea7b65967612acb14fa7c
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 495d4ccc3518151aae43408f8f8e5279897faaa1
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice:
loop_reason:
read_bar: narrow
---
# Cold read notes

Written by `forge read`. Under every blocking finding, write one disposition line, amend the
doc, then run `forge read <doc>` again until a round has no blocking notes. Notes marked
`Advisory:` are recorded without requiring a disposition or another round:

- `Disposition: cut` when the edit only removes or narrows plan text;
- `Disposition: defer` when the item moved to the spec's Out of scope;
- `Disposition: keep <one-line reason>` otherwise.

If a repair would add a table, column, flow, sign-in or question, defer it or ask the owner.

A finding inside What counts is cut or deferred. Keep one only when it falls outside that boundary
or is factually wrong or not worth the change, and give as the reason the Leave out line, the
missing Raise line, the cited fact that disproves it, why it is not worth the change, or the
human's `Decided:` line.

Only a genuine trade-off goes to the human, as a question with options.

## Round 1

1. Blocking: Unproven: item 3: Per-test process-check gating rule is underspecified and conflicts with the existing direct-Popen proof
   Raise: Plan gap
   Case: normal use - builder implements per-test process-scan gating in `CLEANUP` without an explicit classification of `subprocess.Popen`, `Repo.git`, and `Repo.forge`
   In `tests/test_fix_tests_leave_no_process_behind.py:22-41` and `:60-64`, `test_1_a_test_that_leaves_a_process_fails_the_run_by_name` uses no fixtures or shared launch helpers and spawns processes directly via `subprocess.Popen(..., start_new_session=True)`, yet asserts per-test teardown failures (`ERROR at teardown of ...`). Meanwhile, every `repo` test runs `made.git(...)` in fixture setup (`tests/conftest.py:680`) and most invoke `Repo.forge` via `subprocess.run` (`tests/conftest.py:351`), which can itself spawn detached children (`src/forge/codex.py:56-57,609`; `src/forge/runner.py:148-157`). Pin the exact gating rule in item 3 (for example, tracking `subprocess.Popen` while exempting `Repo.git` and explicitly known non-spawning `Repo.forge` calls, or pinning which launch paths stay scanned) so `CLEANUP` neither scans every `repo` test nor breaks `test_1` or misses detached `forge` leaks.
   Gain 4, Work 1, Harm 3
   Disposition: cut Narrow scan exemptions to POSIX cases with no launches or known foreground calls. Keep direct Popen, unclassified Git and Forge launches, Windows checks, and the final sweep covered.

2. Blocking: Unproven: item 2: Missing, half-done, stale, and online/CI tool-directory states have no pinned behaviour or proof test
   Raise: Plan gap
   Case: normal use - hosted CI runs without the new setup script, or a contributor re-runs setup or runs offline after a pin changes
   Hosted CI in `.github/workflows/forge.yml:104-107` and `:253-254` runs `forge test --change` and `forge test --full` without running `scripts/prepare_test_tools.py`, and the story's `Notes` require hosted CI commands to stay unchanged. Item 2 does not pin what `tests/conftest.py` and package-installing tests do when the prepared tool directory is absent (online CI fallback vs offline failure naming the setup command), how `scripts/prepare_test_tools.py` handles already-done re-runs, interrupted/half-done directories (unlike `_cached_sdk`'s lock and `forge-sdk-ready` marker in `tests/conftest.py:138-170`), or missing prerequisites (`uv`, `npm`, browser), or how stale inputs are detected when `uv.lock`, `src/forge/templates/starter/package.json`, `src/forge/codex.py:34`, or `tests/test_mod_native.py:29` change. `OFFLINE`'s `Tests` cell also includes no test covering `scripts/prepare_test_tools.py` or missing/stale tool-directory states.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove TOOLS: Show that online runs still install without a prepared directory, prepared runs refuse missing, incomplete or stale inputs with the setup command, and setup diagnoses missing prerequisites, reuses complete inputs, and recovers interrupted preparation.

3. Blocking: Split: OFFLINE → TOOLS and LAZY-SDK
   Raise: Plan gap
   Case: normal use - `OFFLINE` combines baseline measurement, a new cross-tool preparation script, offline test wiring, and suite-wide lazy SDK refactoring in one task over 400 lines
   `OFFLINE`'s Scope (`README.md`, `scripts/prepare_test_tools.py`, `tests/conftest.py`, `tests/test_*.py`) mixes three separate jobs: item 1's instrumented measurement and CPU baseline, building `scripts/prepare_test_tools.py` plus offline package/browser wiring across `uv`/`npm`/`pnpm` tests, and removing eager SDK copies from `repo` (`tests/conftest.py:662-669`) while enabling lazy SDK setup across `forge sync` (`src/forge/sync.py:753-760`), `forge doctor` (`src/forge/doctor.py:634-670`), `tests/test_lanes_agents.py:67`, `tests/test_fix_app_baseline.py:45`, and other `tests/test_*.py` callers. Split into `TOOLS` (item 1 measurement, `scripts/prepare_test_tools.py`, `README.md`, and offline tool wiring in `tests/conftest.py` and the package/browser tests) and `LAZY-SDK` (`After: TOOLS`, removing eager SDK setup from `repo`, updating SDK consumers across `tests/test_*.py`, and proving the full cold-cache offline run).
   Gain 4, Work 1, Harm 2
   Disposition: keep Separate preparation and lazy SDK setup into TOOLS and LAZY-SDK in the existing task table. Each part has its own proof, and the full offline run follows both changes.

4. Blocking: Trap: opt-in smoke tests depend on `repo`'s eager SDK copies and skip during the default offline suite: item 2
   Raise: Plan gap
   Case: normal use - removing eager SDK copies from `repo` breaks `.github/workflows/codex-smoke.yml` while the default local suite stays green
   In `tests/test_claude_agent_sdk_smoke.py:63-86`, `test_3_claude_worker_turn_uses_the_pinned_sdk` is skipped unless `FORGE_LIVE_CODEX=1` (run by `.github/workflows/codex-smoke.yml:38`) and calls `patient(lambda: shutil.rmtree(sdk_env))` at line 85 without `ignore_errors=True` before invoking `repo.forge("work", ...)` at line 98. That line currently succeeds only because `repo` eagerly copies `empty_claude_sdk` into `XDG_DATA_HOME` (`tests/conftest.py:662`); once eager copies are removed, line 85 raises `FileNotFoundError` even if `Repo.forge` sets up SDKs lazily. Likewise, `tests/test_fix_codex_test_home.py:42-78` (also gated on `FORGE_LIVE_CODEX=1`) runs `repo.forge("read", "isolation")` at line 77 relying on `repo`'s Codex SDK setup without requesting `sdk_data`. Call out both opt-in smoke tests in item 2 so their coverage stays intact.
   Gain 4, Work 1, Harm 3
   Disposition: keep - must prove LAZY-SDK: Check the Claude smoke test's fresh SDK home and the Codex smoke test's explicit SDK setup for forge read. Report both results from the existing hosted smoke workflow under its current gates.

5. Advisory: Unproven: item 3: Windows process-cleanup path in `tests/conftest.py` is not proven by the cited Windows test
   Raise: Test
   In `CLEANUP`'s `Tests` cell, `tests/test_fix_windows_process_identity.py::test_1_windows_process_identity_is_live_gone_and_not_reused` only writes `.git/forge/threads/task/TEST/PROCESS.lock` and calls `repo.forge("doctor")` (`tests/test_fix_windows_process_identity.py:33-66`), exercising `src/forge/codex.py:857-908` (which this story does not change). It never creates an `*.owned-process.json` marker and never exercises `tests/conftest.py:404-421` (`_left`, `no_process_left`, or `pytest_sessionfinish`), while both tests in `tests/test_fix_tests_leave_no_process_behind.py:44,88` skip on Windows. Add a Windows-runnable `.owned-process.json` check to `tests/test_fix_tests_leave_no_process_behind.py` if item 3 promises proof of `conftest.py`'s Windows cleanup path.
   Gain 3, Work 2, Harm 2

6. Advisory: Trap: default-suite tests clear `HOME`/`XDG_*` and invoke hardcoded npm/uv installs outside lockfiles: item 2
   Raise: Plan gap
   Three default-suite paths need explicit handling by `scripts/prepare_test_tools.py` and the offline wiring: `tests/test_mod_native.py:13-31` (run via `tests/test_mod_sync.py:172,195`) replaces `HOME` with `tmp_path` and runs `npm exec --yes --package=@anthropic-ai/claude-code@2.1.322` (hardcoded in the test, not in any lockfile); `tests/test_desktop_pane_finds_installed_forge.py:36-55` (runs whenever `claude` is on `PATH`) strips `HOME`, `USERPROFILE`, `XDG_*`, and `UV_TOOL_*` before `uv tool install`, so a tool directory found only through `HOME`/`XDG_*` would pass on a machine without `claude` and fail offline on one with it; and `tests/test_rules.py:113-116` (`uv tool install -q git+...`) plus `tests/test_uistandards_canvas.py:20-30` (`_browser()`, used by `tests/test_render_check.py:103`, which checks only `CHROME_BIN` and system Chrome paths) are absent from `OFFLINE`'s `Tests` cell.
   Gain 3, Work 1, Harm 2

## Round 2

No findings.
