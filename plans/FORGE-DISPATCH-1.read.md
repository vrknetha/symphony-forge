---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-14T03:17:45.336371+00:00
seconds: 59.526
read_hash: b860ed9fc7f35d9262c9f936367a4b16934e467e
round: 2
passed: yes
doc_seen: b860ed9fc7f35d9262c9f936367a4b16934e467e
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 90e20b6ffbc4869c159c4e1445d58056378727a1
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a27276-1387-7bd3-a99a-053b998c27a2
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
read_bar: narrow
---
# Cold read notes

Written by `forge read`. Under every blocking finding, write one disposition line, amend the
doc, then run `forge read <doc>` again until a round has no blocking notes. Notes marked
`Advisory:` are recorded without requiring a disposition or another round:

- `Disposition: cut` when the edit only removes or narrows plan text;
- `Disposition: defer` when the item moved to the spec's Out of scope;
- `Disposition: keep <one-line reason>` otherwise.

If a repair would add a table, column, flow, sign-in or question, defer it or ask the owner.

A finding inside What counts is cut or deferred. Keep one only when it falls outside that boundary
or is factually wrong or not worth the change, and give as the reason the Leave out line, the
missing Raise line, the cited fact that disproves it, why it is not worth the change, or the
human's `Decided:` line.

Only a genuine trade-off goes to the human, as a question with options.

## Round 1

1. Blocking: The CI task leaves the runner’s merge priority able to stop unrelated work.
   Raise: Plan gap
   Case: normal use - A ready pull request needs another round of checks after the default branch advances.
   `src/forge/merge.py:301–335` submits the updated commit and waits. `src/forge/runner.py:899–900,967–976` keeps that item ahead of every unready item until its child exits. `src/forge/land.py:928–931` has a separate equivalent rule. Releasing a local check place alone cannot unblock either queue. Add `runner.py` to CI’s Scope and prove that independent work starts during this wait in both queues while dependency and file conflicts still block.
   Gain 5, Work 2, Harm 3
   Disposition: keep - must prove CI: Add runner.py to CI's Scope, yield merge priority in both land.py and runner.py while a ready pull request waits on remote checks, and prove independent work starts in both queues while dependency, stacking and file conflicts still block.

2. Blocking: The CI task does not define how Forge determines a pool’s capacity.
   Raise: Plan gap
   Case: normal use - One pull request runs tests on a dedicated pool and its review on the regular pool.
   `src/forge/prcheck.py:107–114,157–160,187–193` generates jobs on both destinations. `src/forge/checks.py:398–400` combines their states into one result. `src/forge/git/github.py:95–113` limits GitHub requests, while `src/forge/state/settings.py:67–75` supplies runner labels without capacity counts. The ruling names provider limits but leaves the builder without a rule for measuring them or handling missing job labels. Specify which provider evidence controls each pool and prove that a queued job on one pool cannot hide a running job on another or admit excess work to the full pool.
   Gain 5, Work 2, Harm 3
   Disposition: keep - must prove CI: Identify each pool from GitHub job labels with forge.toml job-name fallback and fail-closed withholding for unlabeled unknown checks, track queued and running per pool, and prove a queued job on one pool neither hides a running job on another nor admits excess work to the full pool.

3. Blocking: Unproven: item 3: Both machines are full and SSH becomes available first.
   Raise: Test
   Case: normal use - A busy SSH host sends a round to the laptop fallback while the laptop is also full.
   `src/forge/box_rounds.py:92–102` turns a busy host into a local choice. `src/forge/worker.py:247–254,315–316` makes that choice before entering the local wait in `src/forge/machine.py:316–356`. Both planned one-full-machine cases can pass while this round remains stuck on the laptop. Add a case that frees only SSH and observes exactly one remote start without another command.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove HOSTS: Include worker.py in HOSTS, re-evaluate eligible SSH hosts while waiting when both laptop and SSH are full, and prove that freeing only SSH triggers exactly one automatic remote start without another command.

4. Blocking: Unproven: item 3: A full disk leaves a partly created task checkout.
   Raise: Plan gap
   Case: normal use - The disk fills while Forge saves the first task record after creating its work folder.
   `src/forge/task.py:279–295` creates the branch and folder before writing and committing the record. `src/forge/runner.py:207–212` ignores a checkout without a matching record. Retrying the original start then encounters the existing branch. A failure injected before checkout creation would miss this. Include `task.py` in the recovery scope and prove that the retry safely finishes this start once without discarding existing work.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove DISK: Split disk recovery into DISK with task.py in Scope, inject ENOSPC after worktree and branch creation during the initial task record save, and prove automatic retry finishes the start once without discarding existing work.

5. Blocking: Unproven: item 2: A failed refresh after a successful scan must prevent automatic starts.
   Raise: Test
   Case: normal use - A fetch brings in a changed assignment, but the subsequent Git record read fails.
   `src/forge/git/transport.py:145–153` can omit a missing blob or raise a read failure. `src/forge/task.py:535–538` warns about a different assignee and still permits a manual start. The successful invalidations in `plans/FORGE-DISPATCH-1.md:34,51` would pass even if the runner reused its previous permission after a failed read. Fail the refresh with a previously eligible part cached and verify that no start occurs until a successful refresh establishes eligibility.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove READS: Cache an eligible part, fetch a changed assignment, fail the Git record refresh, and prove the runner starts nothing until a successful refresh establishes current eligibility.

6. Blocking: Split: PROOF → three-system dispatch and installed-runner restart.
   Raise: Test
   Case: normal use - An existing repository upgrades with a saved queue order and a held part.
   `plans/FORGE-DISPATCH-1.md:44,54` promises a restarted installed runner but requires the upgrade test to run unchanged. `tests/test_upgrade_to_installed_release.py:372–374,395–421` checks queue visibility, the board and close. `tests/test_work_queue.py:120–140` checks setup and queue moves. Neither proves what the upgraded runner starts. Give the upgrade proof its own outcome and extend the existing upgrade journey to observe the saved order and hold after restart.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove UPGRADE: Split PROOF into SYSTEMS (three-system CI) and UPGRADE (installed-runner upgrade proof), and extend tests/test_upgrade_to_installed_release.py to restart the installed runner with a saved queue order and held part and observe what it starts.

7. Advisory: Split: HOSTS → machine capacity and disk recovery.
   Raise: Plan gap
   `plans/FORGE-DISPATCH-1.md:36–40,52` combines destination selection with recovery from failed local writes across repositories. Each has an independent outcome. Machine admission lives in `src/forge/machine.py:265–356`, while disk retry and timeout handling live in `src/forge/runner.py:478–529,1008–1023`. Separate the two changes and order their shared runner edits.
   Gain 3, Work 2, Harm 3

## Round 2

8. Disputed keep 2: The new fallback assigns queued checks to the wrong pool when job labels are missing.
   Raise: Functional
   Case: normal use - A repository uses separate test and regular runners, and GitHub cannot return job labels.
   `plans/FORGE-DISPATCH-1.md:42` assigns `tests` and `test group N of M` to the test runner. `src/forge/prcheck.py:155–160` names the regular runner’s final result job `tests`, and `src/forge/prcheck.py:851–856` sends documentation tests to the regular runner. The fallback can block the free pool while admitting work to the full one. Use the generated workflow’s actual routing and withhold admission when the destination remains ambiguous. Prove both cases without labels.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

9. Advisory: Split: CI → pool admission and releasing merge priority.
   Raise: Plan gap
   `plans/FORGE-DISPATCH-1.md:42–44,58` combines two independently demonstrable outcomes. Pool admission determines whether new checks can start. Releasing merge priority lets unrelated work proceed during existing check waits. The first concerns `src/forge/checks.py:398–400,843–850`. The second changes separate scheduling rules in `src/forge/land.py:928–931` and `src/forge/runner.py:899–900,967–976`. Give each outcome its own task and order their shared edits.
   Gain 3, Work 2, Harm 3
