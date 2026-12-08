# Run Forge tests faster and offline

3 parts · Risks: none · New moving parts: one test-tool setup command

## What changes for you

- Developers can run the full local test suite offline once their test tools are installed.
- Full test runs use less CPU while keeping the same coverage and process cleanup.

Design: none (this changes the test harness and adds no Forge screen or workflow).

## Why

The shared repo fixture copies an 8.35 MB Codex environment and two seed repositories per use, can download packages on a cache miss, and the test harness scans for leftover processes after every test.

## Done when

1. **Measure fixture usage, copy costs, and cleanup costs first. A static check found the repo fixture in 1,711 of 3,135 recorded cases through declared dependencies, so the 95% estimate still needs direct measurement.**
2. **The full local suite passes with networking disabled and an empty test cache. SDK setup runs only for tests that need it, and existing SDK coverage still passes.**
3. **On POSIX, tests skip the per-test process check when they launch nothing or use only known foreground calls. The final sweep still catches leftovers.**
4. **Compare full-suite CPU time before and after on the same machine and report the measured savings against the 50 to 70 CPU-minute target.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Before changing the harness, run the full test command from `forge.toml` with temporary instrumentation. Count executed cases and actual `repo` fixture users across the pytest workers, including indirect and dynamic fixture requests. Record call counts, bytes copied, and elapsed time separately for the Codex environment, the Claude environment, the working repo seed, and the bare remote seed. Also record the count and elapsed time of per-test scans and the controller's final sweep. Report the measured share beside the static 1,711 of 3,135 count and the 95% estimate. Capture the uninstrumented CPU baseline in item 4 before changing the harness. Keep raw measurements outside the checkout and summarize them with the run commands in the task's proof.
2. **TOOLS.** Keep `uv run --frozen --python 3.11 pytest tests -q -n auto -o faulthandler_timeout=120 --timeout=150 --timeout-method=thread` as the full test command from `forge.toml`. Document one setup command, `python3 scripts/prepare_test_tools.py <directory>`, that uses the network to prepare the current pinned inputs outside the checkout, pytest cache and scratch directories. Select prepared mode with `FORGE_TEST_TOOLS_DIR` pointing to that directory. When it is unset, online runs and hosted CI use their current installs and commands. In prepared mode, pass the prepared cache paths and offline options to the outer `uv` command and to package installers inside the tests. Read the directory before fixture environment cleanup so tests with private homes can pass the prepared paths explicitly. Keep mutable installs in their existing private directories. A fresh-project install test still performs the install.

   Prepare the Python and build inputs, the real Codex SDK and its dependencies, browser packages and binaries, and the npm and pnpm inputs used by the default suite. Include pins set in code, such as the Codex SDK and the native Claude plugin test's npm package, as well as project locks and package manifests. Setup checks the required host tools and names any missing prerequisite. It records completion for the current inputs only after preparation succeeds, reuses a complete current directory on rerun, and fills an incomplete or stale one on the next setup run. Prepared-mode tests refuse missing, incomplete or stale inputs and name the setup command. Document how to recognize and recover from an outer `uv` cache miss before pytest starts. Test these states at the setup command and pytest boundaries, including the online path with no prepared directory. From a fresh checkout and an empty tool directory, run setup and prove the focused install and browser cases offline, including the native Claude package and the pane install with its private home when the existing Claude prerequisite is available.

   **LAZY-SDK.** Remove the common repo fixture's eager SDK builds and copies. Enable the SDKs at the fixtures or launch helpers that need them, including `forge sync`, SDK probes, commands launched outside `Repo.forge`, and cases that explicitly request `sdk_data`. Keep ordinary repo cases isolated and each mutable SDK home private. Preserve the real Codex Python SDK with the stub app server, the Claude SDK boundary, and the missing or damaged SDK cases. Keep the stub `uv` isolation and cache recovery checks at the boundary that owns the behavior.

   Check both opt-in smoke callers explicitly. Let `test_3_claude_worker_turn_uses_the_pinned_sdk` seed its private home from the workflow's real SDK even when the target directory does not exist. Give `test_1_forge_command_leaves_real_codex_threads_unchanged` the SDK it needs for `forge read` and keep its isolated Codex home and thread assertions. Use the existing hosted `codex-smoke` workflow for both and report the result of each, including any skip under the existing key gate. The local offline proof uses the default gates.

   Run the full command with external networking blocked for the whole process tree and loopback available. Verify both with a failing external connection and a successful loopback request. Start with fresh pytest cache and temp directories and only the prepared tool inputs. Record setup and run commands, counts, and skip reasons. Match the ordinary online selection with the same host prerequisites and no new skips or deselections. Use fixture counts to show ordinary repo cases avoid SDK setup and show that the existing real SDK, sync, browser, and packaging checks ran offline.
3. On POSIX, skip a per-test scan only when the case and its fixtures made no launches or used only known foreground calls. Track launches from fixture setup through teardown. A direct `subprocess.Popen` always requires a scan, as do shell or other launches whose children are unknown. Exempt the test fixture's foreground `Repo.git("remote", "set-url", ...)` call under its isolated Git config and the normal `Repo.forge("--version")` call in that repo. Keep scanning other Git and Forge calls whose descendants can outlive the command or whose behavior is unknown. A `subprocess.run` wrapper alone does not qualify for an exemption. Keep the existing Windows per-test checks and keep the final sweep over all worker scratch directories on every platform.

   Extend the existing nested pytest proof. Show that a repo case using only the exempt calls skips its per-test scan. Keep the direct `Popen` checks for running and stopped leaks, and show that a foreground command that exits after detaching a child still fails at teardown. Verify that the final sweep names and stops leaks from a case that bypasses its scan and from a crashed worker. Preserve checks on failed cases, the grace period, termination, and test-name reporting. Record post-change scan counts during the full run.
4. Run the uninstrumented baseline and final full suite on the same machine, with the same Python and tool versions, worker count, suite selection, and comparable cache conditions. Record the baseline revision and rerun it on the final measurement machine if the tasks use different machines. Run both without concurrent test jobs. Measure total user plus system CPU across pytest, its workers, and their child processes. Report both CPU-minute totals, the difference and percentage, and how the saving compares with the 50 to 70 CPU-minute target. Record wall time and outcome counts separately. Repeat item 2's cold-cache offline check after the cleanup change and keep that result independent of the CPU comparison. If the saving misses the target, report the measured result.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| TOOLS | Prepare tools for offline tests | Measure the current harness and prove that the existing installs work from prepared inputs. | 1, 2 | `README.md`, `scripts/prepare_test_tools.py`, `tests/conftest.py`, `tests/test_*.py` | `tests/test_prepare_test_tools.py`, `tests/test_fix_clone_gets_test_tools.py::test_1_plain_sync_installs_test_tools_and_uv_run_runs_tests`, `tests/test_render_check.py::test_1_a_closing_ui_change_lists_rendered_problems_or_says_none`, `tests/test_mod_sync.py::test_5_sync_turns_on_the_mod[native-plugin-checks]`, `tests/test_rules.py::test_10_version_pin`, `tests/test_desktop_pane_finds_installed_forge.py::test_1_first_forge_command_shows_a_live_row_with_only_system_paths` | | No | |
| LAZY-SDK | Set up SDKs where needed | Prepare SDK homes only for consumers and prove the full cold-cache offline run. | 2 | `tests/conftest.py`, `tests/test_*.py` | `tests/test_sdk_fixture_ignores_stub_uv.py::test_2_sdk_data_builds_with_real_uv_when_another_test_puts_a_stub_on_path`, `tests/test_sdk_cache_recovery.py::test_1_cached_sdk_recovers_without_manual_cleanup`, `tests/test_codex_worker.py::test_1_codex_builds_on_a_named_conversation`, `tests/test_setup.py::test_28_sync`, `tests/test_fix_app_baseline.py::test_1_installed_sync_ships_app_baseline_to_both_agents` | TOOLS | No | |
| CLEANUP | Check cases that can leave processes | Reduce POSIX per-test scans, keep the full final sweep, and report the CPU saving for the complete change. | 3, 4 | `tests/conftest.py`, `tests/test_fix_tests_leave_no_process_behind.py` | `tests/test_fix_tests_leave_no_process_behind.py::test_1_a_test_that_leaves_a_process_fails_the_run_by_name`, `tests/test_fix_tests_leave_no_process_behind.py::test_2_a_crashed_worker_s_process_fails_the_run_by_name`, `tests/test_fix_windows_process_identity.py::test_1_windows_process_identity_is_live_gone_and_not_reused` | LAZY-SDK | No | |

New moving parts: one repo-only command to prepare pinned test tools before going offline (item 2).

## Notes

- This story changes Forge's contributor test harness. New client repos keep their current setup on init or adoption. Existing client repos keep their current setup on upgrade.
- `TOOLS` may change test cases only for setup checks and package or browser acquisition. `LAZY-SDK` may change them only for SDK consumers and SDK boundary checks. Keep existing assertions and real tool coverage. The Git seed copies are part of the baseline measurement.
- The ordinary local suite uses the current default gates. Hosted CI and the opt-in live model, live starter, and container runs retain their existing commands and coverage. Run the existing Windows process-identity check on Windows and report platform results separately.

### Choices made while answering notes

- Limit scan exemptions to POSIX cases with no launches or with known foreground calls. The routine fixture Git call and isolated Forge version check can skip the scan. Direct `Popen`, unknown launches, and detached Forge children still need the existing protection, and the final sweep covers every worker.
- Use `FORGE_TEST_TOOLS_DIR` to select prepared mode so the same full test command works with today's online and hosted CI installs when the variable is unset. A selected directory must be complete and match the current pins so offline failures name one recovery step. Reuse a current directory on rerun and repair an incomplete or stale one with the same setup command.
- Give tool preparation and per-test SDK setup separate parts in the existing task table. Measure before either change, prove the prepared installs first, then prove the full offline suite after the SDK change and again after cleanup.
- Make the two hosted smoke tests explicit SDK consumers. The Claude test needs to place the workflow's real SDK in a fresh private home, and the Codex test needs an SDK for `forge read`. Keep their current gates because a default offline run skips them.
