---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-13T18:46:12.124285+00:00
seconds: 137.783
read_hash: fd8b0172a829456c2b76ea0ed07eeb02639e745b
round: 2
passed: yes
doc_seen: fd8b0172a829456c2b76ea0ed07eeb02639e745b
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 9dc706da95c1b3b9a1179cfce32531e4301b3b92
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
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

1. Blocking: `EVENTS` removes runner polling without a signal path for `install.lock` pauses or advisory lock releases, deadlocking `forge upgrade` and `land --all` waits.
   Disposition: keep Upgrade must wake a sleeping runner explicitly. EVENTS now signals pause and resume and waits directly for held locks to release.
   Raise: Plan gap
   Done-when detail 1 (`plans/FORGE-RUNNER-EVENTS-1.md:35`) replaces the runner tick and periodic pass while keeping install pause and lock releases working, yet `EVENTS`'s Scope (`plans/FORGE-RUNNER-EVENTS-1.md:49`) excludes `src/forge/upgrade.py` and pins only path notifications and child waits in `src/forge/runner_events.py`. In `src/forge/upgrade.py:88-124`, `_install_pause` opens the already-existing `install.lock` with `"ab"` and acquires an advisory lock (`fcntl.flock` / `msvcrt.locking` in `src/forge/state/locks.py:51-67`) without modifying the file or touching `runner.wake`, then `_wait_to_install` spins until the runner writes `"paused": []` to `runner.json` (`src/forge/runner.py:705-711`). Similarly, `src/forge/land.py:750` (`land-all.lock`), `src/forge/round_notes.py:172-177` (`land-<item>.lock`), `src/forge/planrun.py:231` (`plan-<key>.lock`), and `tests/test_runner_keeps_work_moving.py:370-379, 412-436` (`QUEUE_HOLDER`) acquire and release advisory locks on never-deleted zero-byte files without modifying them. Native filesystem observers (`FSEvents`, `inotify`, `ReadDirectoryChangesW`) emit no event on advisory lock acquisition or release, so a sleeping runner never acknowledges `install.lock` (deadlocking `forge upgrade`) and never wakes when `land-all.lock` or `plan-<key>.lock` is released. Add `src/forge/upgrade.py` to `EVENTS`'s Scope to touch `runner.wake` on pause/resume, and pin a blocking lock-release wake path in `runner_events.py` (or file-state signal) for `land-all.lock`, `land-<item>.lock`, and `plan-<key>.lock`.
   Case: normal use - running `forge upgrade` while a background runner is alive, or holding `land-all.lock` while the runner defers close work
   Gain 5, Work 2, Harm 3

2. Blocking: `SLOTS` cannot free a dead or orphaned holder's lane without non-child PID exit watching pinned in `EVENTS`'s `runner_events.py`.
   Disposition: keep An orphan can finish without a queue write. EVENTS now supports unrelated process exits and SLOTS watches the actual holder until it exits.
   Raise: Plan gap
   Done-when detail 2 (`plans/FORGE-RUNNER-EVENTS-1.md:37`) requires that a stopped or dead holder still frees its place without timer polling (`plans/FORGE-RUNNER-EVENTS-1.md:63`), and `SLOTS` tests `tests/test_lanes_tests.py` (`plans/FORGE-RUNNER-EVENTS-1.md:50`). In `tests/test_lanes_tests.py:200-250` (`check_killing_forge_keeps_the_lane_until_the_test_command_ends`), the first `forge test` process is killed with `SIGKILL`/`taskkill /F` while its orphaned test command (`child_pid`) still holds the lane in `agent-runs.json`; a second `forge test` joins and waits, and when `child_pid` exits nothing writes to `agent-runs.json`. Previously `src/forge/machine.py:325-400` polled every 1–2 seconds and pruned dead PIDs in `_queue()` (`src/forge/machine.py:1008-1025`). Because `child_pid` is not a child of the waiting process, `EVENTS`'s path-and-child-only `runner_events.py` interface (`plans/FORGE-RUNNER-EVENTS-1.md:35`) cannot watch it, and `SLOTS`'s Scope (`plans/FORGE-RUNNER-EVENTS-1.md:50`) cannot edit `src/forge/runner_events.py`. Pin non-child PID exit watching (`os.pidfd_open` on Linux, `kqueue` `EVFILT_PROC`/`NOTE_EXIT` on macOS, `WaitForSingleObject` on Windows) in `EVENTS`'s `runner_events.py` interface so `SLOTS` can register active holder PIDs alongside `agent-runs.json`.
   Case: normal use - a Forge process crashes or is killed while its test or agent child holds a lane slot and another command waits in line
   Gain 4, Work 2, Harm 3

3. Blocking: `VM` has no path in Scope to publish a pre-PR blocking worker question or surface a remote human-merge stop in `forge next --wait`.
   Disposition: keep The first round can stop before a pull request exists. VM now shares and clears the question on the task branch and uses current readiness for human merges.
   Raise: Plan gap
   Done-when detail 4 (`plans/FORGE-RUNNER-EVENTS-1.md:40`) has the VM runner start an eligible part of a newly published approved story, publish a blocking question through existing branch or pull request records, and receive the reason and next command in the other clone via `forge next --wait`, while respecting human and agent merge rules. When a newly started part runs its first build round (`src/forge/task.py:295, 318-325` pushes only `task/<KEY>-<PART>` with `status: "started"` and no PR) and the worker ends with `Question:`, `src/forge/worker.py:586-596` saves the question only to local `.git/forge/threads/...` and `.git/forge/events.jsonl` and calls `close.share_wait` (`src/forge/close.py:710-717`), which does nothing because `branch_pr` (`src/forge/close.py:698-707`) returns `None` without an open PR; `src/forge/close.py:207-209` then refuses before creating a PR, and `src/forge/runner_recovery.py:61-75` likewise requires an open PR (and nothing in `src/forge/` reads `<!-- forge:runner-stop ... -->`). In addition, `src/forge/stops.py:550-560` (`_published_parts`) calls `nextstep.person_waits(top, item, state, "started", pr)` with hardcoded `"started"` and maps any non-`review loop` / non-`worker question` wait to `"Resolve the merge conflict."`, so a remote part waiting on `merge = "human"` is never reported as ready to merge (`src/forge/nextstep.py:1045-1048`). `VM`'s Scope (`plans/FORGE-RUNNER-EVENTS-1.md:55`) omits `src/forge/worker.py` and `src/forge/close.py` and does not pin how a pre-PR blocking question is published and cleared on answer.
   Case: normal use - the VM runner starts an approved part whose round-1 builder asks a blocking `Question:` before a PR exists, or finishes a part waiting for human merge
   Gain 5, Work 2, Harm 3

4. Blocking: `forge next --wait` wakes the background runner on return in `src/forge/cli.py`, which is outside both `WAIT` and `VM`'s Scope.
   Disposition: keep The command handler starts the runner on success. WAIT now excludes both wait returns from that handler and tests with the runner enabled.
   Raise: Plan gap
   Done-when detail 6 (`plans/FORGE-RUNNER-EVENTS-1.md:43`) specifies: "Plain `forge next` wakes the runner as it returns. A blocking wait alone cannot start it." However, `src/forge/cli.py:236-265` sets `wake_runner = True` for `args.words == "next"` regardless of `args.wait` and calls `machine.remember(Path.cwd())` and `runner.wake(Path.cwd())` whenever `nextstep.next_step` returns `0` (`src/forge/nextstep.py:153-156` simply returns `stops.wait_for_stop(top)`). Existing `--wait` tests pass `FORGE_NO_RUNNER=1` (`tests/test_runner_wait_for_stop.py:53`), hiding this; in the two-clone VM flow, running `forge next --wait` on the owner's laptop starts a local background runner as soon as the first VM stop or `No work is left.` arrives. Neither `WAIT` (`plans/FORGE-RUNNER-EVENTS-1.md:51`) nor `VM` (`plans/FORGE-RUNNER-EVENTS-1.md:55`) includes `src/forge/cli.py` in Scope (`VM` already waits on `FORGE-NOTES-1/CMD`, the live owner of `src/forge/cli.py`).
   Case: normal use - the owner runs `forge next --wait` on their laptop to receive stops from the VM, and returning `0` launches a runner on the laptop
   Gain 4, Work 1, Harm 3

5. Blocking: `WAIT` omits live `stops.py` owner `FORGE-NOMISS-1/QUESTIONS` from `After`.
   Disposition: keep WAIT now follows QUESTIONS and SHIP. EVENTS follows TEAM so the overlapping queue and recovery edits land first.
   Raise: Plan gap
   `plans/FORGE-RUNNER-EVENTS-1.md:51` gives `WAIT` `Scope: src/forge/stops.py` with `After: EVENTS` only (followed by `MERGES` and `VM` on `src/forge/stops.py`), and `plans/FORGE-RUNNER-EVENTS-1.md:65` audits external overlaps for `checks.py` and `skill.md` while missing `stops.py`. At the current commit, `refs/remotes/origin/task/FORGE-NOMISS-1-QUESTIONS` is an active started task (`plans/FORGE-NOMISS-1.md:48`) whose Scope owns `src/forge/stops.py`, so `task.waits_for` blocks `FORGE-RUNNER-EVENTS-1/WAIT` on `FORGE-NOMISS-1/QUESTIONS` (and `FORGE-NOMISS-1`'s remaining approved parts `QUEUE`, `TEAM`, and `SHIP` also overlap `runner.py`, `stops.py`, `land.py`, `checks.py`, `nextstep.py`, and `skill.md`). Add `FORGE-NOMISS-1/QUESTIONS` to `WAIT`'s `After` cell (and clarify ordering against `FORGE-NOMISS-1`'s remaining parts).
   Case: normal use - starting `FORGE-RUNNER-EVENTS-1/WAIT` while `FORGE-NOMISS-1/QUESTIONS` is open on `src/forge/stops.py`
   Gain 4, Work 1, Harm 2

6. Blocking: `EVENTS` requires running and recording `test_1_runner_wakes_on_either_event` on macOS, Linux, and Windows before dependent parts start, but leaves no CI workflow or cross-OS execution path in Scope.
   Disposition: keep The existing three-system job can run the case. EVENTS now follows INSTALL and updates its pull request filters and test command.
   Raise: Plan gap
   Done-when 1 (`plans/FORGE-RUNNER-EVENTS-1.md:20`), detail 1 (`plans/FORGE-RUNNER-EVENTS-1.md:36`), and `EVENTS`'s Tests cell (`plans/FORGE-RUNNER-EVENTS-1.md:49`) require running `tests/test_runner_events.py::test_1_runner_wakes_on_either_event` on macOS, Linux, and Windows and recording all three results before dependent parts start. In this repository, `.github/workflows/forge.yml` runs only on `ubuntu-24.04` (lines 25, 65, 143, 165, 232); `.github/workflows/forge-next.yml:51-91` is the only workflow with `os: [ubuntu-24.04, macos-latest, windows-latest]`, and its `pull_request.paths` (lines 7–14) and hard-coded test list (lines 68–91) do not trigger on or run `test_runner_events.py`. Because `plans/FORGE-RUNNER-EVENTS-1.md:62` keeps `.github/workflows/forge-next.yml` untouched and `EVENTS` adds no workflow file of its own, a single-host builder executing `EVENTS` has no way to run the Windows (and other non-host) subprocess case before merging. Either add a small dedicated workflow in `EVENTS`'s Scope (or wait for `FORGE-AGY-APPROVAL/INSTALL` to wire `forge-next.yml`), or specify the exact cross-OS execution step the builder or owner runs.
   Case: normal use - an `EVENTS` builder on macOS or Linux opens its PR where CI runs only `ubuntu-24.04` and cannot produce the required Windows and third-OS results
   Gain 4, Work 1, Harm 3

7. Advisory: `src/forge/worker.py` (1,200 lines) and `src/forge/nextstep.py` (1,199 lines) have 0 and 1 lines of headroom under `test_5_forge_stays_small`.
   Raise: Plan gap
   `tests/test_rules.py:75-80` fails any module over 1,200 lines. At the current commit, `src/forge/worker.py` (in `SSH`'s Scope, `plans/FORGE-RUNNER-EVENTS-1.md:52`) is at 1,200 lines (0 headroom), `src/forge/nextstep.py` (in `VM`'s Scope, `plans/FORGE-RUNNER-EVENTS-1.md:55`) is at 1,199 lines (1 line headroom), and `src/forge/machine.py` (edited by both `SLOTS` and `SSH`) is at 1,115 lines (85 lines headroom). Note in the builder guidance that `SSH` should move remote-selection helpers into `src/forge/box_rounds.py` (569 lines) and `VM` should keep new logic out of `src/forge/nextstep.py` (in `src/forge/stops.py` and `src/forge/cli.py`) so neither part trips the 1,200-line gate.
   Gain 2, Work 1, Harm 2

## Round 2

8. Not fixed 3: `VM` directs humans to `forge merge <item>` for a remote Ready pull request, which `merge.py` refuses when `merge = "human"`.
   Raise: Plan gap
   The Round 2 addition in `plans/FORGE-RUNNER-EVENTS-1.md:43` says: "In `stops.py` pass the current head’s `_item_readiness` result to `person_waits`. Verify a human gets `forge merge <item>` once for Ready, never a conflict instruction or a stale Ready notice after a head change." However, `src/forge/merge.py:202-203` refuses `forge merge <item>` whenever `repo.merge_setting(top) != "agent"` (`REFUSALS["disabled"]` at `src/forge/merge.py:27-28`: `forge merge is disabled by merge = "human" in the default branch's forge.toml.`). Forge's existing human-merge notice is `f"{item} is ready; a human merges its pull request: {url}"` with `Next: merge {url}` (`src/forge/runner.py:681-683`; `src/forge/stops.py:542` currently requests `"headRefName,headRefOid,body"` without `url`). Direct a remote Ready human-merge wait to `Next: merge <url>` (fetching `url` in `stops.py:_published_parts`) rather than `forge merge <item>`.
   Case: normal use - a VM finishes a part in a repo with `merge = "human"` and the owner receives the Ready notice via `forge next --wait` on their laptop
   Gain 4, Work 1, Harm 2
   Disposition: keep - must prove all: add a test that proves it

9. Advisory: `VM`'s newly added `src/forge/close.py` Scope overlaps live started task `FORGE-ITEMTIME-1/DEPS`.
   Raise: Plan gap
   Round 2 added `src/forge/close.py` to `VM`'s Scope (`plans/FORGE-RUNNER-EVENTS-1.md:58`). At the current commit, `refs/remotes/origin/task/FORGE-ITEMTIME-1-DEPS` is an active started task whose Scope includes `src/forge/close.py`, and it is not in `VM`'s `After` chain, so `task.waits_for` will block starting `VM` until `FORGE-ITEMTIME-1/DEPS` merges. Add `FORGE-ITEMTIME-1/DEPS` to `VM`'s `After` cell.
   Gain 3, Work 1, Harm 2
