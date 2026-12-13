# Keep ready work moving when one machine is full

5 parts · Risks: none · New moving parts: none

## What changes for you

- Forge starts eligible work wherever it has capacity and shows which destination is holding up work that has to wait. (Source: owner request, 13 Dec 2026)

Design: none (the existing queue explains waits and the runner retries automatically).

## Why

The runner rebuilds the human-readable next-step report to find startable parts, and a disk-full error can pause the whole scan before unrelated work gets a chance to start.

## Done when

1. **First, make the runner and Forge next use the same structured eligibility results from the work queue, preserving approval, assignment, hold, dependency, and scope checks.**
2. **Read the Git records needed for eligibility in batches and reuse the results across unchanged scans, refreshing them when relevant refs, worktree records, or holds change.**
3. **With laptop capacity exhausted, an eligible SSH round starts automatically, and with SSH VM capacity exhausted, eligible local work starts automatically.**
4. **Each configured cloud box and remote CI destination applies its own capacity limits, so a full destination delays only work that needs it.**
5. **Verify both laptop and SSH capacity cases from macOS, Linux, and Windows, including automatic retry when capacity returns.**
6. **New and existing repos get the same behavior through the normal install and upgrade paths.**

## Risks

Risks: none

## For the builders

### Done-when details

1. The runner reads command lines from `nextstep.startable` after its own scan. The queue checks blockers separately and the report filters by developer and approver. Have `workqueue` return ordered part keys, blockers and who may start each part. Use those results for the queue, next steps and automatic starts. Remove report parsing and duplicate decisions. Keep manual advice distinct from permission to start automatically. Compare commands offered with actual starts under the same identity. Include changed approval or pending reread, assigned and unassigned work, holds, cross-story dependencies, overlapping files and work started elsewhere. Preserve saved order, the automatic seven-day window, stacked work rules and the final task-start checks.

2. Reuse the bulk ref, tree and blob reads in `board._copies` and Git transport. Keep only the latest reusable Git facts per repo in the running process. Compare Git command traces for small and large queues, then two unchanged passes in one runner. Batch record reads so they do not grow by one command per part. The warm pass must skip unchanged bulk reads. Change a ref after fetch, edit a worktree record without committing, remove a worktree and toggle a hold independently. Check the next decision each time, including a newly blocked start. Keep time, live workers, assignment, order and holds fresh. Never authorize a start from a failed refresh.

3. A laptop at its worker, load or memory limit must still send an eligible round to a free SSH host. A busy SSH host must leave local work free to start. Put the blocked item first, identify the waiting destination and reason in the existing queue, release capacity and observe one automatic start. Keep permitted laptop fallback for a busy host. If both are full, reconsider eligible destinations when capacity returns. Preserve locks, stop requests and recovery of rounds already sent.

   A disk error can escape the whole runner pass and all waits share one disk timer. Inject a failed local task start and a child disk error. Verify independent work progresses before space returns, including another repo, and affected work retries without repeating a completed step. A required local fetch, checkout or result write still needs writable storage even for SSH. Name that local blocker and retain the existing retry and timeout policy for affected work only.

4. For boxes, run two configured clones against distinct hosts, then the same host. Saturate one host and prove the other can start while users of the same host respect its own limit. For remote continuous integration (CI), exercise two runner pools with independent limits, including queued and running jobs. A queued check currently retains a local land place. Release unrelated work while respecting each pool's actual limit, GitHub request quotas and required checks for the exact commit. Show which pool is waiting, resume when it frees up and never submit a second copy of pending work. Test both the runner and the shared land queue. A failed check still blocks its merge.

5. Run the same two automatic dispatch cases from item 3 on macOS, Linux and Windows. Use a portable Python stand-in at the SSH boundary and real Forge subprocesses. The existing SSH lane test starts work by hand and inherits a Windows skip because its guest uses shell scripts. Keep its stop coverage. On each OS capture which round started before release and which started once after release, without a second command. Require six passing cases with no skips in the existing three-system workflow.

6. Fresh installs and adoption use the packaged queue and runner. Existing repos get them on normal upgrade and runner restart with settings, order and holds intact. Exercise ordinary behavior on fresh repos. Run the existing earlier-to-installed upgrade and sync test and check the installed runner uses the same queue after restart. No record conversion, new setting, generated client file or manual setup step is needed.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| QUEUE | Share start decisions | The runner starts eligible parts in queue order using the same decisions as Forge next. | 1 | `src/forge/workqueue.py`, `src/forge/nextstep.py`, `src/forge/runner.py`, `tests/test_work_queue.py`, `tests/test_runner_starts_parts_for_the_approver.py` | Extend the saved-order restart case with mixed blockers and compare next output. Run the approver and assignment cases. | | yes | |
| READS | Reuse unchanged queue records | Repeated scans skip unchanged Git records and act on changes on the next pass. | 2 | `src/forge/board.py`, `src/forge/board_facts.py`, `src/forge/git/transport.py`, `src/forge/git/item_records.py`, `src/forge/workqueue.py`, `tests/test_next_reuses_command_work.py` | Extend the command-count fixture with a live runner, warm scan and independent invalidations. | QUEUE | no | |
| HOSTS | Keep free machines working | Local and SSH rounds continue when another machine fills up. The queue names the wait and Forge retries automatically. | 3, 4 | `src/forge/runner.py`, `src/forge/machine.py`, `src/forge/box_rounds.py`, `src/forge/box_ssh_rounds.py`, `src/forge/workqueue.py`, `tests/test_runner_recovers_by_itself.py`, `tests/test_ssh_round_lanes.py`, `tests/test_dispatch.py` | Extend the full-disk recovery and SSH lane cases. Add both automatic capacity directions and recovery in test_dispatch.py. | READS | yes | |
| CI | Isolate remote check waits | A full CI pool delays only its jobs and the queue names that pool until checks resume. | 4 | `src/forge/checks.py`, `src/forge/git/github.py`, `src/forge/land.py`, `src/forge/workqueue.py`, `tests/test_land_releases_check_wait_slots.py`, `tests/test_check_wait_slot_handoffs.py`, `tests/test_ci_waits_for_busy_runners.py` | Extend the saturated land and runner cases with two pools and a queued-to-running handoff. Run quota handoff checks. | HOSTS, FORGE-CIONLY-1/SCREENS-REVIEW | yes | |
| PROOF | Verify installed dispatch on all three systems | Both capacity cases pass on each system. New and upgraded repos use the same dispatch rules. | 5, 6 | `.github/workflows/forge-next.yml`, `tests/test_dispatch.py`, `tests/test_work_queue.py` | Select both test_dispatch.py cases on all three systems for the pull request. Run test_4_setup_ships_the_work_queue and tests/test_upgrade_to_installed_release.py unchanged. | CI, FORGE-AGY-APPROVAL/INSTALL | no | |

New moving parts: none

## Notes

- Ruling: Extend the work queue and existing retry loop - a second scheduler or persistent cache would duplicate state. QUEUE owns the shared eligibility result and passes queue history through it. Its restart test crosses both consumers. READS changes how that history is loaded. HOSTS defines the shared destination and wait reason on queue entries and proves their display before CI uses them. Move decisions out of nextstep.py as they move into the queue. It already has 1,199 lines.
- Ruling: Use the destinations Forge already supports - each clone can select an SSH box, including one hosted in the cloud. CI uses configured runner labels and provider limits. Keep routing, trust and fallback rules. This story neither provisions machines nor enables unfinished cloud services.
- Ruling: Keep the three-system workflow edit in PROOF after the approval installation work - its current pull request filters and test list omit dispatch. CI waits for the active checks edit. No coordinator command, guide, option or upgrade record changes.
- Estimated hand-edited production files and changed production lines are QUEUE 3 (300), READS 5 (250), HOSTS 5 (380), CI 4 (250) and PROOF 1 (25). Share the existing fake clock, Git trace and check fixtures. HOSTS owns one parameterized dispatch test that PROOF reuses. Each part should stay below 250 new test lines.
