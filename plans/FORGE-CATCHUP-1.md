# Stop repeating client CI on clean catch-up merges

2 parts · Risks: a quick check can miss failures that need the full suite · New moving parts: none

## What changes for you

- When Forge merges a pull request directly and the default branch has moved, it runs a quick build or type check on the combined changes if they have no conflicts or overlapping files. If that check passes and GitHub allows the merge from the current pull request commit, Forge uses that commit’s last passing pull request test run.
- Builders on older branches follow the default branch’s current rule on running tests locally.

Design: none (builders and coordinators use the same commands and steps).

## Why

Forge waits for a fresh CI result after every catch-up merge, even when the default branch touched none of the pull request’s files. Measured client pull requests ran CI up to eight times, and older branches can still tell builders to repeat those tests locally.

## Done when

1. **Start by tracing a single pull request and a batch through Forge’s merge paths to determine where the existing merge train can handle catch-ups.**
2. **A conflict-free catch-up with no overlapping files passes the quick check and merges using the last passing pull request test run. Overlapping files or a failed quick check trigger the usual retest.**
3. **The nightly full suite runs on the default branch.**
4. **The builder brief and round note use the default branch’s test rule even when the work branch predates it.**
5. **The first release carrying this change is after v1.2.59. New clients get it at setup or adoption, and existing clients get it on upgrade.**

## Risks

Risks: changes in different files can still break behavior together. A quick check can miss that, so the nightly full suite still runs on the default branch. If Forge cannot run the quick check or GitHub requires fresh checks, the merge takes the usual time.

## For the builders

### Done-when details

1. Confirm the two routes before changing them. `forge merge` checks a ready pull request against the fetched default branch. `forge land` closes and then merges each member of a named batch or `--all`, so the same direct merge decision covers both single and batch runs. The old Forge draft merge train was retired in [FORGE-MERGEBASE-1](FORGE-MERGEBASE-1.md). GitHub's merge queue still checks the combined `merge_group`, including changes ahead of the pull request in the queue. Prove that the second of two ready pull requests can reuse its own passing test run after a disjoint first merge. Use the existing batch failure and queue tests to verify that a failed member or merge group still cannot merge. [GitHub merge queue rules](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue)

2. Use the shortcut for direct merges with a passing app-test check on the exact reviewed pull request commit. Compare the file changes from the true common ancestor to both the pull request and the fetched default tip, counting deletions and both paths of a rename. Reuse the result only for a clean combination that needs no replay or guide repair and whose incoming changes leave test configuration, workflows and dependency inputs intact. Run the client's existing root `typecheck` script, or its `build` script if there is no `typecheck`, on the combined tree using the configured package runner and installed dependencies. If there is no usable script, the command fails, files overlap, or GitHub requires an updated branch, follow the existing refresh and retest path. Keep the trial local and the original pull request commit intact on success. Reuse Forge's existing check, merge permission and nightly gates, final default branch fetch and GitHub's exact pull request commit match. If the default branch moves again, recompute eligibility and check the new combination. A conflict follows existing conflict recovery. [GitHub branch protection rules](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches#require-status-checks-before-merging)

   Update the existing direct-merge test to show that the cheap command sees both changes, the merge uses the originally checked commit, and the pull request branch is never pushed on that route. Cover overlap, a failing or unavailable quick check, and a branch GitHub requires to be current. Show that a failed fresh check still prevents a merge, and keep the repeated-default-move and conflict recovery cases passing.

3. Run the existing nightly workflow test. It exercises the shipped schedule and the full `test` command on the default branch even when pull requests use `fast_test`, and checks that a run from another branch does not count. Keep the nightly merge gate test passing. Use the existing schedule and the existing provision for clients that run their own full-suite workflow.

4. In `worker.py`, use the existing fetched-default configuration reader for the test-place decision in the initial brief, resumed brief and commit nudge. Keep the work branch as the source of its code and preserve the existing sample-data instructions. Extend the worker command test so that the work branch would ask for local testing and the default branch says CI. Verify the prompts from the real `forge work` entry point and keep the existing local-mode case passing.

5. Ship the runtime behavior in the first release carrying both parts, after v1.2.59. Use the existing setup and adoption paths to install the release and deliver the updated guides. Existing clients receive the same runtime and guides when `forge upgrade` installs the release and runs its sync. Use the fresh-client, adoption and installed-release upgrade checks for those paths. No record conversion is needed. The release cut owns its version bump and release note.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| TEST-RULE | Use the default branch’s test rule | Initial and resumed builders get the current test instructions. The existing nightly workflow and install paths prove delivery. | 3, 4, 5 | `src/forge/worker.py`, `tests/test_worker_nudge_names_related_tests.py` | Extend `tests/test_worker_nudge_names_related_tests.py::test_1_the_commit_nudge_and_continued_round_use_the_test_lane`. Run the fresh-client case in that file, `tests/test_testplace_fullrun.py::test_3_full_run_is_nightly_and_daily`, `tests/test_nightly_result_controls_merges.py`, `tests/test_adoption_runs_tests_in_ci.py::test_1_adoption_with_actions_enables_tests` and `tests/test_upgrade_to_installed_release.py` as regressions. | | yes | |
| CATCH-UP | Reuse passing checks on clean catch-ups | Single and batch direct merges share the quick check and existing fallback. The shipped guides explain when Forge reuses checks. | 1, 2 | `src/forge/merge.py`, `src/forge/checks.py`, `src/forge/quicktest.py`, `src/forge/templates/skill.md`, `src/forge/templates/slow-ci-reference.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/slow-ci-reference.md`, `.codex/skills/forge/slow-ci-reference.md`, `tests/test_merge_skips_ci_without_overlap.py`, `tests/test_train_land_all.py` | Update the cases in `tests/test_merge_skips_ci_without_overlap.py` and add the successful batch case in `tests/test_train_land_all.py`. Run `tests/test_merge_rechecks_new_default_commits.py`, `tests/test_merge_refreshes_behind_base.py`, `tests/test_merge_uses_ci_tests.py`, `tests/test_queue_land_all.py::test_6_github_queue_lifecycle`, `tests/test_testplace_workflow.py::test_5_queue_tests_block_a_broken_combination` and `tests/test_upgrade_to_installed_release.py` as regressions. | FORGE-PRTEST-1/SHARED-INPUTS, FORGE-RUNVIEW-1/VIEW, FORGE-SOURCES-1/GUIDE | yes | |

New moving parts: none

## Notes

- The count of up to eight CI runs per client pull request is the baseline recorded in Why. The single and batch tests count which commits get checked and which commit GitHub is asked to merge.
- `TEST-RULE` can start independently. `CATCH-UP` is this story’s sole guide owner and waits for the three parts that already own the shared guide paths. Update the guide source and use the sync layout those parts leave on the default branch. The nightly, upgrade and queue checks in the Tasks table are read-only regressions. The workflow, settings reader, sync code and their existing tests stay with their current owners.
