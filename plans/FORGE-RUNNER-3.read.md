---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-01T01:10:37.454939+00:00
seconds: 101.203
read_hash: 000e81e9a4bcf122b1f1d72baf81f65c44b7db8a
round: 2
passed: yes
doc_seen: 000e81e9a4bcf122b1f1d72baf81f65c44b7db8a
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 65452aaccc3397144b2154a855877bfca6a9d34b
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

1. Blocking: Parallel tasks share `STORY = "FORGE-RUNNER-3"` with overlapping `test_1_..test_4_` numbers, failing `test_4_one_test_per_rule`
   Raise: Plan gap
   In `tests/test_rules.py:26-53`, `test_4_one_test_per_rule` enforces that `(STORY, number)` from `test_<n>_<rule>` is unique across all `tests/test_*.py` files for the same story. The plan assigns `test_1_`..`test_3_` (plus a fourth boundary test) in CHECKS (`tests/test_land_recovers_routine_stops.py`), `test_1_`..`test_4_` in RUNNER (`tests/test_runner_recovers_by_itself.py`), and `test_1_`..`test_5_` in LIST (`tests/test_owner_list_reaches_chats.py`) with no `After` links. Each branch passes in isolation and breaks CI as soon as a second part merges. Pin disjoint criterion numbers across the three files (or one test function per Done-when item).
   Case: normal use - parallel tasks of FORGE-RUNNER-3 merge their new test files and collide in `test_4_one_test_per_rule`
   Gain 4, Work 1, Harm 2
   Disposition: keep - fixed in the plan: the builder notes fix disjoint test numbers (CHECKS 1 to 4, RUNNER 5 to 8, LIST 9 to 13) and say the three new files share STORY.

2. Blocking: `land.py` omits `"needs you"` at the fix-round cap, so the background runner retries `forge land` twice more (6 builder rounds instead of 2), and `tests/test_land.py` pins the old 1-round stop
   Raise: Functional
   When `forge land` hits its fix-round cap (`src/forge/land.py:260-263`), it increments `rounds` above 1 and prints `Stopped after ...` without `"needs you"`, causing `src/forge/land.py:303-304` (`if rounds <= 1`) to suppress `Stopped: {item} needs you.`. Under the runner (`FORGE_RUNNER=1`), `src/forge/repo.py:862-863` forces `"kit"`, so `src/forge/worker.py:334-335` never persists `state["land"]["rounds"]`. `src/forge/runner.py:506,515-516` sees `needs_you == False` and calls `schedule_item_retry` (`runner.py:403`) twice more, spawning two fresh `forge land` runs starting at `rounds = 0` — running 6 builder fix rounds instead of stopping at 2 as Done-when 1 promises, while CHECKS's `test_1` only calls `forge land` directly and misses it. In addition, `tests/test_land.py:358-371` (`_blocked_red_blocked_red`) asserts `len(_workers(env)) == 1` and `Stopped after one fix round: ... still has the failing checks.` when checks fail at `rounds == 1` with readable logs, and `tests/test_land.py:341` asserts `Fix round 1 of 1`; CHECKS neither updates `tests/test_land.py` nor pins what round 1 prints.
   Case: normal use - an unfixable red check under the background runner burns 6 builder rounds before reaching the owner
   Gain 4, Work 2, Harm 3
   Disposition: keep - fixed in the plan: the second red round is cut, so `land`'s cap and `tests/test_land.py` stay as they are and the runner's two retries stay the bound. Item 1 now only gives a red check with an unreadable log its one fix round (the real 1 Dec stop) and says `Fix round 1 of 1` is unchanged.

3. Blocking: Cancelled-check second rerun is broken by `land._restart`'s `<= 1` attempt loop and uncoordinated dual retry paths (`checks._rerun_cancelled` vs `land._rerun`)
   Raise: Plan gap
   `src/forge/land.py:527` (`_restart`, called by both `checks._rerun_cancelled` at `src/forge/checks.py:631` and `land._rerun` at `src/forge/land.py:386`) waits with `while (_attempt(top, run) or 0) <= 1:`. When rerunning a cancelled second attempt (attempt 2 to 3), `_attempt` is already 2, so `_restart` returns immediately before GitHub registers attempt 3 and the next poll sees attempt 2 still cancelled. Furthermore, `checks._rerun_cancelled` (`src/forge/checks.py:595-645`) already reruns attempt-1 cancellations (and failed `test group` jobs in the same `run_attempt == 1` branch at `:629`) for both `local` and `ci` repos without touching `.git/forge/reruns`, while `land._rerun` (`src/forge/land.py:358,423`) skips `test_place != "ci"` and rejects `bucket != "fail"` (`gh pr checks` uses `"cancel"`). The plan does not pin one owner for cancelled reruns, so combining both either runs 3 reruns on `ci` (1 in `checks` + 2 in `land`), skips the second rerun on `local` repos, or reruns failed test groups twice; it also omits `tests/test_land.py:347-355,406`, which asserts `not env.gh_calls("run", "rerun")` for `("cancelled", "cancel")`.
   Case: normal use - a second CI attempt is cancelled by GitHub and Forge attempts a second rerun
   Gain 4, Work 2, Harm 3
   Disposition: keep - fixed in the plan: `checks._rerun_cancelled` is the one owner; `land._rerun` and its test_land cases are unchanged; `land._restart` waits for an attempt number higher than the one it started from; `ci` and `local` are tested the same.

4. Blocking: Unpublished-pin wait is unreachable when a repo's `forge.toml` pins an unpublished release because `runner.py:588-590` skips the repo before spawning any child
   Raise: Plan gap
   Done-when 3 promises that when the release a repo pins is not published yet, the runner waits, notifies once, and carries on when published. However, `src/forge/runner.py:587-592` skips any repo whose `forge.toml` pin is not in `(__version__, previous_pin)` before scanning items or spawning any child, and `tests/test_runner_moves_approved_work_to_merge.py:480-493` (`other_pin_skipped`) asserts that an older-pin repo (`v0.0.1`) is skipped with no child spawned. Item 3 only checks child output in the collect step for `no version of symphony-forge==`, so a repo pinning an unpublished release is skipped silently and exits idle, while `test_3` (with a stub land child) passes without hitting `runner.py:588-590`. Pin whether `runner.py:588-590` stops skipping newer pins (while still skipping older pins) or narrow Done-when 3 to mid-run pin switches.
   Case: normal use - a repo's `forge.toml` pins a newly tagged Forge release before it is published to PyPI
   Gain 4, Work 2, Harm 3
   Disposition: keep - fixed in the plan: Done-when 3 and the details narrow the pin wait to a run that fails in the middle on an unpublished release; the runner's skip of a repo with another pin and `other_pin_skipped` stay, and Risks says so.

5. Blocking: Item 2's repair-start hypothesis (`fix start` missing an `at` step) is already false in the code, and both proposed tests already pass on main without reproducing the failure
   Raise: Plan gap
   Item 2 directs the builder to write a failing test for repair start and check whether `fix start` records a step with an `at` time. In `src/forge/task.py:868` -> `_new_checkout` (`src/forge/task.py:323-324`), `fix start` already calls `repo.add_step(..., "start")`, which writes `{"step": "start", "at": now()}` (`src/forge/repo.py:1173-1176`), so `runner._current(cutoff, state)` (`src/forge/runner.py:82-85`) already returns `True` and `runner._loop` (`src/forge/runner.py:665-709`) already spawns `forge land` on the repair fix. Likewise, after a runner restart (`test_2`), a fresh runner with empty `polling` already spawns `forge land <held_item>`, which hits `src/forge/land.py:165-183` before any builder round — returning 0 and re-populating `polling` (`runner.py:482-487`) if open, or merging default and clearing `main_red_fix` (`land.py:170-176`) if merged. (By contrast, one real bug on main is unaddressed: `src/forge/mainred.py:131-138` `ended()` checks `stops.stopped` but not `stops.parked`, leaving held items in `polling` with `deadline: inf` forever if a repair stops via `stops.ended`.) Pin the actual failing scenario before building so RUNNER does not stall trying to fail tests that already pass.
   Case: normal use - builder starts RUNNER and writes `test_1` and `test_2` as specified, finding no failing test on main
   Gain 4, Work 2, Harm 2
   Disposition: keep - fixed in the plan: the repair-start part is cut (the code records a start step), and item 2 keeps only the real defect the reader found, `mainred.ended` ignoring `stops.parked`, with a test that fails on main first; the restart case gets a test only if it fails on main.

6. Blocking: Calling `stops.open_list(top)` (moved from `wait_for_stop`) inside `deny.hook` runs full-repo git scans on every shell command and misses guards for standalone Antigravity and non-git `cwd`
   Raise: Scale
   `src/forge/stops.py:135-144` (`wait_for_stop`) unconditionally calls `story.landed_ref(top)` and `runner._current_parts(top, cutoff)` (`src/forge/runner.py:192-231`: `git worktree list`, `git for-each-ref`, `git ls-tree`, and per-story plan/state reads) even when `runner.json` is empty. `src/forge/deny.py:39-64` runs on `PreToolUse` before every Bash command in Claude Code and Codex and currently runs zero git subprocesses on the normal path. Moving `wait_for_stop`'s block into `open_list(top)` and calling it from `deny.hook` adds a full story/worktree git scan to every shell command on every turn. In addition, `src/forge/antigravity.py:67-83` runs a standalone copy of `deny.py` under `python -I -S` (where `forge` cannot be imported, hitting `if __name__ == "__main__"` at `src/forge/deny.py:44`), and `deny.hook` can run in a non-git `cwd` where an unguarded `repo.root()` exits non-zero and `src/forge/sync.py:96-97` turns it into exit 2 (blocking the command). Pin a fast empty-`runner.json` short-circuit (and avoid `_current_parts` unless an open entry is an unstarted task), plus the `__main__` and non-git `cwd` guards.
   Case: normal use - every shell command in a Claude Code or Codex chat runs `forge hook deny`, and Antigravity workers run standalone `deny-<version>.py` under `python -I -S`
   Gain 4, Work 1, Harm 3
   Disposition: keep - fixed in the plan: `open_list` returns at once with no git call when `runner.json` is empty and does not call `_current_parts`; `hook_line` runs only on the Claude and Codex path inside try/except, is silent for a non-git `cwd`, a worker or a broken file, and the standalone Antigravity `deny.py` never imports it.

7. Blocking: Unreadable-review fallback leaves the target family (among three families), explicit `reviews`/`tools` restrictions, and CI execution of the Autoreview boundary test unpinned
   Raise: Plan gap
   `src/forge/roles.py:98` defines three families (`codex`, `claude`, `antigravity`), and `roles.review_family` (`src/forge/roles.py:101-124`) uses `CODEX_BUILD_REVIEW_EXCEPTION` so Codex builds (as in `forge.toml:4`) are reviewed by `codex`. Item 1 does not pin which family is "the other family" (e.g., `codex` -> `claude` only or also `antigravity`, what happens when `claude` built the change under `workers = "split"`, or when `antigravity` fails twice). It cites `roles.py` lines `:115` and `:134` for `reviews` checks, but `:113-115` only forbids self-review and `:131-134` is in `read_family` (cold reads), leaving unpinned whether an explicit `reviews` setting or a one-tool `tools` setting forbids switching families. Finally, item 1 requires a boundary test checking the Autoreview helper's `invalid body` text, but `.github/workflows/forge.yml:53-106` does not install the external Autoreview helper in CI (and CI has no network); pin how that boundary test runs when the helper is absent.
   Case: normal use - builder implements unreadable-review fallback across three families and runs the boundary test in CI without Autoreview installed
   Gain 4, Work 1, Harm 2
   Disposition: keep - fixed in the plan: the fallback family is pinned (first of codex, claude, antigravity that is not the one just tried or the builder's, installed, allowed by `tools`; never when `reviews` is set explicitly; split builds exclude the builder); the boundary test uses the stub reviewer and does not need the real helper in CI.

8. Blocking: Building `open_list(top)` solely from `runner.json` misses stops created outside the runner, shows already-merged PRs as still needing you in `forge next`, and leaves `forge next` rendering ambiguous
   Raise: Plan gap
   `stops.ended` is called only by `src/forge/runner.py:408,465,474,492,525`, so `runner.json["told"]` omits plan approvals, review limits, worker questions, size stops, and human merges created by direct `forge` commands (or `FORGE_NO_RUNNER`), as well as spec confirmations and client sign-off choices (`src/forge/owner_choices.py:124-168`, which `planrun.py` never processes). Conversely, `src/forge/stops.py:112-121` (`_still_waiting`) checks only local `origin/<default>` without fetching or reading GitHub PRs, whereas `forge next` (`src/forge/nextstep.py:165-184`) reads live merged PRs via `board_facts.prs(top, fresh=True)`; after a human merges a PR on GitHub before `git fetch`, `forge next` will list it in `Needs you (<n>)` right above its own merged line. Item 4 also does not pin whether `forge next` prints only the `Needs you (<n>): <items>` header above `_report`'s existing lines (leaving `forge stop` and failed-`land` stops without their stop next step in the `Needs you` block) or also prints `open_list`'s per-item lines (duplicating `owner_choices.first` blocks).
   Case: normal use - a human merges a PR on GitHub and runs `forge next`, or stops/approvals exist from direct `forge` commands
   Gain 4, Work 2, Harm 2
   Disposition: keep - fixed in the plan: the `forge next` header is cut (it already shows each item). The list is stated to be the runner's recorded stops, Done-when 4 and Risks say so, and the merged-on-GitHub lag is an accepted limit.

## Round 2

9. Not fixed 2: Item 1's replacement ("red check with `failing == []` gets a fix round") still breaks `tests/test_land.py` (`skipped-skipping`) and misreads `worker._failing`, which already gives a fix round for unreadable logs on `fail` checks
   Raise: Plan gap
   In `src/forge/worker.py:579-598`, `_failing(branch)` appends `(check.get("name", "a check"), ...)` for every check with `bucket == "fail"` even when both `gh run view` and `gh api .../logs` fail or the link has no job ID, so a failed check with an unreadable log already returns non-empty `failing` (`[("tests", "")]`) and already gets a fix round in `src/forge/land.py:253`. `failing == []` happens only when `gh pr checks` returns unreadable JSON, or when no check has `bucket == "fail"` (i.e., `cancelled` or `skipped`). Treating `failing == []` (except `cancelled`) as `what = "the failing checks"` gives a fix round to a skipped required check and directly breaks `tests/test_land.py:347-355,406` (`test_2_fix_rounds_stop_after_one[skipped-skipping]`), contradicting line 55 ("`tests/test_land.py` ... stay as they are"). Either cut this bullet (the 1 Dec macOS stop was `cancelled`, already covered by bullet 2) or narrow it explicitly to `gh pr checks` failing while keeping `bucket == "skipping"` stopped.
   Case: normal use - a required check is skipped on a pull request (pinned by `tests/test_land.py:406`), or a builder writes `test_1` for an unreadable log on a `fail` check and finds it already passes on main
   Gain 4, Work 1, Harm 2
   Disposition: keep - fixed in the plan: the owner cut the red-check change (1 Dec 2026)

10. Advisory: Making `mainred.ended` return `True` on `stops.parked(top, fix)` releases held branches prematurely when a repair fix is ready for human merge
    Raise: Functional
    Under `merge = "human"`, when a default-branch repair fix passes review and CI and becomes ready for a person to merge, `src/forge/runner.py:488-492` calls `stops.ended(top, fix, 0, lines)`, which records `fix` in `runner.json["told"]` and makes `stops.parked(top, fix)` return `True`. If `src/forge/mainred.py:131-138` (`ended`) treats any `stops.parked(top, fix)` as ended, held branches are immediately released (`src/forge/land.py:177-180`) to run a builder round against the still-red default branch while the repair fix is simply waiting for the human to merge it. Exclude ready-for-human-merge repairs (e.g., check that the repair's readiness is not `ready` under human merge) before treating `stops.parked` as stopped.
    Gain 3, Work 1, Harm 2
    Disposition: keep - left as is: no one-line fix tells a repair that stopped from one waiting for a human merge, and an early release only lets the held branch build again on the red default branch
