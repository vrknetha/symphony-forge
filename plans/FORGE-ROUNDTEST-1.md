# Catch related test failures before builders hand back work

2 parts · Risks: none · New moving parts: none

## What changes for you

- In repos where tests run in CI, builders run a time-limited check for files they changed in the current build or repair round. They fix failures they find and rerun the check before handing back the work. The regular checks cover tests that run out of time or cannot be safely selected for a local run. Builders in repos that test locally keep their existing check across the whole change. (Source: your request, 4 Dec 2026)

- Builders run Forge’s existing checks for proof list entries, applicable UI rules and configured fast lint before handing back a build or repair round.

Design: none (the check runs inside the existing builder round)

## Why

On Forge’s merged pull requests from 25 Nov to 3 Dec, tests failed after the build in 68 of 209 story-part rounds and 55 of 234 fix rounds. Serious review findings also caught existing tests broken by removed names or arguments.

Forge can first report these mechanical failures after handback, costing another builder round. The December 6 audit found that 8 of 62 measured story parts merged in one round.

## Done when

1. **Before handback in CI-test repos, the builder runs only the tests selected by applying CI's rules to files changed in the current round.**
2. **An empty selection starts no test command, and a nonempty run stops at its time limit.**
3. **The builder fixes and reruns failures from the round check within the same round. Local-test repos keep their existing builder test run across the whole change.**
4. **CI continues to run as before.**
5. **The worker brief and shared guide describe the new step, which ships in the next release for new client repos at setup and existing client repos on upgrade.**

6. **Each applicable check reports failures while the builder can still fix them, and the builder reruns the failed checks before handback.**
7. **The round reuses Forge’s existing check rules, and close and CI keep their current coverage.**
8. **The builder brief and shared guide explain the step for new and newly adopted repos at setup and for existing repos on upgrade.**

<!-- Update the tasks and evidence for the added idea. -->

## Risks

Risks: none

## For the builders

### Done-when details

1. Add `forge test --round <base>` to the existing test command. The base is the commit at the start of this round, after the default-branch merge. In a clean checkout, select from the difference between that commit and the builder's committed `HEAD`. This keeps earlier rounds and the incoming merge out of selection. Reuse the pull request's file-to-test rules for this input. For pytest, include `test_select`, shared test inputs, configured basic tests and `Proof list` tests named in this round's commits. Reuse the picker for the configured `forge test --pytest {base}` wrapper too. For Vitest and Jest, reuse the runner's changed-file selection and list the matches before execution. Keep the repo's test arguments and setup for selected tests. When a custom command cannot supply a safe local selection, leave it to the regular checks and report why. Prove at the command boundary that the round check and CI select the same related tests for the same file changes. Include a broken existing test that the round picks, and a witness that unrelated tests and earlier-round work stay out.
2. With no round changes, or once selection returns no tests, return without starting setup or a test run. List-only discovery may inspect runner configuration and list files. After admission to the existing test lane, allow 120 seconds for runner discovery, setup and execution together. On expiry, stop the test process and its children, release the test slot, and tell the builder that the regular checks still need to run. Keep any failure already reported visible. Prove that an empty selection never reaches the test launcher and that a slow child stops and releases its slot. Exercise a passing run and a genuine test failure through the same command.
3. In CI-test repos, give the builder the check in full and continued briefs and in the existing reminder to commit. In local-test repos, all three prompts continue to direct builders to bare `forge test` for the whole change against the merge base, so close can still reuse the passed result. Keep the local-test assertions in `tests/test_workers_run_related_tests_once.py`. Take a fresh start point for each CI-test `forge work`, including a repair that continues an existing conversation. The builder commits, runs the check in the foreground, fixes and commits any failures, and reruns against that same start point before handback. The commit reminder uses this round's start point too. If the initial merge has a conflict, the worker records the base just after committing the resolution and before making round edits. Prove through `forge work` that a repair round with earlier work and an incoming default-branch change sees a real failing test, repairs it, and sees it pass before handback using the same base. Use a scripted worker for the model's responses and edits. Exercise the native and background brief paths through their existing tests.
4. The regular pull request, close and full-suite checks keep their existing results and coverage. Keep the round result out of their reusable test records. Prove that the existing `forge test --change` still checks the full pull request's changes and that `forge test --full` still includes unrelated tests. Run the existing test-place and custom-command tests to check where CI runs and how it groups tests.
5. Describe the command, when to run it and how to handle empty, failed and timed-out runs in the brief, the shared guide and the shared test-audit instructions. New and newly adopted client repos get the step with setup when tests run in CI. Existing clients get the new brief with the next Forge release and the refreshed guide through normal upgrade and sync, with their current settings. Exercise setup, sync and the resulting worker brief on a new CI-test client. The existing installed-release upgrade test remains the upgrade witness.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| CHECK | Run a bounded round check | Ship `forge test --round <base>`, reuse the CI selectors and existing test lane, and document the command in the shared guide. About 400 changed lines. | 1, 2, 4 | `src/forge/fasttest.py`, `src/forge/quicktest.py`, `src/forge/templates/skill.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/SKILL.md`, `tests/test_round_test_command.py` | `tests/test_round_test_command.py` for round selection, empty selection, timeout, failure and CI result separation. Run `tests/test_small_pull_request_tests.py`, `tests/test_testplace_selection.py` and `tests/test_custom_commands_choose_groups.py` for existing behavior. | | No | |
| WORKER | Check and repair in one round | Put the tested command and round start point in CI-test worker briefs, carry them through the existing worker paths, and ship the matching test-audit guidance. About 350 changed lines. | 3, 5 | `src/forge/worker.py`, `src/forge/native.py`, `src/forge/templates/brief.md`, `.codex/skills/test-audit/SKILL.md`, `.claude/skills/test-audit/SKILL.md`, `tests/test_round_test_handback.py`, `tests/test_workers_run_related_tests_once.py`, `tests/test_worker_nudge_names_related_tests.py` | `tests/test_round_test_handback.py` for a failed check, repair and passing rerun before handback. Update `tests/test_workers_run_related_tests_once.py` and `tests/test_worker_nudge_names_related_tests.py` for briefs, the commit reminder and synced guidance. Run `tests/test_work_rounds_merge_default.py` and `tests/test_tools_native_work.py` for merge order and native dispatch. | CHECK | No | |

New moving parts: none

## Notes

- The 120-second limit applies to each run, including a rerun after a fix. Test-lane admission and return to the builder use the existing queue. Leave whole-project custom commands to the regular checks when their setup starts services that the round check cannot safely clean up.
- Sample-data prototype rounds keep their existing browser proof instructions until sign-off. The bounded check uses the existing handback and retry paths for CI-test rounds.
- Both builders run the two cheap Forge rule checks named in `AGENTS.md` before their round ends.

### Choices made while answering notes

- Limit the new builder check to repos that test in CI, where builders currently leave the related tests to the pull request. Local-test repos keep their existing run across the whole change. This keeps coverage of earlier rounds and incoming merges, and lets close reuse a passing result.
