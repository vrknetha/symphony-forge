# Keep older approved work moving

1 part · Risks: none · New moving parts: none

## What changes for you

- Forge picks up ready parts of approved stories and started fixes regardless of how long they have been idle. (Source: the owner's story draft, 7 Dec 2026)
- The existing `forge next` list shows how long pending work has been idle. Forge respects explicit holds and drops. (Source: the owner's story draft, 7 Dec 2026)

## Why

After seven days without a recorded step, the runner skips otherwise eligible work. Someone has to pick it up by hand for it to move again.

## Done when

1. **An eligible approved part and an eligible started fix both move forward after eight idle days without an owner reminder.**
2. **Explicitly held or dropped items stay paused, and the waiting view shows elapsed time for pending work.**
3. **New repositories get this behavior at setup, and existing repositories get it on upgrade with their recorded holds and drops preserved.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Remove the seven-day cutoff from approved story discovery and local started work in the runner, including its scan after fetching. Keep the approval, dependency, scope, ownership, stop, check and merge rules. Use the same age-independent selection in `forge next --wait` so old pending work keeps the wait open. Extend the runner test with two fresh-repo cases, an approved story with its first part still unstarted and a started fix. Set their recorded activity eight days back, wake the runner with `forge lanes`, and observe the part and the fix reach merge under the existing test merge policy. Replace the old case that expected the runner to leave an eight-day-old fix alone.
2. In the pending work list from `forge next`, use the existing last-moved timestamp, which falls back to approval or start. Show an elapsed duration for approved stories with pending parts and started fixes, including work too recent for the stale-work list. Keep the existing elapsed-day line for stale entries and show age only once. Omit age when there is no usable timestamp. Extend the list test to show elapsed time for a recent approved story and a recent started fix and to retain the old age and held status checks. Run the existing hold and drop tests to prove a held story's parts stay out of the runner and a dropped fix stays out of the pending list. Extend `test_1_runner_takes_recent_work` with a recently started fix whose checkout contains an ignored local file. Drop the fix with `forge fix drop`, verify its checkout is retained, and wake the runner with `forge lanes`. Verify the runner completes a pass and neither sends the dropped fix to a builder nor merges it.
3. New repositories get the new behavior through `forge init` or adoption. Existing repositories get it through the normal upgrade and guide refresh. Update the shipped guide and both checked-in copies. In the existing fresh-init test, check the new guide text for both hosts, prove `forge next --wait` waits for the eight-day-old fix, and keep the saved-stop check. In that freshly initialized repository, use the hold and drop commands to set a held story and a dropped fix. Verify through `forge next` before and after `forge sync` that the story stays held and the fix stays off the pending list. After sync, undo the drop and verify the fix returns to the list to prove the drop record survived. Run the existing installed-release upgrade test unchanged to verify the upgrade delivers both updated guides.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| PICKUP | Keep older work moving | Pick up eligible work at any age, show how long it has been idle, and preserve holds and drops through upgrade. | 1, 2, 3 | `src/forge/runner.py`, `src/forge/stops.py`, `src/forge/ideas.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_runner_keeps_work_moving.py`, `tests/test_runner_moves_approved_work_to_merge.py`, `tests/test_runner_wait_for_stop.py`, `tests/test_idea_list.py` | `tests/test_runner_keeps_work_moving.py::test_1_runner_takes_recent_work` with the new idle and retained-checkout cases, `tests/test_runner_moves_approved_work_to_merge.py::test_1_runner_moves_approved_work_to_merge`, `tests/test_idea_list.py::test_3_session_and_next_report_stale_git_work_without_changing_it`, `tests/test_story_hold.py::test_1_dropped_story_does_not_run_its_started_part`, `tests/test_fix_drop.py::test_1_drop_hides_a_fix_and_preserves_its_remote_commits`, `tests/test_runner_wait_for_stop.py::test_6_wait_keeps_saved_stops_on_a_new_repo`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs`. | | no | |

New moving parts: none

## Notes

- The waiting view is the pending work list in `forge next`. `forge next --wait` remains the command that listens for a new stop. Keep the existing stale-work notices as information. The runner can proceed without an answer to them.
- Age affects the display only. A missing timestamp still allows otherwise eligible work to move. Upgrade uses the existing records and settings, with no data conversion.
- Run the required builder checks `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`.

### Choices made while answering notes

- Give every planned test its file path and test name so `forge test` selects the named checks, including the unchanged hold and drop tests.
- Check that holds and drops survive `forge sync` in the fresh-repo test because upgrade refreshes the guides through sync and this story converts no records. Reuse the installed-release test to check guide delivery on upgrade.
- Use `User-facing: no` because the task changes terminal text and runner behavior. Omit the design line so screen review applies only to work that needs it.
- Exercise a dropped fix whose checkout stays on disk because the runner can still find it. Use a recently started fix so the drop itself must keep it out of the runner.
