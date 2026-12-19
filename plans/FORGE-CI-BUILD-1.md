# Measure Forge setup time in pull request checks

1 part · Risks: incomplete timing samples · New moving parts: none

## What changes for you

- You get a timing report showing where Forge pull request checks spend time on checkout and setup, and whether a shared build is worth testing. Any later change must save runner time, keep the required checks, and keep review safe for fork pull requests. (Source: the owner's story request, 7 Dec 2026, and answer, 10 Dec 2026.)

Design: none (the timing report adds no screen or user step).

## Why

Two sampled pull requests each installed Forge seven times, and the docs check built it separately. The checkout and install steps together took about one runner minute per pull request in those samples, so Neon's estimate of 10 to 15 minutes in savings remains unverified.

## Done when

1. **A timing report shows what representative pull requests spend on checkout, Forge setup, and test selection, including cold-cache evidence where available.**
2. **The report compares the measured time with Neon's estimate and states whether a shared build is worth a separate trial.**
3. **The report records what a later workflow change must prove about required checks on same-repository and fork pull requests, Forge's merge queue, and trusted review.**

## Risks

Missing logs or an uneven sample can make setup look cheaper or more expensive than it is. Report gaps and keep runner time separate from the time a person waits for checks. A future shared build could add transfer time, delay parallel jobs, or block a retry that cannot get its build file.

## For the builders

### Done-when details

1. Use completed GitHub Actions pull request attempts from Forge's own repository that ran the merged shared-input workflow. Start with the latest 30 completed runs. Sample one-group and multi-group code runs, docs-only runs, and close-record runs that reuse a parent's result. Include a fork code run when available. Use job logs to identify cold and warm caches and skipped or reused work. Report missing cases and timings as unknown. Keep older samples separate when the workflow differs. [GitHub Actions jobs by run attempt](https://docs.github.com/en/rest/actions/workflow-jobs#list-jobs-for-a-workflow-run-attempt)

   In `docs/ci-setup-timings.md`, link each pull request, run attempt, and measured job. Record runner type, cache result, job and step durations in seconds, and source build and install counts visible in logs. Break out checkout, Python and uv setup, source builds and installs, and test selection. Where a single step mixes build and selection, record the combined time unless the log separates them. Include `docs-check`, the test groups, the aggregate `tests` job, and the linked trusted review job when it can be matched to the attempt. Sum started job durations in runner minutes. Separately show elapsed minutes from the attempt's start to `tests` and to the matching `forge-pr-check` result where timestamps allow. Keep the two earlier samples as preliminary evidence.

2. Compare Neon's 10 to 15 minute estimate with observed checkout and setup totals. Show the time spent on repeated Forge builds and installs in eligible test jobs as an upper bound before the cost to build, upload, download, and install a shared package. Keep checkout and the trusted review install outside that bound. Say whether the evidence warrants a trial, and cite the numbers or gaps behind the decision. A later trial would compare repeat runs with the same runner type, cache state, pull request changes, and test workload. It would keep a shared build only if the net runner-time saving repeats and the time until checks finish is acceptable.

3. Record the current check names, results available from the sampled runs, and where each result is posted. Distinguish the aggregate `tests` result from the trusted `forge-pr-check` status on the pull request head. The future trial must compare both names, target commits, and results on same-repository and fork pull requests. Cover a pass, a failed or cancelled group, docs-only skipping, close-record reuse, reruns, and a missing review that stays pending. Verify that `tests` reflects selection and each required group's result. The trial must also show that Forge's own merge flow consumes the intended results and still checks combined changes when required. Existing proof starts with `tests/test_queue_land_all.py::test_1_one_run_starts_changes_oldest_first_and_merges_each` and `tests/test_merge_retests_combined_change.py`. The workflow that writes review status must still install and run only the default branch's Forge code and read the pull request head as Git data. [GitHub Actions workflow completion event](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_run)

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| CI | Measure CI setup | A timing report with linked runs, a decision on whether to trial a shared build, and the checks a trial would need to pass | 1, 2, 3 | `docs/ci-setup-timings.md` | Check report totals and check results against the linked Actions jobs and attempts. Run `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`. Hand off for the usual docs-only close. | | no | |

New moving parts: none

## Notes

- The report path has no overlap with the started parts. The shared-input change is already on the default branch and supplies the baseline. Read the workflows, settings, and tests as evidence. The task has one documentation file in scope. New clients at setup or adoption and existing clients at upgrade or sync receive the current checks.
- Forge's source test workflow and trusted review workflow run separately. Source test groups install from the tested checkout. Trusted review installs from the default-branch checkout and uses its existing permissions to write the result to the pull request head. Forge's settings list `tests` and `forge-pr-check`. On 7 Dec 2026, GitHub branch protection on `main` required `forge-pr-check`, and the applicable rulesets were empty.
- Deferred shared-build candidate for Forge's own pull request test workflow. Reuse the selection job to build a wheel, a built Python package, from its current checkout. Preserve the selection fallback, docs-only skipping, close-record reuse, test checkout, and full Git history and tags. Use the producing job's artifact ID within the same workflow run. Prove that a full rerun uses the new build and a failed-job rerun can use the earlier build, including when a group reused a parent result on its first attempt. A group that needs an unavailable wheel must fail with a message to rerun all jobs. The existing `merge_group` path must still install from source when `docs-check` is skipped. Scheduled and manual full-suite jobs are outside the candidate's scope. [GitHub Actions artifact downloads](https://github.com/actions/download-artifact#download-a-single-artifact-by-id) · [GitHub Actions reruns](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs)
- Use existing Actions evidence and the usual Forge close checks for this part. A separate hosted trial would need its own setup for comparable runs and fork proof. The timing report is the deliverable even when evidence is too weak to justify that trial.

### Owner's answer

Should this story verify the existing Forge merge queue, or should it also add support for GitHub's separate merge queue?

Owner answer (7 Dec 2026): Verify Forge's own merge queue only. Do not add support for GitHub's separate merge queue in this story.

Should we start with a timing report and defer the shared build, or arrange a separate GitHub trial to verify savings and fork checks before changing CI?

Owner answer (10 Dec 2026, main chat): Timing report first. Put off the shared build until the timing report shows where CI time goes.
