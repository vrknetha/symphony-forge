# Every unfinished Forge item stays visible and keeps moving

5 parts · Risks: recovery can race with a teammate’s push, and a notice can repeat after a restart · New moving parts: shared work list, saved stops and question retries, expiring recovery claims

## What changes for you

- Forge records why each item stopped and publishes the stop on the item’s branch so teammates can see it in the next-step report and board. (Source: the owner’s story request)
- Forge handles routine recovery itself and keeps delivering one concrete question to the owner until the owner answers. (Source: the owner’s story request)
- The runner, next-step report, and wait mode use one list of unfinished work regardless of age. A teammate’s runner can recover an item while its original laptop is offline. (Source: the owner’s story request)

Design: none (the existing board, reports, notifications and answer steps show the current state)

## Why

The runner treats routine recovery as owner work, some cold-read questions appear only when someone checks the queue, the seven-day cutoff hides open items, and stops saved on one laptop leave teammates unable to resume them.

## Done when

1. **Forge reclassifies already parked items on upgrade, merges the default branch when it can do so cleanly and reruns close, refreshes stale Forge pins, and retries temporary failures at increasing intervals.**
2. **Forge saves one question for each unresolved stop and retries delivery after failure or restart until the owner answers, even when nobody has wait mode open.**
3. **Every open Forge pull request, started branch or worktree, active plan, and unmerged approved part has a running action, a scheduled action with a wake condition, or a delivered unanswered question.**
4. **A CLI test seeds old and remote work, a stale pin, and an owner question, fails a delivery, and restarts the runner without a waiter. Every seeded item is acted on or its question is delivered.**
5. **In a two-clone CLI test, both teammates see the same stop on an old blocking pull request. Only the runner that wins an expiring claim against the exact branch tip recovers it, and the dependent part resumes after merge under the existing merge policy. Owner decisions stay with the original owner.**
6. **New clients get this at setup or adoption, and existing clients get it on upgrade. The coordinator guide explains how stops, questions, and teammate recovery work.**

## Risks

- Another person can push to a branch during recovery. Check that the branch still matches the claimed commit, preserve local edits, and use the existing checks and merge policy.
- A restart after the notification service accepts a notice can repeat it. Keep one question per stop and pace delivery using the saved retry time.
- A laptop can have work that has yet to reach the remote. Keep the pending publication visible there and make teammate recovery available once the branch and stop are published.

## For the builders

### Done-when details

1. On the first runner pass after upgrade, read existing parked records in place and classify them from the saved reason and current branch evidence. Keep an explicit `forge stop`, a conflict, a dirty checkout or a required decision visible with its next step. For routine recovery, fetch the default branch, use the existing clean merge and pin refresh paths before dispatching on a stale release, and rerun close through its normal checks. Persist the next eligible retry using the existing increasing delays. Record the reason, branch, owner and next step with the existing item state, and publish it through the branch's normal push path. If publishing fails, keep it pending and retry. Prove with the runner CLI that an old automatic park clears after a clean update, a temporary failure backs off, and a manual stop stays parked. The installed-release test covers the actual upgrade.
2. Save one question for the current stop, including cold-read questions, approval requests and existing worker questions. Keep its identity, original owner, first accepted delivery and next attempt across restarts. Publish the question and delivery status with the stop. Keep reminder timing in the owner's existing local runner state. Use the existing notifier's result to confirm delivery and leave it scheduled when the notifier is unavailable. Schedule failed deliveries and paced reminders from the runner even without a waiter. Close the question when the existing answer or approval is recorded for that stop. A teammate can see the reason and who needs to answer while delivery stays with the original owner. Prove that a cold-read question survives a failed notice and a restart, becomes delivered, and stops sending after the owner answers.
3. Build the shared list from open Forge pull requests, local and remote started branches, worktrees, active plans and merged approvals with unfinished parts. Count each item once, regardless of age. Retire items when merge, drop or supersession is confirmed. Each item has a running action, a scheduled action with a wake condition such as a retry time or prerequisite merge, or an unanswered question with a recorded successful delivery. A pending delivery is scheduled work. Keep the last known work visible during a failed refresh and keep polling while a wake condition remains. Have the runner, `forge next`, `forge next --wait` and board read the same facts and reasons. Replace the runner CLI case that expects old work to be skipped. Include a local branch without a worktree and check that pending work still appears in the report and wait mode stays open.
4. Use one CLI scenario with a real Git remote and a controllable clock. Seed old work, a remote-only item, a stale Forge pin and an unanswered owner question. Make the first notice fail, restart the runner with no `forge next --wait` process, and check the observable recovery or accepted delivery for every seeded item. Reuse the runner fixtures and fake only outside services, including the notifier and hosted pull request operations.
5. Use one expiring Git claim per published work branch, tied to its exact remote commit and claimant. Use Git's compare-and-swap push to arbitrate between runners, recheck the branch after claiming, and renew the claim while the action is live. For branch publication, check the expected branch commit and update the claim in the same atomic push so a stale claimant cannot publish. Stop recovery if the claim expires, is lost or the branch moves outside the claim. Keep the existing exact-head check for agent merges and the Ready state for human merges. Prove with two independent clones and one real Git remote that both reports show the old blocker, only one runner recovers the claimed tip, an expired claim can be picked up, and the dependent part runs only after the required merge. Verify that a teammate leaves the original owner's pending decision with that owner.
6. Ship through the existing setup, adoption, sync and upgrade paths. Update the coordinator guide at its source and sync the tracked copies as directed by the guide delivery part. Explain where a stop appears, who receives the question, when it is sent again, when teammates can recover work and which merges still need a person. Check the installed guide after setup and adoption, and extend the single earlier-to-installed release test with an existing parked item and its observed recovery after upgrade.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RECOVER | Recover routine stops | Save, publish and classify stops. Recover clean branches, refresh their Forge pins and back off after temporary failures. | 1 | `src/forge/runner.py`, `src/forge/stops.py`, `src/forge/runner_recovery.py`, `src/forge/land.py`, `tests/test_runner_recovers_by_itself.py` | Extend the runner CLI recovery test with a legacy park, a clean update, a timed retry and a manual park. | FORGE-CATCHUP-1/READY-FIRST | yes | |
| QUESTIONS | Deliver owner questions | Save the question and its retry time and let the runner deliver it until the original owner answers. | 2 | `src/forge/stops.py`, `src/forge/runner_questions.py`, `tests/test_runner_stops_one_item_and_tells_the_owner.py`, `tests/test_runner_plans_a_story_to_approval.py` | Extend the runner CLI stop-and-notify test with cold-read delivery failure, restart without a waiter and an owner answer. Use the fake clock for affected notice and approval assertions. | RECOVER | yes | |
| QUEUE | List every unfinished item | Use one list and one next action across the runner, next-step report, wait mode and board. | 3 | `src/forge/work_queue.py`, `src/forge/runner.py`, `src/forge/stops.py`, `src/forge/nextstep.py`, `src/forge/board.py`, `tests/test_runner_moves_approved_work_to_merge.py`, `tests/test_runner_keeps_work_moving.py`, `tests/test_runner_wait_for_stop.py` | Replace the CLI old-work skip case. Check that old work, remote work and branches without worktrees stay scheduled and visible in the report, wait mode and board. Update the existing polling-expiry assertions for unfinished work. | QUESTIONS, FORGE-CATCHUP-1/READY-FIRST, FORGE-SETUPAPPROVAL-1/APPROVE | yes | |
| TEAM | Let teammates recover published work | Claim the exact branch tip, recover through the normal checks and resume dependents after merge. | 5 | `src/forge/runner_claim.py`, `src/forge/runner.py`, `src/forge/land.py`, `src/forge/close.py`, `src/forge/close_remote.py`, `src/forge/merge.py`, `tests/test_runner_teammate_recovery.py` | Run a two-clone CLI test with a real remote for a contested claim, expiry, a changed tip, owner routing and dependent work after merge. | QUEUE, FORGE-CATCHUP-1/CATCH-UP | yes | |
| SHIP | Prove recovery and ship the guide | Verify the complete restart scenario and distribute the updated guide with the existing install paths. | 4, 6 | `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_runner_unfinished_work.py`, `tests/test_runner_wait_for_stop.py`, `tests/test_upgrade_to_installed_release.py` | Add the no-waiter restart and setup/adoption CLI checks. Replace the old age-limited guide assertion and extend the installed-release upgrade test with an old parked item and the updated guide. | TEAM, FORGE-CATCHUP-1/CATCH-UP, FORGE-PRTEST-1/SHARED-INPUTS, FORGE-SETUPAPPROVAL-1/APPROVE, FORGE-SOURCES-1/GUIDE | yes | |

New moving parts: a saved stop and retry time in existing Forge state (1 and 2), a shared unfinished-work list computed from Git and Forge records (3), and one expiring Git claim per branch being recovered (5).

## Notes

- RECOVER defines the stop record and the `stops` call on each runner pass. Its CLI test proves that the runner reads a legacy park, publishes the reason and resumes it. QUESTIONS uses that call for due deliveries. QUEUE uses the recorded stop and delivery status for the next action. TEAM reuses the same recovery action after claiming a published branch. Keep raw command output and local file paths out of the published reason.
- The runner, land and age-test changes follow Ready first. The report changes follow Setup approval. The guarded merge follows Catch up. SHIP owns this story's guide changes and upgrade-test edit after the parts already editing those files. Reuse the merged guide delivery path if it changes how the tracked copies are synced.
- Keep each runtime task near 400 changed lines by replacing the duplicate scans and one-shot notice code it supersedes. Keep `close.py`, `nextstep.py` and `board.py` within the repo's 1,200-line limit. Preserve the board's age filter for finished history. Use the existing repository, worker, approval, Slack and test setup interfaces.
