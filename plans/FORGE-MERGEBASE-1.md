# Test pull requests together before they merge

2 parts · Risks: queue setup and extra check runs · New moving parts: none

## What changes for you

- New client repos get merge protection guidance at setup, and existing client repos get it on upgrade to the next release. (Source: your merge protection request of 4 Dec 2026)
- Owners get the exact GitHub settings steps to require a merge queue or, where the queue is unavailable, to require branches to be up to date before merging. (Source: your merge protection request of 4 Dec 2026)
- Forge refuses to merge a pull request whose passing checks were run against an older default branch and tells the owner how to get fresh checks. (Source: your merge protection request of 4 Dec 2026)

Design: none (Forge uses its existing commands and GitHub's existing settings)

## Why

Two pull requests can pass separately and still break the default branch together. Forge can reuse passing checks when the changed files do not overlap, but a browser test in one file can still depend on a button renamed in another.

## Done when

1. **Setup, upgrade and the shared guide give the same GitHub settings steps, and Forge’s required checks run on GitHub merge queue entries.**
2. **When one pull request renames a button and another adds a browser test for its old name, the second merge is blocked if the combined checks fail.**
3. **Forge rejects stale passing checks even when the changed files do not overlap, and allows an otherwise ready pull request once its checks pass against the current default branch.**

## Risks

- GitHub can hold a queued pull request if one of the repo's required checks does not run on queue entries. Enable the queue after the updated workflows reach the default branch.
- A move on the default branch can add a check run before Forge can merge the next pull request.

## For the builders

### Done-when details

1. Put the steps in one section of the shared guide. Point to it after fresh init, after adoption, and from the target release's sync during upgrade. The workflow and guide ship at setup and in the upgrade pull request. On GitHub, open **Settings → Branches** and add or edit the protection rule for the exact default branch. Turn on **Require status checks to pass before merging** and select the repo's actual required checks after they have reported. Where the queue is available, turn on **Require merge queue**, choose squash, and keep **Only merge non-failing pull requests** enabled. Otherwise, turn on **Require branches to be up to date before merging**. Save the rule. Preserve protections against bypass and explain how to make custom required checks report on queue entries before enabling the queue. Repos without Actions use their own required checks, if configured. If neither protection is available for the repo, Forge still needs fresh evidence to merge, and merges made on GitHub depend on the protections the owner can enable.

   On `merge_group: checks_requested`, report the configured Forge check names on `merge_group.head_sha`. When Forge supplies `tests`, check out that commit and run the existing `forge test --change` path with `merge_group.base_sha` as its comparison base. Use the configured setup, runner and groups. Skip the ordinary pull request's path shortcut and result reuse for this event so the queue commit gets its own test result. Keep `forge-pr-check` meaningful on the queue commit by verifying GitHub's queue entry and the successful Forge review of each exact member head. Use GitHub's queue data and trusted base code, and fail if membership or review cannot be verified. Keep write credentials away from code under test. The inactive event must never report a same-named skipped job as a successful required check. Cover shipped output at init, adoption and upgrade, and run the generated checks on a real GitHub queue to verify the check names and their commit.

2. In the same GitHub queue run, use a new client repo with a real browser test. Open two pull requests from the same base. One renames a button in the app and the other adds a test that finds it by its old accessible name. Prove both pull requests pass on their own and touch disjoint files. Queue the rename first. Show the failing browser test on the second queue commit and verify on GitHub that the second pull request did not merge. Correct the locator and show the new queue commit pass and merge.

3. Before a direct merge, use the latest fetched default commit and the current pull request head. When the default commit is missing from that head, reuse the close path to combine and publish the change, and wait for the required checks on the resulting head. When tests run locally, keep the existing test command and single test lane and only publish the combined change after the local retest passes. Explain the base moved and how to retry after fresh checks or fix a failure. Recheck the default branch after waiting, keep the expected-head check in GitHub, and apply the same rule if the default branch moves again. Reuse the existing ready record and review rules.

   Apply the same check through `forge land`, including named batches and `--all`. Use the existing one-at-a-time merge path for direct merges. Retire Forge's temporary draft train as a merge path because its one run tests the final batch and can miss a broken intermediate merge. On branches with GitHub's queue, keep the normal review and pull request check gates, and let GitHub admit and test the queued change. `forge merge` and `forge land` report that the pull request is queued and return while GitHub runs its checks. On retry, check GitHub's queue state before closing or submitting again. Leave an already queued head alone. If GitHub removed that head after the queue checks failed, stop with the pull request link and direct the builder to the failure in its GitHub timeline. Keep the pull request open for the normal fix and close steps. Automatic repair or resubmission of a rejected head is out of scope. Keep completion details available for GitHub's squash commit and record completion and clean up only after GitHub confirms the merge.

   At the command boundary, give Forge an old green head and move the default branch by changing a disjoint file. Verify it makes no direct merge request while the refreshed check is missing or red, and merges when the exact refreshed head passes. Cover a second move during the wait and keep the existing conflict, local retest, and ready-record checks. Exercise a named batch whose final combined result would pass while an earlier candidate fails, and show that the failed candidate is never merged on the batch result alone. For `forge merge` and `forge land`, exercise queue admission, a retry while still queued, and removal after a failed queue check while the pull request's own checks stay green. Verify the queued status, the stop and link after removal, and that neither state resubmits the head or cleans up the work. Verify that a corrected head can pass the usual gates and cleanup follows GitHub's merge confirmation.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| QUEUE | GitHub merge protection | Setup and upgrade point to the same settings steps. GitHub runs Forge's required checks and blocks a broken combination. | 1, 2 | `src/forge/init.py`, `src/forge/sync.py`, `src/forge/prcheck.py`, `src/forge/fasttest.py`, `src/forge/templates/skill.md`, `.github/workflows/forge.yml`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_setup.py`, `tests/test_live_adopt.py`, `tests/test_upgrade_to_installed_release.py`, `tests/test_testplace_workflow.py` | Extend the fresh init, live adoption and installed-release upgrade cases to check the guide and notice. In `test_testplace_workflow.py`, exercise the emitted merge-group checks with distinct event-base and default-branch commits to prove which one selects tests. Preserve the local-only workflow case. Run the two-pull-request browser case on a GitHub merge queue. | — | yes | |
| FRESH | Checks against the current default branch | Forge's direct and batch merge paths require fresh checks for each candidate. Queued pull requests finish through GitHub. | 3 | `src/forge/merge.py`, `src/forge/land.py`, `src/forge/checks.py`, `src/forge/templates/skill.md`, `src/forge/templates/slow-ci-reference.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/slow-ci-reference.md`, `.codex/skills/forge/slow-ci-reference.md`, `tests/test_merge_skips_ci_without_overlap.py`, `tests/test_merge_rechecks_new_default_commits.py`, `tests/test_merge_uses_ci_tests.py`, `tests/test_merge_retests_combined_change.py`, `tests/test_merge_command.py`, `tests/test_train_land_all.py`, `tests/test_queue_land_all.py` | Replace the old disjoint-file shortcut case with the stale-to-fresh `forge merge` case. Update the existing repeated-move and batch cases for per-candidate proof. Extend the queue command cases for admission, a pending retry, removal after failed queue checks, and cleanup after a confirmed merge. | QUEUE | yes | |

New moving parts: none

## Notes

- Keep setup and upgrade on the current branch-protection policy. The owner applies the merge protection settings. Use the target release's existing `forge sync` call for the upgrade notice so upgrades from older releases also show it. Keep the current checks for repos that use custom CI or run app tests locally, the current `merge = "human"` choice, and the upgrade path for a draft train started on an older release.
- For the queue settings, choose a squash commit message that includes the pull request title and description so Forge's completion markers can be recorded. Keep GitHub's queue as the server-side gate for queued changes. For direct merges, the strict up-to-date rule also covers a default-branch move between Forge's last fetch and GitHub receiving the merge request. [GitHub merge queue settings](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue), [GitHub branch protection](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/managing-a-branch-protection-rule), [GitHub CLI merge behavior](https://cli.github.com/manual/gh_pr_merge)
- Use the existing installed-release upgrade test. Run the queue proof in a disposable GitHub repo that supports merge queues and save the two pull request and check-run links. A local GitHub stub can prove which head Forge requests and when it calls merge. GitHub's actual queue run proves that the server uses the checks on the queue commit.

### Choices made while answering notes

- Return as soon as GitHub confirms the pull request is queued. GitHub owns the check wait, and Forge can pick up the result on the next run without changing the queued head.
- Stop with the pull request link when GitHub removes the same head after failed queue checks. The GitHub timeline gives the removal reason, and the existing fix and close steps can prepare a corrected head. Leave automatic queue repair and resubmission for later because the failed checks belong to the queue commit.
- Use related tests against the base recorded in the merge-group event and run them on its exact queue commit. This keeps the routine merge policy in [decision 0107](../docs/decisions/0107-test-place.md) and includes a newly added browser test even if the default branch moves before the run starts.
