# Build Forge once per CI run

1 part · Risks: slower or blocked checks · New moving parts: shared build file and possible full-suite build job

## What changes for you

- Pull requests spend fewer runner minutes on Forge setup and repository checkout where the measurements show a saving, while keeping the same required checks and fork-safe review. (Source: the owner's story request, 7 Dec 2026.)

Design: none (the work changes CI setup behind the existing checks and adds no screen or user step).

## Why

Two sampled pull requests each installed Forge seven times, and the docs check built it separately. The checkout and install steps together took about one runner minute per pull request in those samples, so Neon's estimate of 10 to 15 minutes in savings remains unverified.

## Done when

1. **Measure checkout and Forge setup across representative pull requests first, including runs with a cold cache, and compare the baseline with Neon's estimate.**
2. **Use one Forge build per workflow run if it saves runner time after build and transfer costs, and fetch less Git history where the jobs can run without it.**
3. **Verify that required check names and results match on branch, fork and merge queue runs, and that trusted review still runs only trusted code.**

## Risks

A shared build could cost more runner time or delay checks that now start in parallel. A missing build file on a retry or too little Git history could block a check or change its result. Keep a change only when the timed comparison and check results support it. The workflow can be restored by reverting the task pull request.

## For the builders

### Done-when details

1. Before changing CI, record GitHub Actions run and attempt links for ordinary code pull requests that use one group and several groups, and for docs-only and close-record updates that skip work. Include a fork code run and confirm cold and warm cache cases from the job logs. Read checkout, Python and uv setup, Forge build and install, and test-selection step times per job. Sum runner time across jobs and report the time until checks finish separately. Report the number of source builds and installs for each event. Compare the timings with Neon's 10 to 15 minute estimate and keep the draft's two samples as preliminary evidence. Record the baseline, paired comparison, and decision in the task pull request or, if neither candidate saves time, in the task handoff for the coordinator.
2. Try a built Python package (wheel) for the `repo = "forge-source"` workflow. On a pull request, build from the checkout already used by `docs-check`, run selection with the wheel, and pass that wheel to groups that need to run tests. Preserve the existing fallback to conservative selection and the docs-only and parent-result shortcuts. A group rerun that now needs tests must still have access to that run's wheel, even if it reused the parent result on its first attempt. Measure one build of the run's revision for the scheduled and manual full-suite matrix and keep it there only if it pays for itself. Use the producing job's artifact identity for both whole-run and failed-job retries. If a group needs the wheel and cannot get it, fail the group and tell the reader to rerun all jobs. Keep the working trees and test commands tied to their existing revisions. Try fetching fewer objects or refs where appropriate. Keep the refs and merge ancestry used by docs selection, proof lookup, and the test picker. Compare matched runs with the same runner, cache state, pull request diff, and test workload. Count producer setup, build, upload, downloads, consumer installs, and any deferred Git fetches. Keep a shared build only where it reduces total runner time, and record the check completion time too. If the wheel costs more, keep the current install steps. Keep a smaller checkout only if it saves time and gives the same selection and results.
3. Compare the names, target commits, and conclusions of `tests` and `forge-pr-check` on same-repository and fork pull requests. Check green and red results, docs-only and close-record reuse, a requested rerun, and a missing review that stays pending. The `tests` result must still reflect selection and every required group, including failed or cancelled groups. For queue proof under the existing Forge flow, run the `forge land --all` and merge retest cases to check the result Forge consumes and when it retests against updated main. For hosted fork proof, run the candidate workflow on a base branch in an isolated test repository using the same check rules, so the trusted `pull_request_target` job actually uses the candidate workflow. Verify that the job installs only from the base checkout, reads the pull request head as Git data, and reports to that head with the same permissions. Keep its checkout, install, and status path. Wheel transfer stays inside its producing workflow run and outside the status-writing job. If the full-suite install changes, compare the scheduled and manual groups and the `forge-full-suite` result too. Record hosted run links alongside the local check results.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| CI | Measure and reduce CI setup | Measure first, keep the faster setup and checkout changes, and prove that the existing checks still decide the same way. Budget about 400 changed lines including the checked-in workflow. | 1, 2, 3 | `src/forge/prcheck.py`, `.github/workflows/forge.yml` (regenerated by `forge sync`), `tests/test_ci_build_workflow.py` | Paired hosted Actions runs for items 1–3. If setup changes, add one `forge sync` workflow test in `tests/test_ci_build_workflow.py` that exercises the changed setup through a test group and checks the trusted review boundary. Run `tests/test_docs_only_runner_allocation.py`, `tests/test_workflows_skip_close_records.py`, `tests/test_required_check_rejects_outside_branches.py`, `tests/test_testplace_fullrun.py::test_3_full_run_is_nightly_and_daily`, `tests/test_train_land_all.py::test_1_ready_changes_merge_after_one_combined_check`, and `tests/test_merge_retests_combined_change.py`. | | no | |

New moving parts: If item 2 proves a saving, one wheel artifact per eligible workflow run, shared through GitHub Actions, and a producer job for full-suite runs only if that path also saves time.

## Notes

- Forge's own workflow builds from source. Its test groups install from the tested checkout today, and trusted review installs separately from the pull request's base checkout. These are different workflow runs. The shared build is for jobs in one run and leaves trusted review's base install in place.
- New Forge client repos and existing clients that upgrade and sync keep their published Forge installs, runner settings, and check rules. This story targets Forge's own source workflow. The plugin, starter, and live Codex smoke workflows use different setup paths.
- Forge's repo settings list both `tests` and `forge-pr-check`. GitHub's current branch protection on `main` requires `forge-pr-check`. Preserve the existing names and rules in both places. Forge already has its own merge queue. The checked-in workflow has no `merge_group` trigger, and the current GitHub rules do not enable a native queue. GitHub's queue would need its own trigger and a way to prove both checks against the queued commit. [GitHub merge queue documentation](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue#triggering-merge-group-checks-with-github-actions)

### Question for the owner

Should this story verify the existing Forge merge queue, or should it also add support for GitHub's separate merge queue?

Owner answer (7 Dec 2026): Verify Forge's own merge queue only. Do not add support for GitHub's separate merge queue in this story.
