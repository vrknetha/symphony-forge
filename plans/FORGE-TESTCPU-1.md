# Run Forge’s full test suite with less CPU time

2 parts · Risks: none · New moving parts: none

## What changes for you

- Forge contributors get faster feedback when tests for pure scoring, parsing and selection run directly in Python (from the owner’s December 7 request).
- Related one-test files are grouped by area (from the owner’s December 7 request). This pilot measures the effect with CI’s current six groups.

Design: none (this changes Forge’s internal tests and CI setup).

## Why

Forge’s test guard bans direct imports, so tests of pure logic pay for command startup and can also pay for test repository setup.

## Done when

1. **Check Neon’s claim about subprocess use and the draft’s count of 581 one-test modules before the pilot changes the suite. Add CPU reporting for Forge’s own full CI runs and record a six-group baseline on the default branch after the reporting merges.**
2. **Update Forge’s written rule and automated guard to allow direct imports for pure logic while keeping at least one subprocess test for every CLI command, hook and refusal message.**
3. **Group related one-test files while preserving rule coverage and CI’s ability to select tests for changed code.**
4. **The retained subprocess tests pass with the same Forge behavior. After the pilot merges, record what comparable full CI runs show about total CPU time and the slowest group, or record why a comparison is inconclusive.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Add CPU reporting to the existing Ubuntu `full-suite` job in the workflow renderer and regenerate the checked-in workflow. Use the renderer’s `source` check (`repo = "forge-source"`) to keep the reporting out of client workflows. Sample the runner’s active CPU ticks from `/proc/stat` before setup and just after `forge test --full`, including user, nice, system, IRQ and soft IRQ time. Convert the tick difference to CPU seconds with `getconf CLK_TCK` and write it to each group’s Actions job summary. This includes test workers, containers and runner overhead during the sampled interval. Report after a failed test as well as after a pass, preserving the test step’s exit status and the existing scheduled timing upload.

   Before pilot edits, use pytest collection to count cases and modules. Record modules with one test function separately from modules with one collected case. Check the claimed subprocess use against the test bodies and fixtures. Put the counts and findings in the BASELINE commit’s `Proof list:` so the pull request carries the inventory. Add a regression that generates the workflow via `forge sync` for Forge’s source repo and a new client. Exercise the generated reporting with fixed CPU snapshots and clock rate, verify the reported seconds and that a failing `forge test --full` still fails the job, and verify that the client’s full-suite job stays free of CPU reporting.

   The Forge coordinator uses the existing `workflow_dispatch` on the default branch after BASELINE merges. Verify that the tested commit includes the CPU reporting and precedes the pilot. Capture two green, complete attempts at the same revision. A full workflow rerun keeps the original ref and commit if the branch has advanced. Record the results of the post-merge check in a comment on the BASELINE pull request. Link each attempt and record the commit, runner image and CPU count, cache state, Python and worker settings, each group’s CPU seconds and elapsed job time, the sum of CPU seconds, the slowest group time and the group count. The hosted checks are due after merge. [GitHub’s workflow rerun documentation](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs)
2. Update the written rules in `AGENTS.md` and the lean Forge spec, and align the test harness description. Keep the one-test-per-rule checks. Give the import guard an explicit exception for `from forge.score import …`. Check allowed and refused forms through the guard, including a bare package import and an import of the CLI through an alias. Direct tests exercise deterministic inputs and return values.

   Move repeated pure parsing and hold-or-follow-up score cases from `tests/test_score_bar.py` into `tests/test_score_logic.py` while keeping checks of command output, exit codes, persisted behavior and older score records in their subprocess tests. For the cases being moved, identify the retained subprocess test for each command, hook or refusal they exercise. Keep one test function per rule and parameterize additional inputs. A coverage gap must be resolved before claiming this item.
3. Move the ranking table test from `tests/test_score_table.py` into `tests/test_score_bar.py` and the finding scores test from `tests/test_review_finding_scores.py` into `tests/test_review_bar.py`. Each pair shares a story and has distinct rule numbers. Preserve rule labels, parameter IDs, fixtures, marks and assertions in the moved tests. Before removing either file, check imports and live selectors, including workflow paths, the always-run list and any active task proof. Record the old-to-new pytest node IDs and update affected keys in `.test_durations`. Keep historical plans as evidence.

   Use collection and the rule and timing inventory checks to verify the moves. Exercise `forge test --change` with this repo’s small selection setting for a changed test file and for a source-only change whose commit names the new selector in its proof list. Also exercise `forge test --pytest` without the small selection setting for a source change named by a test import. In each case confirm the expected test runs and an unrelated control stays unselected.
4. Keep six groups and the current required pull-request check. Before merge, use collection with the same six-group settings to show that every case is assigned once, with case changes accounted for by items 2 and 3. Run the retained subprocess tests under the same assertions.

   After SUITE merges, the Forge coordinator records two green, complete six-group attempts on a default-branch commit that includes the pilot, using the same method as BASELINE. Record the same figures in a comment on the SUITE pull request and link the baseline comment. Compare the individual totals, the median total and the slowest group times using the same trigger, runner class, setup, cache conditions, worker settings and measurement interval. Check the tested revisions for unrelated suite or CI changes. If the runs are missing or not comparable, record what prevented the comparison and leave the savings unverified. Report the pilot’s measured result, even if it shows no savings, and leave Neon’s wider savings estimate for later work.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| BASELINE | Measure the six-group suite | Source-only CPU reporting, a pre-pilot test inventory, and a baseline due after merge | 1 | `src/forge/prcheck.py`, `.github/workflows/forge.yml`, `tests/test_full_suite_cpu_reporting.py` | `tests/test_full_suite_cpu_reporting.py::test_1_reports_cpu_for_the_forge_source_full_suite`, `tests/test_nightly_group_results.py::test_1_nightly_groups_record_one_result`, and `pytest --collect-only` | | no | |
| SUITE | Simplify tests and measure the pilot | A narrow import rule, retained subprocess coverage, two file moves, and a six-group comparison due after merge | 2, 3, 4 | `AGENTS.md`, `docs/specs/lean-forge-v1.md`, `tests/conftest.py`, `tests/test_rules.py`, `tests/test_score_logic.py`, `tests/test_score_bar.py`, `tests/test_score_table.py`, `tests/test_review_bar.py`, `tests/test_review_finding_scores.py`, `.test_durations` | `tests/test_rules.py::test_4_one_test_per_rule`, `tests/test_rules.py::test_5_forge_stays_small`, `tests/test_score_logic.py`, `tests/test_score_bar.py`, `tests/test_review_bar.py`, `tests/test_ci_timing_inventory.py::test_1_recorded_timings_name_existing_tests`, `tests/test_selected_tests_choose_groups.py::test_1_selected_test_share_chooses_groups`, and the picker and collection checks in items 3 and 4 | BASELINE | no | |

New moving parts: none

## Notes

- ◪ Neon’s December 2 estimate was 50–70% less CPU time. Neon also reported that all 4,677 tests started Forge as a subprocess. The estimate still needs comparable CI measurements. The rule guard in `tests/test_rules.py` already supplies a counterexample to the all-tests claim.
- The draft counted 581 one-test modules. This checkout has six full-suite groups, and a source scan finds 537 test files with exactly one top-level test function declaration. Collection will establish the comparable count and account for parameterized cases.
- The new rules and CPU reporting apply to Forge’s own repository. New client repos created by initialization or adoption keep their existing defaults. Existing client repos keep their settings and workflow behavior when they upgrade.

### Choices made while answering notes

- Use the existing default-branch workflow after each merge, with the Forge coordinator recording the results on that part’s pull request. The full run refuses task-branch dispatches, and the pull requests already carry post-merge checks and their results. Keep the collection and subprocess inventory with the baseline commit before the pilot edits.
- Compare two complete attempts at each revision with six groups. A small scoring pilot can show what its own changes save. Defer the five-group trial and its 10% target until there is evidence to justify changing both the full-suite matrix and the pull-request group limit. This takes the settings edit and its split-check test repair out of scope.
- Record an inconclusive comparison when runs or comparable conditions are missing. Unrelated changes between the measured revisions can obscure the pilot’s effect.
- Emit CPU reporting only in Forge’s own Ubuntu full-suite job and cover the generated workflow, reported seconds and failed-test outcome with a regression. `/proc/stat` is Linux-specific, and reporting must preserve the existing test result and client workflows.
- Limit the subprocess coverage audit to the moved cases. The retained boundary tests protect those paths without a repo-wide inventory of untouched tests.
