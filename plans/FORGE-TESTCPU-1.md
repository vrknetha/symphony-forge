# Run Forge’s full test suite with less CPU time

2 parts · Risks: none · New moving parts: none

## What changes for you

- Forge contributors get faster feedback when tests for pure scoring, parsing and selection run directly in Python (from the owner’s December 7 request).
- Related one-test files are grouped by area, and CI uses fewer groups once full-suite measurements support the reduction (from the owner’s December 7 request).

Design: none (this changes Forge’s internal tests and CI setup).

## Why

Forge’s test guard bans direct imports, so tests of pure logic pay for command startup and can also pay for test repository setup.

## Done when

1. **Before changing tests, check Neon’s figures and the draft’s count of 581 one-test modules, then record total CPU time, the slowest group time and the group count from comparable full CI runs with the current six groups.**
2. **Update Forge’s written rule and automated guard to allow direct imports for pure logic while keeping at least one subprocess test for every CLI command, hook and refusal message.**
3. **Group related one-test files while preserving rule coverage and CI’s ability to select tests for changed code.**
4. **Comparable full CI runs show materially lower total CPU time with fewer than six groups, and the retained subprocess tests pass with the same Forge behavior.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Add CPU reporting to Forge’s existing Linux full-suite job in the workflow renderer and regenerate the checked-in workflow. Sample the runner’s active CPU ticks from `/proc/stat` before setup and after `forge test --full`, including user, nice, system, IRQ and soft IRQ time. Convert the tick difference to CPU seconds with `getconf CLK_TCK`. This measures work across test workers and containers, including runner overhead during the sampled interval. Keep the existing test step, exit handling and scheduled timing upload.

   Before editing any tests, dispatch two green six-group runs with this reporting. Save the commit and run links, runner image and CPU count, cache state, Python and worker settings, each group’s CPU seconds and elapsed job time, the sum of CPU seconds, the slowest group time and the group count. Use pytest collection to count test cases and modules, and record separately the number of modules with one test function and the number with one collected case. Check the claimed subprocess use against the test bodies and fixtures. Use these runs as the baseline for evaluating Neon’s savings estimate.
2. Update the written rules in `AGENTS.md` and the lean Forge spec, and align the test harness description. Keep the one-test-per-rule checks. Give the import guard an explicit exception for `from forge.score import …`. Check allowed and refused forms through the guard, including a bare package import and an import of the CLI through an alias. Direct tests exercise deterministic inputs and return values.

   Move repeated pure parsing and hold-or-follow-up score cases from `tests/test_score_bar.py` into `tests/test_score_logic.py` while keeping checks of command output, exit codes, persisted behavior and older score records in their subprocess tests. Before moving cases, map every command, hook and refusal message to a retained subprocess test that exercises it, then use the map to check the candidate. Keep one test function per rule and parameterize additional inputs. A coverage gap must be resolved before claiming this item.
3. Move the ranking table test from `tests/test_score_table.py` into `tests/test_score_bar.py` and the finding scores test from `tests/test_review_finding_scores.py` into `tests/test_review_bar.py`. Each pair shares a story and has distinct rule numbers. Preserve rule labels, parameter IDs, fixtures, marks and assertions in the moved tests. Before removing either file, check imports and live selectors, including workflow paths, the always-run list and any active task proof. Record the old-to-new pytest node IDs and update affected keys in `.test_durations`. Keep historical plans as evidence.

   Use collection and the rule and timing inventory checks to verify the moves. Exercise `forge test --change` with this repo’s small selection setting for a changed test file and for a source-only change whose commit names the new selector in its proof list. Also exercise `forge test --pytest` without the small selection setting for a source change named by a test import. In each case confirm the expected test runs and an unrelated control stays unselected.
4. Trial five groups with the existing `groups` setting and regenerate the workflow. This setting also sets the maximum number of groups for pull-request checks. Verify both the one-group path for small changes and the wider pull-request path, including its required result.

   Compare two green hosted runs with the baseline using the same workflow trigger, runner class, setup, cache conditions, worker settings and measurement interval. If unrelated suite changes reach the candidate’s base, repeat the baseline on that base with only CPU reporting added. Use collection with the same group settings to show that every case is assigned once, with case changes accounted for by items 2 and 3. Record the same per-group and aggregate figures and confirm that all retained subprocess tests pass under the same assertions. Accept a reduction when median total CPU seconds fall by at least 10%, both candidate runs use less CPU than either baseline run, and the slowest candidate group takes no longer than the slowest baseline group. If measurements fail that check, keep six groups and record which condition remains open.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| BASELINE | Measure the six-group suite | CPU reporting in the existing workflow and a recorded baseline before any test changes | 1 | `src/forge/prcheck.py`, `.github/workflows/forge.yml` | `tests/test_nightly_group_results.py::test_1_nightly_groups_record_one_result`, two hosted full-suite runs and `pytest --collect-only` | | no | |
| SUITE | Simplify tests and verify fewer groups | A narrow import rule, retained subprocess coverage, two file moves, and five groups if the comparison passes | 2, 3, 4 | `AGENTS.md`, `docs/specs/lean-forge-v1.md`, `tests/conftest.py`, `tests/test_rules.py`, `tests/test_score_logic.py`, `tests/test_score_bar.py`, `tests/test_score_table.py`, `tests/test_review_bar.py`, `tests/test_review_finding_scores.py`, `.test_durations`, `forge.toml`, `.github/workflows/forge.yml` | `tests/test_rules.py::test_4_one_test_per_rule`, `tests/test_rules.py::test_5_forge_stays_small`, `tests/test_score_logic.py`, `tests/test_score_bar.py`, `tests/test_review_bar.py`, `tests/test_ci_timing_inventory.py::test_1_recorded_timings_name_existing_tests`, `tests/test_selected_tests_choose_groups.py::test_1_selected_test_share_chooses_groups`, `tests/test_nightly_group_results.py::test_1_nightly_groups_record_one_result`, and the picker and hosted runs in items 3 and 4 | BASELINE | no | |

New moving parts: none

## Notes

- ◪ Neon’s December 2 estimate was 50–70% less CPU time. Neon also reported that all 4,677 tests started Forge as a subprocess. The estimate still needs comparable CI measurements. The rule guard in `tests/test_rules.py` already supplies a counterexample to the all-tests claim.
- The draft counted 581 one-test modules. This checkout has six full-suite groups, and a source scan finds 537 test files with exactly one top-level test function declaration. Collection will establish the comparable count and account for parameterized cases.
- The new rules and the group count apply to Forge’s own repository. New client repos created by initialization or adoption keep their existing defaults. Existing client repos keep their settings and workflow behavior when they upgrade.
