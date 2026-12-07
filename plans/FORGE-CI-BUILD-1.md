# Build Forge once per CI run

1 part · Risks: slower or blocked checks · New moving parts: a shared build file if it saves time

## What changes for you

- Pull requests spend fewer runner minutes on Forge setup and repository checkout where the measurements show a saving, while keeping the same required checks and fork-safe review. (Source: the owner's story request, 7 Dec 2026.)

Design: none (the work changes CI setup behind the existing checks and adds no screen or user step).

## Why

Two sampled pull requests each installed Forge seven times, and the docs check built it separately. The checkout and install steps together took about one runner minute per pull request in those samples, so Neon's estimate of 10 to 15 minutes in savings remains unverified.

## Done when

1. **Measure checkout and Forge setup across representative pull requests first, including runs with a cold cache, and compare the baseline with Neon's estimate.**
2. **Use one Forge build per workflow run if it saves runner time after build and transfer costs, and fetch less Git history where the jobs can run without it.**
3. **Verify that required check names and results match on same-repository and fork pull requests and in Forge’s merge queue, and that trusted review still runs only trusted code.**

## Risks

A shared build could cost more runner time or delay checks that now start in parallel. A missing build file on a retry or too little Git history could block a check or change its result. Keep a change only when the timed comparison shows repeatable savings and check results match. The workflow can be restored by reverting the task pull request.

## For the builders

### Done-when details

1. Before changing CI, record GitHub Actions run and attempt links for ordinary code pull requests that use one group and several groups, and for docs-only and close-record updates that skip work. Include a fork code run and confirm cold and warm cache cases from the job logs. Record checkout, Python and uv setup, Forge build and install, and test selection times by job. Count source builds and installs. Sum job durations for runner time and report the time until checks finish separately. Compare the baseline with Neon's 10 to 15 minute estimate and keep the two earlier samples as preliminary evidence. Use the merged shared-input workflow as the comparison baseline so changes in test selection do not count as savings.

2. Try the two savings separately in Forge's own workflow (`repo = "forge-source"`). Compare each candidate with the baseline using the same runner type, cache state, pull request changes, and test workload. Repeat runs when the timing difference is small. Count producer setup, build, upload, downloads, installs, and any later Git fetches. Keep each change only where it saves total runner time and preserves selection and results. Report the time until checks finish for each candidate. Check the combined result if both changes save time.

   - **Build once.** Build a Python wheel from the merge checkout already used by `docs-check`. Use it for selection and for pull request test groups that run tests. Preserve the conservative selection fallback and the docs-only and parent-result shortcuts. Make the wheel available when a group reuses a parent result on its first attempt and runs tests on retry. Keep downloads inside the producing workflow run and use the producer's artifact ID. Prove that a full rerun uses the new producer's wheel and a failed-job rerun can use the earlier successful producer's wheel. If a group needs a wheel and cannot get it, fail the group with a message to rerun all jobs. Keep the tested checkout and test command on their current revisions. Measure a shared build for scheduled and manual full-suite runs separately and add a producer job there only if it saves time. [GitHub Actions artifact downloads](https://github.com/actions/download-artifact#download-a-single-artifact-by-id)
   - **Fetch less.** Start where jobs can use fewer refs or objects without changing the tested commit. Preserve the refs, merge base, and commit history needed for docs selection, close-record reuse, proof lookup, and the test picker. Keep the existing fetch where the smaller checkout changes results or fails to save time.

   Record the baseline, paired comparisons, and decision in the task pull request. If neither candidate saves time, keep the current workflow and give the evidence to the coordinator in the task handoff.

3. Compare the names, target commits, and conclusions of `tests` and `forge-pr-check` on same-repository and fork pull requests. Cover green and red tests, a failed or cancelled group, docs-only and close-record reuse, a requested rerun, and a missing review that stays pending. Confirm that the aggregate `tests` check reflects selection and all required groups. Run the existing `forge land --all` and merge retest cases to prove which result Forge consumes and when it retests against updated main.

   Use an isolated test repository with the same check rules for the hosted comparison. Put the review workflow on its default branch, where GitHub loads it for the `workflow_run` event after the pull request workflow finishes. Verify that it installs Forge from the trusted default-branch checkout, reads the PR head as Git data, and publishes `forge-pr-check` to that head with the existing permissions. The status-writing workflow keeps its own checkout and install and consumes no pull request wheel. Keep the existing `merge_group` jobs on their current setup path. If the full-suite install changes, compare scheduled and manual groups and the `forge-full-suite` result for the tested revision too. Record hosted run links and focused test results in the task proof. [GitHub Actions workflow completion event](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_run)

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| CI | Measure and reduce CI setup | Measure the baseline, keep the changes that save runner time, and prove that existing checks reach the same results. Budget about 400 changed lines including the checked-in workflow. | 1, 2, 3 | `src/forge/prcheck.py`, `.github/workflows/forge.yml` (regenerated by `forge sync`), `tests/test_ci_build_workflow.py` (if setup changes) | Paired hosted Actions runs for items 1–3. If setup changes, add one `forge sync` case in `tests/test_ci_build_workflow.py` that runs the changed setup through a source test group and proves it tests the intended revision. Use the hosted reruns to prove artifact delivery. Run `tests/test_docs_only_runner_allocation.py`, `tests/test_review_record_reuses_parent_tests.py`, `tests/test_required_check_rejects_outside_branches.py`, `tests/test_testplace_fullrun.py::test_3_full_run_is_nightly_and_daily`, `tests/test_queue_land_all.py::test_1_one_run_starts_changes_oldest_first_and_merges_each`, and `tests/test_merge_retests_combined_change.py`. | FORGE-PRTEST-1/SHARED-INPUTS, FORGE-TESTSETUP-1/TOOLS | no | |

New moving parts: If item 2 proves a saving, one wheel shared through GitHub Actions for the jobs in an eligible run. Reuse the existing selection job for pull requests. Add a full-suite producer job only if the savings there cover its setup and transfer costs.

## Notes

- Forge's source test workflow and its trusted review workflow run separately. Source test groups install from the tested checkout. Trusted review installs separately from the default-branch checkout.
- New Forge clients at setup or adoption and existing clients at upgrade and sync keep their published Forge installs, runner settings, and check rules. The source-only change is generated by `forge sync`. The plugin, starter, and live Codex smoke workflows keep their current setup paths. There are no coordinator or builder command, setting, or guide changes.
- Forge's repo settings list `tests` and `forge-pr-check`. On 7 Dec 2026, GitHub branch protection on `main` required `forge-pr-check`, and the applicable branch rulesets were empty. Preserve both sets of rules. The checked-in workflows already have a `merge_group` trigger and a queue review job for GitHub's separate merge queue. The owner's answer limits this story's queue proof to Forge's merge flow. [GitHub merge queue documentation](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue#triggering-merge-group-checks-with-github-actions)
- `FORGE-PRTEST-1/SHARED-INPUTS` owns the overlapping renderer and generated workflow edits first. `FORGE-TESTSETUP-1/TOOLS` owns the overlapping test scope first. This part takes only the named source workflow paths and its focused test after those parts merge. The other started scopes require no edits for this story.

### Owner's answer

Should this story verify the existing Forge merge queue, or should it also add support for GitHub's separate merge queue?

Owner answer (7 Dec 2026): Verify Forge's own merge queue only. Do not add support for GitHub's separate merge queue in this story.
