---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-09T20:31:17.603179+00:00
seconds: 173.341
read_hash: b5f17cb0d176aa87da0b9e1020bb63e2f462b324
round: 2
passed: yes
doc_seen: b5f17cb0d176aa87da0b9e1020bb63e2f462b324
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 23ba41db5b55ea31741be05050305089a6169b0e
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

1. Blocking: The question-delivery contract references a non-existent Slack interface, conflicts with the Windows no-op notifier, and omits reminder timing and idle-exit rules.
   Raise: Plan gap
   `plans/FORGE-NOMISS-1.md:59` tells builders to "Use the existing repository, worker, approval, Slack and test setup interfaces", but no Slack module exists in `src/forge/` (`FORGE-SLACK-1` is an unmerged branch and is not in any `After` cell). The only existing notifier is `stops._notify` (`src/forge/stops.py:504-520`), which returns `None`, ignores exit codes and `OSError`, and is an intentional no-op on Windows (`if os.name == "nt": return`), asserted by `@pytest.mark.platform` tests (`tests/test_runner_stops_one_item_and_tells_the_owner.py:6, 74-75, 143-144`; `tests/test_runner_plans_a_story_to_approval.py:372-373, 473-474`). Leaving an unavailable notifier as scheduled wake work (`plans/FORGE-NOMISS-1.md:37-38`) prevents the runner from exiting on Windows and headless Linux without `notify-send`, breaking those platform tests' `_runner_exited` assertions (`tests/test_runner_stops_one_item_and_tells_the_owner.py:88, 137`; `tests/test_runner_plans_a_story_to_approval.py:348, 464`). Done-when 2 also omits the reminder schedule and whether an already-delivered unanswered question keeps `src/forge/runner.py:871-876` alive or lets it exit until the next wake.
   Case: normal use - the runner delivers an owner question on Windows or headless Linux, or finishes a pass with an unanswered question
   Gain 5, Work 2, Harm 3
   Disposition: keep The desktop notifier's exit status determines delivery, with retry, reminder and idle rules for each outcome.

2. Blocking: Publishing stops and delivery status as commits on the item's branch breaks ready receipts, unbuilt tasks, conflicted/dirty worktrees, and CI.
   Raise: Plan gap
   `plans/FORGE-NOMISS-1.md:7, 36-37` record stops, questions, and delivery status in the existing item state and publish them through the branch's normal push path. Advancing `HEAD` on a ready branch invalidates the exact-SHA ready receipt required by `src/forge/merge.py:199-200, 209-210` (`REFUSALS["changed"]`) and `src/forge/nextstep.py:877-888`, and re-triggers pull-request CI (`src/forge/prcheck.py:48-49`) when the stop is recorded and again when delivery status changes. On an unbuilt story task, committing a stop record makes `head != start`, so `src/forge/land.py:248-253` (`status == "started" and head == start`) skips `worker.work` on resume and runs `close.close`, which refuses with `"The branch holds no work."` (`src/forge/close.py:328-334`). On a worktree stopped by a merge conflict or dirty checkout—stops Done-when 1 explicitly keeps visible and publishes—`repo.commit_state` (`src/forge/repo.py:1105-1116`) runs `git add -- <paths>` and `git commit -- <paths>`, which Git rejects during an unresolved merge (`MERGE_HEAD`). Pin a publication mechanism and branch-commit guard that does not break ready heads, unbuilt tasks, or conflicted/dirty worktrees.
   Case: normal use - a ready human-merge pull request, an unbuilt task, or a conflicted/dirty worktree stops and Forge publishes the stop
   Gain 5, Work 3, Harm 3
   Disposition: defer Sharing before a Forge pull request exists needs a separate publication path. The existing pull request record preserves the branch tip and Ready receipt.

3. Blocking: Shared stop-record fields, the per-pass `stops` runner contract, and question-closing paths are unpinned across `RECOVER`, `QUESTIONS`, `QUEUE`, and `TEAM`, and risk colliding with `state["stop"]`.
   Raise: Plan gap
   `plans/FORGE-NOMISS-1.md:57` says `RECOVER` defines the stop record and per-pass `stops` call for `QUESTIONS`, `QUEUE`, and `TEAM`, but pins no field names, local-vs-committed split, function signature, or return value. Existing item state already reserves `state["stop"]` for review-loop, stuck-worker, and fix-size stops (`src/forge/owner_choices.py:54, 79`; `src/forge/close.py:595-606, 651`; `src/forge/nextstep.py:1015-1022, 1065-1073`; `src/forge/land.py:209, 644`); reusing `state["stop"]` for routine stops makes `close.check_stop` refuse them as review-loop/stuck stops. `QUESTIONS` (`plans/FORGE-NOMISS-1.md:48`) omits `src/forge/runner.py` from Scope, yet `src/forge/runner.py:575, 871-876` puts stopped plans in `quiet` and exits idle unless `running`, `polling`, `retries`, `repo_retries`, `pass_needed`, or `pending_repos` is non-empty, so `RECOVER` must pin how the per-pass `stops` call reports next due retry/delivery wake times to `runner.py`. `QUESTIONS` also omits `src/forge/approval.py` (which never calls `stops.lift` at `src/forge/approval.py:236-263`) and `src/forge/planrun.py` (`src/forge/planrun.py:104-109` owner replies), leaving unpinned whether answers clear published questions eagerly or on the next runner pass.
   Case: normal use - builders implement RECOVER, QUESTIONS, QUEUE, and TEAM in sequence and an owner approves a plan or answers a question
   Gain 4, Work 2, Harm 3
   Disposition: keep The runner record holds the current stop and wake time, and the next runner pass checks the existing answer records.

4. Blocking: Local started branches without worktrees cannot be landed because `src/forge/task.py` is outside every task's Scope, and `forge next --wait` cannot call `gh`.
   Raise: Plan gap
   Done-when 3 (`plans/FORGE-NOMISS-1.md:38`) requires the shared list to include local started branches without a worktree and keep every unfinished item under a running action, scheduled action, or delivered question, shared across the runner, `forge next`, `forge next --wait`, and `board`. `land.land` (`src/forge/land.py:187`) calls `close._worktree` (`src/forge/close.py:690`) -> `task.pick_up` (`src/forge/task.py:278-314`), which inspects only existing worktrees and `origin/<branch>`, returning `None` (`REFUSALS["not_started"]`, `src/forge/close.py:28, 692`) for an unpushed local branch without a worktree; `src/forge/task.py` is not in Scope of any task (`plans/FORGE-NOMISS-1.md:47-51`), and `board._copies` (`src/forge/board.py:953`) also omits `refs/heads/fix/` and `refs/heads/forge/` without worktrees. In addition, `stops.wait_for_stop` (`src/forge/stops.py:392-394`) must stay offline without calling `gh` (`tests/test_runner_wait_for_stop.py:42-43, 63` fails if `gh` is invoked), so `QUEUE` must pin an offline/cached read mode on `work_queue.py` for `forge next --wait` and update the 8-day old-work exit check in `tests/test_runner_wait_for_stop.py:164-169`.
   Case: normal use - a local started branch has no worktree, or `forge next --wait` polls while GitHub is offline
   Gain 4, Work 2, Harm 3
   Disposition: keep Local-only branches use worktree pickup, and wait mode reads cached pull requests and local facts offline.

5. Blocking: `TEAM`'s expiring Git claim ref format, TTL/renewal rules, owner identity matching, and non-reconciling atomic push path are unpinned.
   Raise: Plan gap
   Done-when 5 (`plans/FORGE-NOMISS-1.md:40`) requires one expiring Git claim per published branch tied to its exact remote commit and claimant, updated atomically with branch publication, aborting recovery if the branch moves outside the claim, while leaving owner decisions with the original owner. The plan leaves unpinned: (a) the Git ref namespace, object type, TTL, and renewal interval (default `git fetch origin` does not fetch custom `refs/forge/*` refs, and `src/forge/githooks.py:246-252` treats refs outside `WORK_BRANCH_REFS` and `refs/tags/forge-` as non-work refs); (b) how "original owner" and the local runner's person are resolved and matched across `task.github_login` (`src/forge/task.py:386-393`, which calls `gh api user`), Git author identity (`src/forge/board.py:1112-1125`), and plan `Owner:`/`Developer` (`src/forge/task.py:396-402`). Further, `close._push_ready` (`src/forge/close.py:896-904`) pushes without `--force-with-lease=refs/heads/{branch}:<claimed>` and, on a non-fast-forward rejection when `not reviewed`, calls `reconcile(top, branch)` (`src/forge/close_remote.py:102-129`) to merge remote commits instead of aborting, while `checks.push_after_checks` (`src/forge/checks.py:78-94`) wraps `_push_ready` and is outside `TEAM`'s Scope.
   Case: normal use - two clones race to recover a published branch or a teammate pushes during recovery
   Gain 4, Work 2, Harm 3
   Disposition: keep The claim protects the exact branch tip on every recovery push, and the recorded recipient retains the decision.

6. Blocking: Removing polling expiry for unfinished human-merge pull requests leaves the runner's exit/wake rule contradictory with existing tests.
   Raise: Plan gap
   Done-when 3 (`plans/FORGE-NOMISS-1.md:38`) requires every open pull request to keep polling while a wake condition remains, and `QUEUE`'s Tests cell (`plans/FORGE-NOMISS-1.md:49`) says to "Update the existing polling-expiry assertions for unfinished work." Today `src/forge/runner.py:25, 591, 658, 871-876` drops human-merge polling after `_POLL_MAX_AGE = 86400.0` (24 hours) so the runner can exit cleanly, and both `tests/test_runner_moves_approved_work_to_merge.py:750-774` (`human_merge_stops_after_24h`) and `tests/test_runner_keeps_work_moving.py:219-236` (`merge_deadline`) wait for `_runner_exited(tmp_path)` without merging the pull request. The plan does not state whether an open ready human-merge pull request keeps the runner process alive indefinitely (issuing GitHub reads every `_POLL_CAP = 1800s` forever) or transitions to a passive delivered-question state that lets the runner exit until woken.
   Case: normal use - a repo using `merge = "human"` has an open ready pull request waiting for a human to merge
   Gain 4, Work 2, Harm 2
   Disposition: keep Polling continues at its existing pace after 24 hours so a late merge still unblocks dependent work.

7. Advisory: Pin refresh in `RECOVER` does not account for `close._merge_default` skipping clean non-`BEHIND` branches or distinguish a stale work-branch pin from a repo pinned to another release.
   Raise: Plan gap
   `plans/FORGE-NOMISS-1.md:36, 39` tells `RECOVER` to "use the existing clean merge and pin refresh paths before dispatching on a stale release" without `src/forge/close.py` in Scope. `close._merge_default` (`src/forge/close.py:761-763`) skips merging `origin/<default>` when `trial.returncode == 0` and `(pr or {}).get("mergeStateStatus") != "BEHIND"`, after which `close._synced` (`src/forge/close.py:833-839`) refuses the stale work-branch pin unless the caller explicitly forces the behind merge (as `src/forge/land.py:217` does). Meanwhile, `src/forge/runner.py:696-698` skips the entire repo when local `top/forge.toml` differs from `(__version__, previous_pin)`, covered by `tests/test_runner_moves_approved_work_to_merge.py:619-632` (`other_pin_skipped`); clarify that `RECOVER` refreshes work branches whose pin lags `origin/<default>` while keeping other-pin repos skipped.
   Gain 3, Work 1, Harm 2

## Round 2

8. Disputed keep 5: Pointing `refs/forge-recovery/<work-branch>` to a Git blob passes against a local bare remote but is rejected by GitHub.
   Raise: Plan gap
   `plans/FORGE-NOMISS-1.md:40` now pins the recovery claim ref `refs/forge-recovery/<work-branch>` as "pointing to a Git blob with the expected branch commit, a unique runner token and a UTC expiry." Local bare Git accepts pushing a blob-valued custom ref (so the two-clone test in `tests/test_runner_teammate_recovery.py` will pass), but GitHub's server-side ref validation rejects custom refs pointing directly to loose blobs (`fatal error in commit_refs_rules`) and expects commit objects. Wrapping the claim JSON in a parentless commit via `git commit-tree` against `review.EMPTY_TREE` (`src/forge/review.py:50`, using the same `commit-tree` pattern already in `src/forge/close_remote.py:36-38` and `src/forge/githooks.py:319-320`) keeps the same `--force-with-lease` compare-and-swap push while working on both local bare remotes and GitHub.
   Case: normal use - two teammates run Forge against a GitHub repository and a runner tries to acquire, renew, or advance a recovery claim
   Gain 4, Work 1, Harm 3
   Disposition: keep - must prove all: add a test that proves it

9. Advisory: `stops.maintain(top, now)` returns UTC epoch seconds while `runner.py` schedules on `time.monotonic()` and `fake_clock` does not advance wall-clock time.
   Raise: Plan gap
   `plans/FORGE-NOMISS-1.md:57` specifies that `stops.maintain(top, now)` returns the earliest active retry time as UTC epoch seconds for `src/forge/runner.py` to schedule its next pass and idle exit, whereas `src/forge/runner.py:524, 673-680` runs on `time.monotonic()` and `tests/conftest.py:587-620` (`fake_clock`) patches only `time.sleep` and `time.monotonic` (not `time.time()` or `datetime.now()`). Mixing monotonic and epoch clocks in `runner.py` breaks wait calculations, and the fake-clock retry/expiry tests in `plans/FORGE-NOMISS-1.md:39, 48` will not advance `time.time()` across simulated sleeps unless `runner.py` converts between a monotonic-derived wall clock and monotonic deadlines (or `fake_clock` also advances `time.time()`).
   Gain 3, Work 1, Harm 2
