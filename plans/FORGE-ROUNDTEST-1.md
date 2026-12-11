# Catch related test failures before builders hand back work

3 parts · Risks: Some tests still wait for CI · New moving parts: two options on `forge test`

## What changes for you

- In repos where tests run in CI, builders run a time-limited check for files they changed in the current build or repair round. They fix failures they find and rerun the check before handing back the work. The regular checks cover tests that run out of time or cannot be safely selected for a local run. Builders in repos that test locally keep their existing check across the whole change. (Source: your request, 4 Dec 2026)

- Builders run Forge’s existing checks for proof list entries, applicable UI rules and configured fast lint before handing back a build or repair round.

Design: none (the checks run inside the existing builder round with no new screen or step for the owner)

## Why

On Forge’s merged pull requests from 25 Nov to 3 Dec, tests failed after the build in 68 of 209 story-part rounds and 55 of 234 fix rounds. Serious review findings also caught existing tests broken by removed names or arguments.

Forge can first report these mechanical failures after handback, costing another builder round. The December 6 audit found that 8 of 62 measured story parts merged in one round.

## Done when

1. **Before handback in CI-test repos, the builder runs only the tests selected by applying CI's rules to files changed in the current round.**
2. **An empty selection starts no test command, and a nonempty run stops at its time limit.**
3. **The builder fixes and reruns failures from the round check within the same round. Local-test repos keep their existing builder test run across the whole change.**
4. **The proof list, UI and fast lint checks report applicable failures before handback. The builder fixes them and reruns the failed checks in the same round.**
5. **The round uses Forge’s existing check rules. Close and CI keep their current coverage.**
6. **The worker brief and shared guide explain both steps. New and newly adopted client repos get them at setup, and existing repos get them on upgrade to the next release.**

## Risks

The round can find only what the repo’s CI selection rules include. Tests outside that selection still wait for the regular checks, as do tests whose command cannot be selected safely or whose run reaches the time limit. Close and CI still decide whether the full change passes.

## For the builders

### Done-when details

1. Add `forge test --round <base>` to the existing test command. Require a clean checkout and a base that is an ancestor of `HEAD`. Tell builders with uncommitted changes to commit and retry. Select from the committed changes since the round started. For pytest, reuse CI's file-based selection, including `test_select`, shared test inputs, configured basic tests and the `Proof list` tests named in this round's commits. Support the configured `forge test --pytest {base}` wrapper. For Vitest and Jest, use the runner's changed-file selection and list the matches before execution. Preserve the configured arguments, working directory and setup for selected tests. If selection or setup cannot be run safely on its own, report that the regular checks will cover it. Compare round and CI selection for the same changes and proof inputs. Show that related selection picks up a broken existing test, that small selection follows its existing rules, and that earlier work, incoming changes and unrelated tests stay out of the round selection.
2. With no round changes or no selected tests, return without starting setup or test execution. Runner discovery may list matches. After admission to the existing test lane, allow 120 seconds for discovery, setup and execution together. On expiry, stop the process and its children, release the slot and report that the regular checks still need to run. Preserve any failure already reported. Exercise a passing run, a genuine test failure, an empty selection and a timeout through `forge test --round`. Show that the empty selection never starts setup or test execution and that a later run can take the slot after a slow child stops.
3. In CI-test repos, include the base and command in full and continued briefs and the existing reminder to commit. Take a fresh base after Forge merges the default branch and before the builder edits, including when a repair continues an existing conversation. Carry the same base through the existing local and native round context and use the recorded source commit for a transported round. If Forge leaves a conflict for the builder, give the exact incoming commit to merge in the brief. Give the pre-merge and incoming commits in the brief and reminder so the builder can recover the resolution commit from Git. It is the first merge on the branch's first-parent history after the pre-merge commit with the given incoming commit as its other parent. Use that resolution commit as the base. The builder commits, runs the check in the foreground, fixes and commits any failures, and reruns against the same base. Local-test builders still run bare `forge test` against the whole change and close can reuse the passing result. Prove through `forge work` that a scripted repair with earlier work and an incoming change finds a real test failure and passes after fixing it in the same round. Cover both merge outcomes and the commit reminder. Observe the command and base through the existing native and transported paths.
4. Add `forge test --handback` for proof list entries, applicable UI rules and configured fast lint. Give builders the command in full and continued briefs and the commit reminder for both test locations. Run it against the committed change in the foreground. Report the failures from all applicable checks and return failure if any fail. The builder commits the repairs and reruns the command before handback. In a newly set-up client, show a scripted `forge work` round receiving failures from the real proof and UI checks and a failing standalone lint step, committing the fixes and passing the rerun. Exercise a repo with no standalone lint and verify the existing sample-data browser instructions still apply.
5. Reuse the committed proof list check that validates entries and test names before test results exist, with its existing exemptions. Use the same UI rule check, client applicability and changed-file baseline as close. For lint, run a standalone step from the repo's effective check command (`fast_test`, or `test` if unset) when Forge can identify it separately from tests. Also use the Forge starters' existing standalone `lint` script through their configured package manager. Keep the lint command's arguments and working directory. Leave lint on its existing path if the repo has no standalone lint step Forge can identify. Keep both new commands out of the reusable close and CI test records. Verify that `forge test --change` still sees the whole pull request and `forge test --full` still runs unrelated tests. Run the existing close, proof and test-place regressions.
6. Explain when to use both commands and what to do when a check fails, has nothing to run, or defers to CI. Update the worker brief, shared guide and shared test-audit guidance through their existing delivery paths. At init or adoption, clients get the proof, UI and lint step where each check applies. They also get the round test step if their tests run in CI. On upgrade and sync, existing clients get the same guidance with their current settings. Exercise the installed guidance and generated brief after setup and sync. Use the existing installed-release upgrade test for the upgrade path.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
| CHECK | Run a bounded round check | Ship and document `forge test --round <base>` using existing selectors and the test lane. About 400 changed lines. | 1, 2 | `src/forge/fasttest.py`, `src/forge/quicktest.py`, `src/forge/roundtest.py`, `src/forge/templates/skill.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/SKILL.md`, `docs/commands.md`, `tests/test_round_test_command.py` | `tests/test_round_test_command.py` for committed range, pytest and JS selector behavior, setup, empty selection, test failures and timeout cleanup. In the same fixture, verify that `--change` still sees earlier work and `--full` still runs unrelated tests. Run `tests/test_small_pull_request_tests.py`, `tests/test_testplace_selection.py`, `tests/test_custom_commands_choose_groups.py` and `tests/test_split_page.py::test_4_sync_keeps_the_command_page_current`. | | No |
| WORKER | Check and repair in one round | Give builders the round command and the same starting commit throughout a round. About 350 changed lines. | 3 | `src/forge/worker.py`, `src/forge/native.py`, `src/forge/box_rounds.py`, `src/forge/templates/brief.md`, `.codex/skills/test-audit/SKILL.md`, `.claude/skills/test-audit/SKILL.md`, `tests/test_round_test_handback.py`, `tests/test_workers_run_related_tests_once.py`, `tests/test_worker_nudge_names_related_tests.py`, `tests/test_work_rounds_merge_default.py`, `tests/test_tools_native_work.py`, `tests/test_ssh_round_recovery.py` | `tests/test_round_test_handback.py` for a failure, repair and passing rerun before handback. Run `tests/test_work_rounds_merge_default.py` for both merge outcomes, `tests/test_worker_nudge_names_related_tests.py` and `tests/test_workers_run_related_tests_once.py` for brief and reminder consistency, `tests/test_tools_native_work.py` for native dispatch, `tests/test_ssh_round_recovery.py` for the transported round and `tests/test_antigravity_build.py` for the existing host path. | CHECK | No |
| PRECHECK | Report proof, UI and lint failures before handback | Add `forge test --handback`, use it in the existing worker paths and ship both steps in the shared guidance. About 400 changed lines. | 4, 5, 6 | `src/forge/fasttest.py`, `src/forge/quicktest.py`, `src/forge/roundtest.py`, `src/forge/worker.py`, `src/forge/templates/brief.md`, `src/forge/templates/skill.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/test-audit/SKILL.md`, `.claude/skills/test-audit/SKILL.md`, `docs/commands.md`, `tests/test_handback_checks.py`, `tests/test_worker_nudge_names_related_tests.py`, `tests/test_workers_run_related_tests_once.py` | `tests/test_handback_checks.py` for a failed and repaired handback, applicability, setup and sync. Run `tests/test_round_test_command.py`, `tests/test_pr_check_explains_missing_proof.py`, `tests/test_handback_writes_proof_list.py`, `tests/test_uistandards_close.py`, `tests/test_workers_run_related_tests_once.py`, `tests/test_testplace_selection.py`, `tests/test_small_pull_request_tests.py`, `tests/test_repo_full_suite_workflow.py`, `tests/test_split_page.py::test_4_sync_keeps_the_command_page_current` and `tests/test_upgrade_to_installed_release.py`. | WORKER | No |

New moving parts: `--round` and `--handback` options on the existing `forge test` command. Both use the current builder round, with the existing test lane for selected tests and standalone lint. No new settings, workflows or result records.

## Notes

- The 120-second limit applies to each run, including a rerun after a fix. Test-lane admission and return to the builder use the existing queue. Leave whole-project custom commands to the regular checks when their setup starts services that the round check cannot safely clean up.
- Sample-data prototype rounds keep their existing browser proof instructions and do not run automated tests until sign-off. Use the existing handback and retry paths for both steps.
- Keep `test_select = "small"` as configured. An untouched related test outside that selection remains for the regular checks, including in Forge's own repo.
- Before each builder round ends, run `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small` as required by `AGENTS.md`.

### Choices made while answering notes

- Limit the new builder check to repos that test in CI, where builders currently leave the related tests to the pull request. Local-test repos keep their existing run across the whole change. This keeps coverage of earlier rounds and incoming merges, and lets close reuse a passing result.
