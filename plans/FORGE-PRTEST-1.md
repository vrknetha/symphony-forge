# Catch more test failures before they reach main

2 parts · Risks: some test runs take longer · New moving parts: none

## What changes for you

- Pull requests automatically run a broader set of tests when shared templates, settings or ignore files change. (Source: the owner’s story request, 6 December 2026.)
- Forge holds a pull request for a shared repair when the same Vitest or Playwright failures from the client app’s test script also occur on main. (Source: the owner’s story request, 6 December 2026.)

Design: none (the existing pull request checks and repair wait keep the same screens and steps).

## Why

Narrow pull request checks can miss regressions from shared files, and the hold for failures already on main only recognizes pytest. Neon’s 6 December audit counted 24 test repair commits among the last 204 commits on main.

## Done when

1. **Pull requests that change each of the three shared input types run the affected suites even when no test file changes, and ordinary pull requests still run selected tests.**
2. **Vitest and Playwright failures reported by the configured client test script cause a hold only when every reported failure is reproduced on main, and matching pytest failures still cause a hold.**
3. **New clients get the updated checks at setup, and existing clients get them on upgrade.**

## Risks

Risks: qualifying pull requests run more tests, and replaying the client script on main can delay the repair decision. Both steps use the repo’s configured tests.

## For the builders

### Done-when details

1. Widen the Forge-managed pull request test check in repos that run it on GitHub. Classify the pull request’s own changes using the existing base and head from GitHub, before docs skipping or group reduction. Use the full path list, including deleted and moved-from paths. Cover files under a `templates/` directory (including Forge’s shipped templates), shared test and build settings at the root or in a package, and shared ignore files. Reuse the explicit settings names and the requirements and TypeScript settings patterns in `small_change`. For other settings, match only named package lockfiles and known build or test runner config names, such as `pnpm-lock.yaml`, `uv.lock`, `vite.config.ts`, `vitest.config.ts` and `playwright.config.ts`. Also include Forge’s test workflow and `.forge/always-tests.txt`, and recognize `.gitignore`, `.dockerignore`, `.ignore`, `.npmignore`, `.eslintignore` and `.prettierignore` by name. An ordinary source or test edit still takes the existing selection path, including `test_select = "small"` where configured.

   Have the synced selector pass the same shared-input decision to the group matrix and the test step. On qualifying diffs run `forge.toml`’s `test` through `forge test --change`, ahead of docs-only and selected-test shortcuts, including an explicit `fast_test`. If the repo only configures `fast_test`, keep running it. Use the grouping that the full command supports, including fixed shards, even if its layout differs from the ordinary pull request command. Apply the decision in both the single-job and grouped workflows. Keep the existing required `tests` check and test proof. The decision applies only to the pull request job, using the repo’s configured test runner.

   Prove this on a fresh client using the generated workflow and selector and the real `forge test --change` command. For a template-only change, a runner-config-only change and an ignore-only deletion, check that the configured suites outside the narrow selection actually run. Use an ordinary edit to `apps/api/app/core/config.py`, `src/config.ts`, `src/lock.py` and `config.test.ts` as the control and show it still runs only selected tests. Cover a one-job layout and a split full command whose fast command uses one group. Use test receipts from the commands to check all the intended groups ran. Keep `tests/test_small_pull_request_tests.py` and `tests/test_testplace_workflow.py` passing.

2. Collect named Vitest and Playwright failures from the actual runners beneath the configured test script. Use the existing Node preload to attach a Forge reporter to Vitest after it resolves and creates its reporters. For Playwright, use its additional reporter slot (`PW_TEST_REPORTER`) when free. Capture outcomes in a private temporary report per runner process. Leave the client’s reporter flags, configured reporters, output paths and shard arguments intact. [Vitest reporter creation](https://github.com/vitest-dev/vitest/blob/v3.2.4/packages/vitest/src/node/core.ts#L296-L300) · [Playwright reporter creation](https://github.com/microsoft/playwright/blob/main/packages/playwright/src/runner/reporters.ts#L55-L77)

   Enable capture for pull request tests and main replay independently of plan-note proof. When both need results, use the additive reporter’s outcomes to supply the existing proof receipts too, with no second reporter injection. Preserve and mark the proof’s existing group-one coverage when it deliberately runs unsharded. If a runner cannot attach the additive reporter, keep its existing test and proof behavior and treat its automatic hold evidence as unavailable. A case identity includes the runner, project or configuration when it distinguishes cases, repository-relative file, and full test title. Use final test outcomes after runner retries. Keep the existing readable failure summary and carry the complete structured report through `review.test_run` and `worker._failing` even when the surrounding Actions log is long. Preserve old pytest log support.

   In `mainred.hold`, require named case evidence for each failed test job, excluding the aggregate `tests` job when the group jobs supply the evidence. Unreadable evidence, a failed non-test check, or a runner failure without a named case sends the item back to its builder. Reuse the fetched, detached default-branch worktree and the existing repair lock. For JavaScript cases, run `test` from that worktree’s `forge.toml` with its normal setup. For an ungrouped full command, replay once. Use the command and group numbers in the failed job to check whether the pull request used the same full command and group layout with `{group}/{groups}`. If so, replay each failed `test group k of N` once with `FORGE_GROUP=k` and `FORGE_GROUPS=N`. For fixed `{group}/N` shards, replay `1` through `N`. For other differing or unconfirmed pull request layouts, including a fast command or a proof run that removed sharding, replay every group of the full command using its configured full-suite layout. Keep each shard as a separate invocation so an early failure cannot stop the remaining replays. Use the existing grouping rules and fall through to the builder if the main command’s groups or prerequisites cannot be established.

   Keep the focused replay for pytest-only failures. Hold only when every reported case fails on the default branch too. An extra failure on main cannot stand in for a missing match, and a passing, skipped or differently named case cannot count. If an earlier suite failure in a replay keeps a reported case from running, send the item back to its builder. Use the existing shared fix, wait and resume behavior.

   Prove the path from `forge test --change` to `forge land` on a fresh client whose package script runs pinned Vitest and Playwright, using the setup pattern in `tests/test_thinreview_record.py`. Use Playwright tests that exercise assertions without launching a browser. Check that both client config-file reporters still write to their chosen paths, including a run that satisfies a plan-note proof and also produces complete failure evidence. Exercise an explicit Vitest output override such as `--outputFile.json`. Stub GitHub log delivery with the actual command output, including grouped jobs and Actions log prefixes. Use a fail-fast script with Vitest red in one group, Playwright red in another and a third group passing. Use replay receipts to check that matching dynamic layouts replay only the failed groups and that a different pull request layout replays all fixed shards of the full command. Show that two matching red branches wait for one fix and that a partial match, a missing case report or an unrelated failed job goes to the builder. Use identical titles in different projects to prove that project identity matters. Keep the existing pytest shared-fix, fall-through and resume cases in `tests/test_land_main_red.py`, and keep the human-readable details in `tests/test_vitest_failure_details.py`.

3. Setup and adoption ship the workflow, selector and guide through the existing sync path. The upgraded CLI supplies the new replay behavior, and `forge upgrade` runs the installed release’s sync to refresh the workflow, selector and guide. Each part proves its behavior on a fresh client with the files Forge ships. Keep `tests/test_upgrade_to_installed_release.py` passing. There is no record conversion to add to that test.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| SHARED-INPUTS | Run broader checks for shared files | Selects the configured suites and groups when a shared input changes, and updates the shipped workflow and guide | 1, 3 | `src/forge/templates/review-tests.py`, `src/forge/prcheck.py`, `src/forge/fasttest.py`, `src/forge/templates/skill.md`, `.forge/review-tests.py`, `.github/workflows/forge.yml`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/SKILL.md`, `tests/test_pr_shared_inputs.py` | `tests/test_pr_shared_inputs.py::test_1_shared_inputs_run_the_configured_suites` | | no | |
| MAIN-REPAIR | Hold for matching client test failures on main | Reads named failures from existing CI logs and replays the configured test script before using the shared repair wait | 2, 3 | `src/forge/node_workers.cjs`, `src/forge/fasttest.py`, `src/forge/review.py`, `src/forge/worker.py`, `src/forge/mainred.py`, `tests/test_land_client_main_red.py` | `tests/test_land_client_main_red.py::test_2_client_failures_hold_only_when_main_matches_every_case` | SHARED-INPUTS | no | |

New moving parts: none

## Notes

- The 6 December audit count in Why is the starting evidence. `docs/decisions/0107-test-place.md` sets the ordinary pull request and nightly test split. `plans/FORGE-PRSMOKE-1.md` records the small selection rule, and `plans/FORGE-CIBASE-1.md` records the existing shared repair wait.
- `SHARED-INPUTS` owns the tracked copies from `forge sync`. `MAIN-REPAIR` extends the existing wait without changing what the coordinator does when a branch waits. Keep temporary runner reports in the test run and use the existing Actions log, with no new stored state.

### Choices made while answering notes

- Use explicit setting names for the broader check because matching any filename containing `lock` or `config` would widen checks for ordinary app and test edits.
- Add a private reporter after runner configuration and share its outcomes with plan-note proof when both need them. This preserves the client’s output and uses each test’s result after retries. Mark proof runs that disable sharding because their group number alone does not identify what ran. If the runner cannot supply a complete report through that hook, use the existing builder path because Forge cannot confirm that main fails the same cases.
- Replay only failed groups when the pull request and main use the same dynamic full layout. Replay every full-command group when the layouts differ, the match cannot be confirmed, or main uses fixed shards because the pull request group numbers may point to different cases. Each replay keeps the script’s normal fail-fast behavior. A case the replay never reaches cannot support a hold.
- Build `MAIN-REPAIR` after `SHARED-INPUTS` because the two tasks both touch `fasttest.py`. The later task uses its existing proof collection path to consume the additive report.
