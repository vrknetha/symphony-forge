# Start overdue nightly full tests automatically

1 part · Risks: GitHub can delay both schedules · New moving parts: 1 scheduled GitHub Actions job

## What changes for you

- If Forge's 03:00 UTC full test run is missing at 03:30 UTC, Forge starts the existing full test workflow on the default branch, even with the board closed. (Source: your request, 10 Dec 2026)
- The board shows when the run is overdue, links to the fallback run once GitHub accepts it, and gives you a step to take if Forge cannot confirm that it started. (Source: your request, 10 Dec 2026)

Design: none (the status and link fit in the board's existing Now view)

## Why

The nightly run started 10 to 12 hours late on two consecutive days, leaving teams to start it by hand while story merges were held.

## Done when

1. **If the 03:00 UTC full test run is still missing at 03:30 UTC, Forge starts the existing workflow with the board closed and shows the result on the board.**
2. **A full run already queued, running or completed for that night needs no fallback, and repeated checks start at most one fallback run.**
3. **New and newly adopted client repos get the fallback at setup, and existing client repos get it after upgrade and sync.**

## Risks

GitHub can delay or skip both scheduled runs. If the 03:00 run arrives after Forge has started a fallback, both full runs may use time on GitHub's test machines. When Forge cannot confirm a start, the board points to Actions so people can check before starting a run by hand. [GitHub's schedule troubleshooting](https://docs.github.com/en/actions/how-tos/troubleshoot-workflows#scheduled-workflows-arent-running)

## For the builders

### Done-when details

1. Ship `.github/workflows/forge-nightly-fallback.yml` with one job scheduled for 03:30 UTC and job-level `actions: write` using the repository token. Use the repo's `runner` setting, which defaults to `ubuntu-24.04`. Keep the full test jobs and their status in `forge.yml`. After a successful run-list read confirms the slot is empty, dispatch `forge.yml` on the default branch with `return_run_details: true`, as the existing repair job does. Publish the returned run ID in a named step as confirmation. The board reads that step from the first attempt of the fallback check and links to the confirmed full run. [GitHub token rules](https://docs.github.com/en/actions/concepts/security/github_token#when-github_token-triggers-workflow-runs) · [Dispatch API](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event) · [Job steps by attempt](https://docs.github.com/en/rest/actions/workflow-jobs#list-jobs-for-a-workflow-run-attempt)

   Use the existing Now view and keyboard-accessible links. After the cutoff, show “Nightly full tests are overdue” while the slot is empty and the check is pending or missing. Keep the confirmed fallback link through that slot. If the check is missing, GitHub refuses the request or Forge cannot confirm the result, tell the user to check Actions and start the existing full workflow there if no run appears. A later full run clears the overdue or unconfirmed message. An unreadable run list cannot establish that the slot is empty. Exclude the fallback check's own failures from the generic scheduled-failure list so they do not suggest a test repair. Actual full-suite failures keep their usual Needs you entry. `test_1` runs the shipped job against the GitHub fixture with the board closed, then checks the rendered status, exact accepted link and action after rejection or uncertainty.

2. A night runs from 03:00 UTC inclusive to the next 03:00 UTC exclusive. Look for `schedule` or `workflow_dispatch` runs of `forge.yml` created in that slot on the default branch, in any state or conclusion. Ignore pull request runs, other branches, and other slots. The job checks from 03:30 UTC and only the first attempt of the first scheduled fallback check for the slot may dispatch. Use the check's run history to enforce this across distinct checks. Send at most one dispatch request from that attempt, including if its response times out. Board refreshes only read GitHub. `test_2` exercises the cutoff, matching and nonmatching runs, repeated checks and the uncertain dispatch response using the same job fixture. [Workflow run filters](https://docs.github.com/en/rest/actions/workflow-runs#list-workflow-runs-for-a-workflow)

3. Use the existing `ships()` hook and its init, adoption and upgrade/sync paths. Ship the fallback wherever Forge ships its own 03:00 UTC full suite. Reuse that eligibility from `src/forge/fullrun.py` for the board. Repos with local full runs or a repo-managed full workflow follow their existing full-run rules. For an ineligible repo, `fullrun.ships()` emits a deletion entry only if the fallback file exists. A fresh `forge init --actions no` completes its first commit with the fallback absent.

   When a settings fix removes a required check, `src/forge/checks.py` accepts the fallback path only if the committed result matches `fullrun.ships()` for the new settings. An absent path matches the empty deletion marker or omitted entry when the repo is ineligible. The existing refusal still applies if the fallback differs from the generated result or the fix mixes check removal with unrelated edits. Extend the existing `test-place` case in `tests/test_check_removal_isolated.py` to prove the fallback is present before the switch, removed by sync, and accepted by close and merge.

   Add the fallback path to `LISTED` in `tests/test_setup.py` and `GENERATED["plain"]` in `tests/test_split_ships.py`. Run both files to verify their exact init and sync inventories. Extend `tests/test_testplace_settings.py::test_6_new_and_existing_repos_pick_a_test_place` to verify presence after eligible fresh init and adoption and absence after fresh and adopted `--actions no` init. `test_3` verifies that upgrading from an earlier installation ships the fallback job with the repo's custom `runner` label and that sync removes it after a switch to a repo-managed full suite. Update the shipped full-run reference and sync Forge's tracked copies and fallback workflow to exercise the same shipping path here.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| FALLBACK | Start and show the overdue full run | A repo set up with Forge's nightly suite starts an overdue run once and shows its result on the board. | 1, 2, 3 | `src/forge/fullrun.py`, `src/forge/templates/nightly-fallback.yml`, `src/forge/board_facts.py`, `src/forge/board_app/now.js`, `src/forge/templates/close-reference.md`, `src/forge/checks.py`, `.github/workflows/forge-nightly-fallback.yml`, `.claude/skills/forge/close-reference.md`, `.codex/skills/forge/close-reference.md`, `tests/test_overdue_nightly_full_run.py`, `tests/test_check_removal_isolated.py`, `tests/test_setup.py`, `tests/test_split_ships.py`, `tests/test_testplace_settings.py` | `test_1_starts_the_overdue_run_and_shows_its_result`, `test_2_skips_a_run_already_covered`, `test_3_ships_the_fallback_at_upgrade_and_removes_it_on_sync` in `tests/test_overdue_nightly_full_run.py`. Run `tests/test_check_removal_isolated.py`, `tests/test_setup.py`, `tests/test_split_ships.py`, `tests/test_testplace_settings.py::test_6_new_and_existing_repos_pick_a_test_place`, `tests/test_failed_full_run_needs_you.py` and the two Forge rule checks. | | yes | |

### FALLBACK

- The scheduled check starts the existing workflow with the board closed. The board shows the overdue status, the accepted run or the next action.
- Runs already present and repeated checks produce no additional fallback runs.
- Setup and upgrade install the check where eligible. Switching away removes it cleanly.

Estimate six hand-edited production files, about 260 changed production lines and under 250 new hand-written test lines. Share the GitHub fixture from `tests/test_runner_without_gh.py` across the dispatch cases and reuse the board harness and upgrade fixture. Extend existing setup, sync and check-removal cases. Run Forge commands in tests and exercise the shipped job at the GitHub API boundary.

New moving parts: one scheduled GitHub Actions job per eligible repository for items 1 and 2.

## Notes

- Use 03:30 UTC as proposed. The fallback covers the 03:00 UTC schedule Forge ships. The full-run reference already gives repos with their own workflow control of that workflow's schedule.
- The task paths are clear of the started, unmerged scopes. The fallback ships separately from the workflow owned by the full-suite reporting part. The full-run reference and its synced copies carry the guide change, so the coordinator skill files reserved by the round-test part are outside this task.
- Reuse the existing dispatch and returned-run pattern from the repair job in `src/forge/prcheck.py` and the existing board refresh from `src/forge/board_facts.py`. GitHub's run and job records supply the history and confirmation.

### Choices made while answering notes

- Keep the fallback in the same part as its setup and removal. The check-removal gate accepts the result of sync for this workflow so a repo can switch to local tests in the usual settings fix. It still refuses unrelated changes.
- Request deletion only when the fallback file exists. Fresh init stages the paths it gets from `ships()`, so an ineligible repo must omit an already absent file.
- Update both existing file inventories because the fallback changes what init and sync write. Extend the existing test-place and check-removal cases so each setup or removal path has proof without another repo fixture.
- Use the repo's existing `runner` setting for the fallback job so it can run where GitHub-hosted runners are disabled.
