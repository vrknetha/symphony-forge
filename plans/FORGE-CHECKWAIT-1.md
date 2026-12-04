# Forge reports and resolves stalled waits

2 parts · Risks: none · New moving parts: none

## What changes for you

- Forge publishes a saved review before waiting on the GitHub check that needs it.
- When an item reaches the check wait limit, Forge stops that item and tells the owner once what it is waiting for.
- `forge next` distinguishes a pending check from a job waiting for a CI runner.

Design: none (this uses the existing commands and stop and resume flow).

## Why

Forge can wait indefinitely for a check that depends on something only Forge can supply, and its next-step report can mistake a pending GitHub status for a queued CI runner.

## Done when

1. **When a required check depends on an unpushed review or another result Forge can supply, Forge pushes it and resumes checking, or stops the item and tells the owner what prevented the push.**
2. **When an item reaches the wait limit, Forge creates one owner stop naming the blocker, with no duplicate notices from repeated polls or restarts.**
3. **Forge next shows a pending status as a pending check and reports a queued CI runner only when GitHub shows a queued job.**
4. **The next release gives this behavior to new client repos at setup and existing client repos on upgrade.**

## Risks

Risks: none

## For the builders

### Done-when details

1. The trusted review check reads the committed review and reports pending while that evidence is missing.
   `forge close` saves the review before `checks.push_after_checks`. The wait before that push already recognizes
   Forge's own review check by name, but treats other pending commit statuses as running jobs. Keep the wait for
   independent code CI and same-code retries whose results the record push could cancel. Use the existing push and
   retry paths for the review and any other already-saved Forge result that a check is known to need.

   Exercise `forge close` on an open pull request with completed code CI, a saved local review and pending statuses
   on the old head. Observe the review reach the remote before the check can pass, then require green checks on the
   new head. If Git rejects the publication after the existing retries, prove that the review stays local and the
   owner sees one stop with the actual rejection.

2. Use one expiry path for the waits before record publication and on the pushed head. Keep the current 10-minute
   close and merge window and 30-minute land window when no job is active and no progress is visible. Real queued
   or running jobs can outlast those windows, up to six hours per check-wait phase. The ceiling applies while the
   poll waits for GitHub API quota too. Land can renew its no-progress window on a real change, such as a job
   starting or a check completing. Repeated copies of a pending status and unchanged queued jobs cannot extend
   their applicable limits. Keep the `FORGE_CHECKS_WAIT` no-progress override and its single observation at zero.

   After handling saved records, use the existing per-item stop and notice to name the outstanding check and its
   state, or the GitHub problem if no result is available. The runner keeps the item parked across polls and
   restarts. A named `forge land` resumes it. A temporary combined merge check still falls back to checking members
   individually when it expires.

   Exercise a queued job before the record push in `forge close`, a pending status on the pushed head in the
   runner's `forge land`, and quota blocking the poll in `forge merge`. Use controlled GitHub replies and time.
   Observe one stop per item and one notice through a runner restart. Verify that another item can proceed and
   that the owner can resume the stopped item after its checks pass.

3. Use the current pull request head's existing GitHub check data. A pending commit status names the check and
   shows it as pending. Use the runner wording only for an explicitly queued GitHub Actions job. When both are
   present, report both. Keep the existing running-job and elapsed-time reporting. Extend the `forge next` journey
   test on a newly set up client to exercise pending, queued and mixed replies, and keep its running and unknown-time
   cases.

4. New client repos get the behavior when they initialize or adopt an app. Existing client repos get it when they
   upgrade to the release containing both parts. The implementation ships in Forge, and upgrade sync refreshes the
   shared guide. The new-client command tests and the existing upgrade-to-installed-release check cover this path.
   It needs no record conversion or new client setting.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RECOVER | Publish saved reviews and stop expired waits | The required check can read the saved review. An expired wait or failed publication stops only that item and tells the owner what happened. | 1, 2 | `src/forge/checks.py`, `src/forge/github.py`, `src/forge/close.py`, `src/forge/merge.py`, `src/forge/land.py`, `src/forge/runner.py`, `src/forge/stops.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_fix_close_pushes_its_review_commit_while_the.py`, `tests/test_runner_stops_one_item_and_tells_the_owner.py`, `tests/test_land_waits_for_running_checks.py` | Add the close publication and rejected-push case in `tests/test_fix_close_pushes_its_review_commit_while_the.py` and the wait expiry and restart case in `tests/test_runner_stops_one_item_and_tells_the_owner.py`. Update the missing-check assertion in `tests/test_land_waits_for_running_checks.py`. Rerun `tests/test_record_push_waits_for_checks.py`, `tests/test_checks_finish_after_long_runner_queues.py`, `tests/test_land_waits_for_check_progress.py` and `tests/test_check_waits_follow_api_quota.py`. | | yes | |
| REPORT | Report pending checks and queued jobs accurately | `forge next` says what GitHub is waiting for. Verify the complete behavior has a setup and upgrade path. | 3, 4 | `src/forge/journey.py`, `tests/test_journey_next.py` | Extend `tests/test_journey_next.py::test_4_forge_next_says_what_each_running_item_waits_on`. Run `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs` with both parts present. | RECOVER | yes | |

New moving parts: none

## Notes

- The saved review is the first known check dependency this work handles. The code shows how a pending commit status can hold the current wait open. The command test must reproduce that behavior before the fix.
- Six hours is a ceiling for each check-wait phase so real CI can finish after a long queue. If a job still needs more time, the existing `forge land` command resumes the item after the owner sees the named blocker.
- RECOVER updates the shipped guide and its checked-in copies with the wait limit and how to resume. REPORT checks setup and upgrade after both runtime changes are present.
