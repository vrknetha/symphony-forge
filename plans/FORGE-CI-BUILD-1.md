# Build Forge once per CI run

1 part · Risks: slower or blocked checks · New moving parts: a shared build file if it saves time

## What changes for you

- You get a breakdown of what pull requests spend on Forge setup and checkout. Where a shared build proves a saving, pull requests use fewer runner minutes and keep the same required checks and fork-safe review. (Source: the owner's story request, 7 Dec 2026.)

Design: none (the work changes CI setup behind the existing checks and adds no screen or user step).

## Why

Two sampled pull requests each installed Forge seven times, and the docs check built it separately. The checkout and install steps together took about one runner minute per pull request in those samples, so Neon's estimate of 10 to 15 minutes in savings remains unverified.

## Done when

1. **Measure checkout and Forge setup across representative pull requests first, including runs with a cold cache, and compare the baseline with Neon's estimate.**
2. **Use one Forge build per pull request run only if comparable GitHub Actions runs show a repeatable saving after build and transfer costs. Record the measurements either way.**
3. **Before keeping a workflow change, verify that required check names and results match on same-repository and fork pull requests and in Forge’s merge queue, and that trusted review still runs only trusted code.**

## Risks

A shared build could cost more runner time or delay checks that now start in parallel. A missing build file on a retry could block a check. Keep the change only when the timed comparison shows repeatable savings and check results match. The workflow can be restored by reverting the task pull request.

## For the builders

### Done-when details

1. Use completed GitHub Actions runs of the merged shared-input workflow as the baseline. Record run and attempt links for code pull requests that use one group and several groups, and for docs-only and close-record updates that skip work. Include a fork code run if one is available. Confirm cold and warm cache cases from the logs and record any missing samples, including a missing fork run. Record checkout, Python and uv setup, Forge build and install, and test selection times by job. Count source builds and installs. Sum job durations for runner time and report the time until checks finish separately. Compare with Neon's 10 to 15 minute estimate and keep the two earlier samples as preliminary evidence.

2. Limit the candidate to a shared build in Forge's own pull request workflow (`repo = "forge-source"`). Require completed paired Actions runs for that candidate and the baseline with the same runner type, cache state, pull request changes, and test workload. Require repeat measurements when the timing difference is small. Count producer setup, build, upload, downloads, and installs. Compare total runner time and time until checks finish. The worker uses existing run evidence and hands back the commit for the usual `forge close` checks.

   - **Build once.** Build a Python wheel from the merge checkout already used by `docs-check`. Use it for selection and for pull request test groups that run tests. Preserve the conservative selection fallback and the docs-only and parent-result shortcuts. Make the wheel available when a group reuses a parent result on its first attempt and runs tests on retry. Keep downloads inside the producing workflow run and use the producer's artifact ID. Require hosted evidence that a full rerun uses the new producer's wheel and a failed-job rerun can use the earlier successful producer's wheel. If a group needs a wheel and cannot get it, fail the group with a message to rerun all jobs. Keep the tested checkout and test command on their current revisions. [GitHub Actions artifact downloads](https://github.com/actions/download-artifact#download-a-single-artifact-by-id) · [GitHub Actions reruns](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs)

   Commit `docs/ci-setup-timings.md` with the baseline, available comparisons, and adoption decision. If the saving or the required hosted proof is missing, commit the report alone and close the task as a docs-only change. State which evidence led to that outcome.

3. Before adopting the candidate, use completed hosted runs to compare the names, target commits, and conclusions of `tests` and `forge-pr-check` on same-repository and fork pull requests. Cover green and red tests, a failed or cancelled group, docs-only and close-record reuse, a requested rerun, and a missing review that stays pending. Confirm that the aggregate `tests` check reflects selection and all required groups. Run the existing `forge land --all` and merge retest cases to prove which result Forge consumes and when it retests against updated main.

   Verify that the status-writing workflow installs and runs Forge only from its trusted default-branch checkout, reads the PR head as Git data, and publishes `forge-pr-check` to that head with the existing permissions. Keep the existing `merge_group` jobs on their current setup path. In the workflow generated by `forge sync`, prove that a pull request test group uses the wheel and tests the intended revision, a pull request group that needs an unavailable wheel fails with a message to rerun all jobs, and a `merge_group` test group skips the wheel download and installs from source with `docs-check` skipped and its outputs empty. Record hosted run links and focused test results in the task proof. [GitHub Actions workflow completion event](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_run)

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| CI | Measure CI setup | Record the baseline and adoption decision. Keep a shared build when the timed comparison and check results support it. Budget about 400 changed lines including the checked-in workflow. | 1, 2, 3 | `docs/ci-setup-timings.md`. If the shared build is adopted, also `src/forge/prcheck.py`, `.github/workflows/forge.yml` (regenerated by `forge sync`), and `tests/test_ci_build_workflow.py`. | For a report-only change, cite the timing report and its linked runs as the docs-only proof. If setup changes, use the paired hosted runs and reruns for items 2–3. In `tests/test_ci_build_workflow.py`, cover the three generated workflow behaviours in item 3. Run `tests/test_docs_only_runner_allocation.py`, `tests/test_review_record_reuses_parent_tests.py`, `tests/test_required_check_rejects_outside_branches.py`, `tests/test_testplace_fullrun.py::test_3_full_run_is_nightly_and_daily`, `tests/test_queue_land_all.py::test_1_one_run_starts_changes_oldest_first_and_merges_each`, and `tests/test_merge_retests_combined_change.py`. | FORGE-PRTEST-1/SHARED-INPUTS, FORGE-TESTSETUP-1/TOOLS | no | |

New moving parts: If items 2 and 3 are met, one wheel shared through GitHub Actions for eligible pull request jobs. Reuse the existing selection job to build it.

## Notes

- Forge's source test workflow and its trusted review workflow run separately. Source test groups install from the tested checkout. Trusted review installs separately from the default-branch checkout.
- New Forge clients at setup or adoption and existing clients at upgrade and sync keep their published Forge installs, runner settings, and check rules. The source-only change is generated by `forge sync`. The plugin, starter, and live Codex smoke workflows keep their current setup paths. There are no coordinator or builder command, setting, or guide changes.
- Forge's repo settings list `tests` and `forge-pr-check`. On 7 Dec 2026, GitHub branch protection on `main` required `forge-pr-check`, and the applicable branch rulesets were empty. Preserve both sets of rules. The checked-in workflows already have a `merge_group` trigger and a queue review job for GitHub's separate merge queue. The owner's answer limits this story's queue proof to Forge's merge flow. [GitHub merge queue documentation](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue#triggering-merge-group-checks-with-github-actions)
- `FORGE-PRTEST-1/SHARED-INPUTS` owns the overlapping renderer and generated workflow edits first. `FORGE-TESTSETUP-1/TOOLS` owns the overlapping test scope first. If adopted, the shared build touches only the named source workflow paths and its focused test after those parts merge. The other started scopes require no edits for this story.

### Choices made while answering notes

- Use completed Actions logs and the usual Forge close checks. A separate hosted trial would need a test repository, a fork, and someone to run it outside the worker's round. Defer that setup pending the owner's choice. Start with a timing report because the two samples showed only about a minute of setup and checkout. Record gaps in historical coverage so a missing fork run cannot count as fork proof.
- Close with a timing report alone if the saving or hosted proof is missing. The measured result is useful even when Forge setup stays as it is, and the report gives close a real change to review.
- Limit the shared build to pull request jobs. The scheduled and manual full-suite experiment would need a separate producer and its own hosted comparison.
- Keep full checkout history and tags. Forge needs them to select tests from release maps, decide when to collect release traces, and archive old releases for upgrade tests.
- Prove the unavailable-wheel refusal and the existing source install on `merge_group` in the generated workflow. A successful pull request run exercises neither path.

### Owner's answer

Should this story verify the existing Forge merge queue, or should it also add support for GitHub's separate merge queue?

Owner answer (7 Dec 2026): Verify Forge's own merge queue only. Do not add support for GitHub's separate merge queue in this story.

### Question for the owner

Should we start with a timing report and defer the shared build, or arrange a separate GitHub trial to verify savings and fork checks before changing CI?


Owner answer (10 Dec 2026, main chat): Timing report first. Put off the shared build until the timing report shows where CI time goes.