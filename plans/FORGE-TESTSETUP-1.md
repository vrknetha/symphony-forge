# Run Forge tests faster and offline

2 parts · Risks: none · New moving parts: one test-tool setup command

## What changes for you

- Developers can run the full local test suite offline once their test tools are installed.
- Full test runs use less CPU while keeping the same coverage and process cleanup.

Design: none (this changes the test harness and adds no Forge screen or workflow).

## Why

The shared repo fixture copies an 8.35 MB Codex environment and two seed repositories per use, can download packages on a cache miss, and the test harness scans for leftover processes after every test.

## Done when

1. **Measure fixture usage, copy costs, and cleanup costs first. A static check found the repo fixture in 1,711 of 3,135 recorded cases through declared dependencies, so the 95% estimate still needs direct measurement.**
2. **The full local suite passes with networking disabled and an empty test cache. SDK setup runs only for tests that need it, and existing SDK coverage still passes.**
3. **Per-test process checks run only for cases that can leave background processes behind, and the final sweep still catches leftovers.**
4. **Compare full-suite CPU time before and after on the same machine and report the measured savings against the 50 to 70 CPU-minute target.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Before changing the harness, run the full test command from `forge.toml` with temporary instrumentation. Count executed cases and actual `repo` fixture users across the pytest workers, including indirect and dynamic fixture requests. Record call counts, bytes copied, and elapsed time separately for the Codex environment, the Claude environment, the working repo seed, and the bare remote seed. Also record the count and elapsed time of per-test scans and the controller's final sweep. Report the measured share beside the static 1,711 of 3,135 count and the 95% estimate. Capture the uninstrumented CPU baseline in item 4 before changing the harness. Keep raw measurements outside the checkout and summarize them with the run commands in the task's proof.
2. Keep `uv run --frozen --python 3.11 pytest tests -q -n auto -o faulthandler_timeout=120 --timeout=150 --timeout-method=thread` as the full test command from `forge.toml`. Document one setup step that uses the network to prepare the existing pinned tool inputs in a dedicated directory outside pytest's cache and scratch directories. Reuse the packages and locks the tests already use. Check Python builds and fresh-clone installs, the real Codex SDK and its dependencies, browser packages and binaries, and npm and pnpm installs used by the default suite. A test that installs into a fresh project must still exercise that install using the prepared packages.

   Remove the common repo fixture's eager SDK builds and copies. Enable the SDKs at the fixtures or launch helpers that need them, including indirect consumers such as `forge sync` and SDK probes, commands launched outside `Repo.forge`, and cases that explicitly request `sdk_data`. Ordinary repo cases must stay isolated without building or copying an SDK. Keep each mutable SDK home private to its test. Preserve real Codex Python SDK coverage through the existing stub app server, the Claude SDK test boundary, and intentional missing or damaged SDK cases. Keep the stub `uv` isolation and cache recovery checks. If setup moves earlier, exercise those checks at the boundary that now owns the behavior.

   Prove the documented setup works from a fresh checkout with a fresh tool directory. Then run the full command with external networking blocked for the entire process tree, including subprocesses, with loopback available for local servers. Verify both conditions with a failing external connection and a successful loopback request. Start with fresh pytest cache and temp directories and only the explicitly prepared tool inputs. Record the setup and run commands, outcome counts, and skip reasons. Match the ordinary online selection, with no new skips or deselections. Use fixture counts to show ordinary repo cases avoid SDK setup and run the existing real SDK, sync, browser, and packaging checks in the offline run.
3. Gate the existing teardown scan by whether a case or its fixtures can leave an owned process, using shared launch sites where possible. Include direct and indirect launches, detached children, and setup or teardown failures. Keep scanning paths whose process behavior is unknown. The controller still sweeps all worker scratch directories, including cases that skipped the per-test scan and workers that crashed. Preserve the grace period, termination, test-name reporting, and Windows process-identity checks. Use the existing nested pytest tests to prove that running and stopped leaks fail the case and that a crashed worker's leak fails the run. Extend the boundary proof to show a non-spawning case avoids the per-test scan and a leak that bypasses it is still reported and stopped by the final sweep. Record post-change scan counts during a full run.
4. Run the uninstrumented baseline and final full suite on the same machine, with the same Python and tool versions, worker count, suite selection, and comparable cache conditions. Record the baseline revision and rerun it on the final measurement machine if the tasks use different machines. Run both without concurrent test jobs. Measure total user plus system CPU across pytest, its workers, and their child processes. Report both CPU-minute totals, the difference and percentage, and how the saving compares with the 50 to 70 CPU-minute target. Record wall time and outcome counts separately. Repeat item 2's cold-cache offline check after the cleanup change and keep that result independent of the CPU comparison. If the saving misses the target, report the measured result.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| OFFLINE | Run the full suite offline | Measure the current harness, prepare pinned test tools, and set up SDKs only for cases that need them. | 1, 2 | `README.md`, `scripts/prepare_test_tools.py`, `tests/conftest.py`, `tests/test_*.py` | `tests/test_fix_clone_gets_test_tools.py::test_1_plain_sync_installs_test_tools_and_uv_run_runs_tests`, `tests/test_sdk_fixture_ignores_stub_uv.py::test_2_sdk_data_builds_with_real_uv_when_another_test_puts_a_stub_on_path`, `tests/test_sdk_cache_recovery.py::test_1_cached_sdk_recovers_without_manual_cleanup`, `tests/test_codex_worker.py::test_1_codex_builds_on_a_named_conversation`, `tests/test_setup.py::test_28_sync`, `tests/test_render_check.py::test_1_a_closing_ui_change_lists_rendered_problems_or_says_none`, `tests/test_fix_app_baseline.py::test_1_installed_sync_ships_app_baseline_to_both_agents` | | No | |
| CLEANUP | Check cases that can leave processes | Reduce per-test scans, keep the full final sweep, and report the CPU saving for the complete change. | 3, 4 | `tests/conftest.py`, `tests/test_fix_tests_leave_no_process_behind.py` | `tests/test_fix_tests_leave_no_process_behind.py::test_1_a_test_that_leaves_a_process_fails_the_run_by_name`, `tests/test_fix_tests_leave_no_process_behind.py::test_2_a_crashed_worker_s_process_fails_the_run_by_name`, `tests/test_fix_windows_process_identity.py::test_1_windows_process_identity_is_live_gone_and_not_reused` | OFFLINE | No | |

New moving parts: one repo-only command to prepare pinned test tools before going offline (item 2).

## Notes

- This story changes Forge's contributor test harness. New client repos keep their current setup on init or adoption. Existing client repos keep their current setup on upgrade.
- `OFFLINE` may change test cases only where they request an SDK or acquire test tools. Keep assertions and real tool coverage. The Git seed copies are part of the baseline measurement.
- The ordinary local suite uses the current default gates. Hosted CI and the opt-in live model, live starter, and container runs retain their existing commands and coverage. Run the existing Windows process-identity check on Windows and report platform results separately.
