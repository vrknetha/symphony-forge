# Run the full test suite after a default branch repair

2 parts · Risks: none one-way · New moving parts: one job in the existing GitHub workflow

## What changes for you

- After the fix for a failed full test run merges, Forge starts the full suite on the default branch. Held work continues when the suite passes. (Source: your request, 1 Dec 2026)

Design: none (Forge takes over the test launch and updates the existing hold message. People use the same repair and merge steps.)

## Why

A failed full test run holds other work, and merging the repair leaves that work waiting until someone starts another full run or the scheduled run passes.

## Done when

1. **Forge starts exactly one full test run on the default branch after the repair fix merges, whether a person or Forge merges it.**
2. **A passing run releases held work automatically, and a failing run keeps the hold in place.**
3. **The hold message no longer asks anyone to start a full run by hand.**
4. **New repos get this behavior at setup, and existing repos get it on upgrade.**

## Risks

The new job needs permission to start the full test workflow. If GitHub rejects the request, the job shows the error and held work stays waiting until a full run passes. There is no data migration.

## For the builders

### Done-when details
1. Use the merged pull request event as the single trigger for merges through GitHub and through `forge merge`. The job runs only for a same-repo `fix/` pull request merged into the actual default branch. Read its committed `.factory/fixes` record at the merge commit. Recognize the repair from the failed-full-run command that `forge next` already offers, matching the selected workflow file and default branch in the saved problem and Done when. Match both the `scheduled` and `manual` forms, including repairs started before the upgrade. An unrelated fix, a closed unmerged pull request, or a merge to another branch starts no full run.

   In the generated `forge.yml`, handle the `closed` activity on `pull_request_target` separately from the existing pull request check, including its cancellation group. Keep the existing open and update activities. Run trusted workflow code and pass the merged record and event fields as data. Keep `actions: write` on the dispatch job alone. Dispatch the selected full test workflow once on the default branch through `workflow_dispatch`. Re-running the launch job must not dispatch again, and an ambiguous response must not cause a second request. [GitHub pull request events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request_target) · [GitHub workflow dispatch API](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event)

   Run the generated full job against its checked-out default-branch event commit, as it does for a scheduled event, so another merge during the wait for a machine cannot prevent the suite from running. Keep the local and non-default-branch checkout checks. Both workflows use GitHub’s existing result channel. Prove the launch with the job shipped by setup or sync, real fix records, and fixtures at the GitHub API boundary. On GitHub, the merged pull request, dispatch job and resulting full run are the receipts for one launch.
2. Keep the newest finished full run as the shared merge gate. A queued, running or cancelled attempt does not clear a hold from a failed run. An explicit failure keeps the hold in place. Have the existing background runner treat a land child’s `red_default` refusal as a wait before it records an owner stop or schedules a retry. Check the suite result on the normal pass, once per waiting repo. Keep the ready work available without repeating build rounds or asking the owner to restart it. A pass returns the part to its normal merge step. With human merging, this means the existing ready-to-merge handoff. Test a failure followed by another recovery that passes, with no command from the owner to release the part. Preserve explicit owner stops and the separate wait for a fix to a branch check.
   Owner's split choice for HOLD: Owner chose split (1 Dec 2026): merge the hold release now; move the two rarer cases (merge after exhausted GitHub retries, land --all with a stale local checkout) to a follow-up fix
3. Update the shared `forge merge` and `forge land` hold message to point to the repair shown by `forge next` and say that Forge starts the suite after the repair merges. Keep exit status 1 for `forge land <part>` when it hits the hold. `forge land --all` exits 1 and lists held parts under `Needs you`, with the same repair advice. When `--all` tests ready parts together in a merge train, the existing merge gate refuses a held part. The train reports that refusal and returns the remaining parts to the existing one-at-a-time path. Fixes can still merge. Update the shipped guide and the two tracked host copies. Keep the instructions for release and sign-off full runs.
   Owner's split choice for HOLD: Owner chose split (1 Dec 2026): merge the hold release now; move the two rarer cases (merge after exhausted GitHub retries, land --all with a stale local checkout) to a follow-up fix
4. Ship the job through the workflow generated by setup and refreshed on upgrade. For a new repo, prove `forge init` installs it and `forge sync` refreshes stale generated output. Existing repos get it when the upgrade’s workflow reaches the default branch. Use `full_suite_workflow` when configured, with its existing `workflow_dispatch` entry point. Otherwise use `forge.yml` for CI-test repos. Repos with only local full tests still use their existing local path. Keep the existing release upgrade check and regenerate the tracked workflow for Forge itself. No settings or saved fix records need conversion.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RUN | Start the suite after the repair merges | Ship one launch through setup and sync. Handle built-in and configured workflows and keep the full run tied to its default-branch checkout. | 1, 4 | `src/forge/prcheck.py`, `src/forge/fullrun.py`, `.github/workflows/forge.yml`, `tests/test_main_has_only_nightly_tests.py`, `tests/test_repo_full_suite_workflow.py`, `tests/test_testplace_fullrun.py` | Run the generated launch job’s command against merged fixes for a failed `scheduled` run, a failed `manual` (`workflow_dispatch`) recovery run, and an unrelated fix. Check one dispatch for each repair and merge path, the configured target, and no dispatch on rerun. Exercise the generated full test command after the default branch moves. Run `tests/test_upgrade_to_installed_release.py` and check generated workflow parity. | — | no | |
| HOLD | Carry on when the suite passes | Carry a full-run wait through the background runner and explain the automatic recovery in the land message and guide. | 2, 3 | `src/forge/merge.py`, `src/forge/land.py`, `src/forge/runner.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_runner_keeps_work_moving.py`, `tests/test_nightly_result_controls_merges.py`, `tests/test_manual_full_run_controls_merges.py`, `tests/test_train_land_all.py` | Drive the background runner with queued, failed and passed dispatch results. Assert no owner stop or repeat build and that a pass resumes work in either merge mode without a new land command. Update the single-item and `--all` hold cases to check exit status 1 and the repair advice. Exercise `--all` with two ready story parts in an agent-merge CI repo. When the combined check passes but the full run has failed, both parts appear under `Needs you` with the repair advice and neither is reported merged or ready for a human merge. Check that `forge sync` refreshes both guide copies. | RUN | yes | |
| HOLD-FOLLOWUP | Follow-up for Carry on when the suite passes | Owner chose split (1 Dec 2026): merge the hold release now; move the two rarer cases (merge after exhausted GitHub retries, land --all with a stale local checkout) to a follow-up fix | 2, 3 | `src/forge/merge.py`, `src/forge/land.py`, `src/forge/runner.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_runner_keeps_work_moving.py`, `tests/test_nightly_result_controls_merges.py`, `tests/test_manual_full_run_controls_merges.py`, `tests/test_train_land_all.py` | Drive the background runner with queued, failed and passed dispatch results. Assert no owner stop or repeat build and that a pass resumes work in either merge mode without a new land command. Update the single-item and `--all` hold cases to check exit status 1 and the repair advice. Exercise `--all` with two ready story parts in an agent-merge CI repo. When the combined check passes but the full run has failed, both parts appear under `Needs you` with the repair advice and neither is reported merged or ready for a human merge. Check that `forge sync` refreshes both guide copies. | HOLD | yes |  |

New moving parts: one repair-merge job in the existing GitHub workflow (items 1 and 4).

## Notes

- The repair is the fix started from the existing failed-full-run command shown by `forge next`. Matching its committed record lets GitHub recognize the same repair regardless of who merges it and avoids treating ordinary fixes as repairs. Ordinary default-branch merges still start no full suite.
- `forge merge` and `forge land` already use the same full-run result. The gap is that a full-run hold currently leaves the background runner’s normal wait path. Reuse that path and the existing GitHub result instead of adding a second queue or recording a copy of the result in Forge.

### Choices made while answering notes

- Keep exit status 1 and the `Needs you` summary for direct land commands because callers already use them to tell that a merge did not go through. The background runner uses its existing wait path for this refusal so it can resume ready work on a passing run without an owner command.
- Keep merge-train scheduling and fallback as they are. The same merge gate already refuses a held part, and the existing fallback lets the remaining changes proceed one at a time while repair fixes can still merge.
- Cover both forms of the repair command. A failed recovery run is recorded as `manual`, so its repair must also start the full suite when it merges.
