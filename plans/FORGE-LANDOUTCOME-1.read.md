---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-10T08:05:29.806883+00:00
seconds: 251.336
read_hash: 7450fab297480d14ce7ce53bb3cb0110c815f322
round: 2
passed: yes
doc_seen: 7450fab297480d14ce7ce53bb3cb0110c815f322
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 4f57026a05ad8b6baad79d5b0777109782fc57c6
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice:
loop_reason:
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

1. Blocking: `build` and `repair` outcomes from `forge land` contradict how `land.py` and `runner.py` work
   Raise: Plan gap
   `src/forge/land.py:146-310` runs `worker.work()` (`land.py:215, 268`) and `close.close()` (`land.py:225`) in-process in one invocation and exits only after reaching a terminal state. `src/forge/runner.py:314-325, 574-625` only spawns `forge land <item>` (aside from `planrun` and `stops` answer children) and has no handler to run separate worker/close steps or persist `land`'s one-fix-round budget (`land.py:155, 185-188, 260`) across separate non-native child processes. Done-when 1 requires the runner to act on explicit `build`, `repair`, `wait`, `owner choice`, `merged`, and `cleanup` outcomes from `forge land` and prove all six with replaced wording, while `RESULT` also requires preserving direct `forge land` output and exit status. Pin whether `forge land` exits early under `FORGE_RUNNER=1` to hand `build`/`repair` back to `runner.py` (and which command and round counter `runner.py` uses next), or take the simpler shape where `forge land` stays in-process and emits only the terminal outcomes `runner.py` acts on (defining how `cleanup` differs from `merged` for `stops.summary` at `land.py:276-283`).
   Case: normal use - building or repairing any started task or fix through the background runner
   Gain 4, Work 2, Harm 3
   Disposition: cut Limit the result to four terminal outcomes. Land already owns the worker, close and one-fix-round budget. Cleanup of an already merged item does not add to the merge summary.

2. Blocking: REPAIR contradicts `tests/test_fix_requires_product_changes.py` and leaves direct vs runner `forge land` behavior unpinned
   Raise: Plan gap
   Done-when 2 routes empty branches and uncommitted builder edits to the builder ("Prove each repair from the failing command through a builder round and a normal close"), and `REPAIR` has `src/forge/land.py` (not `runner.py`) in Scope. However, `REPAIR`'s Tests cell requires running `tests/test_fix_requires_product_changes.py`, whose `("new", "land", None)` case (`tests/test_fix_requires_product_changes.py:21-56`) runs `forge land tidy-readme` directly on a `working` fix with only Forge record commits and an untracked `unfinished-test.py`, and asserts `done.returncode != 0`, `"The build round did not finish." in done.stderr`, no `pr merge`, and no `review` calls. Meanwhile Done-when 1 says to preserve direct command output and exit status. Routing empty/uncommitted branches to the builder in `forge land` breaks that required test; restricting routing to `FORGE_RUNNER=1` creates an unspecified split between direct and runner `forge land`. Pin whether direct `forge land` changes (and add `tests/test_fix_requires_product_changes.py` to `REPAIR`'s Scope) or keeps refusing outside the runner.
   Case: normal use - running `forge land` on an interrupted fix with only record commits and uncommitted work
   Gain 4, Work 1, Harm 3
   Disposition: cut Limit the new repair paths to the runner’s single-item child so a direct land still refuses the interrupted fix covered by the existing test.

3. Blocking: Post-upgrade merge polling cannot detect the upgrade pull request merge when all remaining work is parked
   Raise: Functional
   Done-when 4 relies on "the wake after installation and the runner's merge polling to see the upgrade reach the default branch, even when all remaining work is parked." Four current behaviors prevent this: `src/forge/runner.py:189-192` (`_local_started`) unconditionally skips `upgrade.made(item, state, release)` worktrees so the upgrade PR never enters `polling`, causing `src/forge/runner.py:858-863` to exit immediately when all other items are parked; when `forge upgrade` installs a release (`src/forge/upgrade.py:304-308`), `pause.close()` wakes the runner before `sync` (`upgrade.py:312`) and `close` (`upgrade.py:336`) open the upgrade PR, and line 307 sets `FORGE_NO_RUNNER=1` so `close` never wakes the runner afterward; when the target release is already installed (`src/forge/upgrade.py:160, 169-171`, the exact setup in `tests/test_upgrade_to_installed_release.py:44-69`), `resume_after_install` never runs and `src/forge/runner.py:688-690` skips the repo while both local and fetched default-branch `forge.toml` still pin the previous release; and `src/forge/upgrade.py` is omitted from `RESUME`'s Scope. Pin how the runner tracks and polls an open `upgrade-forge-to-<__version__>` PR while the default branch still pins the old release, and include `src/forge/upgrade.py` in Scope so `close` wakes the installed runner once the upgrade PR is ready.
   Case: normal use - running `forge upgrade` in an existing repo whose remaining items are parked, then merging the upgrade pull request on GitHub
   Gain 5, Work 2, Harm 3
   Disposition: defer Upgrade wake and pull request polling belong to the existing upgrade-resume story. Make that part a prerequisite and start reclassification after it confirms the fetched release pin.

4. Blocking: Relying on the existing release-pin handoff cannot resume parked old-pin worktrees after an upgrade merges
   Raise: Functional
   Done-when 4 says to "Let worktrees still pinned to the previous release reach the installed release through the normal default-branch and release handoff" and prove that the next runner pass resumes an eligible parked item even with an old checkout. After the upgrade PR merges on GitHub, the unpulled local main checkout (`top / "forge.toml"`) and the parked item's worktree still pin the previous release (`vOld`), while `origin/<default>:forge.toml` pins `__version__` (`vNew`). When `src/forge/runner.py:319-322` spawns `forge land <item>` in `cwd=top`, `src/forge/repo.py:970-1006` (`check_pin`) reads `vOld` from `top / "forge.toml"`, bypasses line 986 because `landed` is already `vNew` (`_older(landed)` is False), bypasses line 995 because the worktree pins `vOld`, and dispatches `forge land <item>` back to `vOld` via `uv tool run`. Inside `vOld`: it lacks `REPAIR`'s new repair paths and writes no `RESULT` file; on a default-branch conflict, `src/forge/close.py:823-825` aborts the merge and refuses before `repo.resume_pin` (`close.py:270`) runs; and on a clean-merging item without `CONFLICTING`/`BEHIND` (empty branch, uncommitted edits, missing Tasks row, local test failure), `src/forge/close.py:760-762` returns without merging `origin/<default>`, so `forge.toml` never updates and `resume_pin` never fires. In addition, `src/forge/doctor.py:280` (`tidy_finished`, outside `RESUME`'s Scope) returns `0` whenever `top / "forge.toml"` does not match `__version__`, blocking cleanup of finished upgrade and resumed worktrees until someone pulls the default branch. Pin the `repo.check_pin` and `doctor.tidy_finished` behavior when `origin/<default>` already pins `__version__`, and add `src/forge/doctor.py` to `RESUME`'s Scope.
   Case: normal use - resuming a parked task or fix worktree after the upgrade pull request merges without pulling the local main checkout
   Gain 5, Work 2, Harm 3
   Disposition: defer Reuse the upgrade-resume story’s installed-release selection for stale checkouts. A change to finished-work cleanup is outside this repair and keeps its current pin rule.

5. Blocking: Trap: 1,200-line module ceiling (`test_5_forge_stays_small`): item 1, 2 — `land.py` and `review.py` have minimal headroom and shared repair eligibility rules have no module home
   Raise: Plan gap
   `tests/test_rules.py:62-67` (`test_5_forge_stays_small`) fails if any module under `src/forge/` exceeds 1,200 lines. Beyond the four files named in Notes (`src/forge/task.py` at 1,200 lines, `src/forge/nextstep.py` at 1,200, `src/forge/repo.py` at 1,194, `src/forge/close.py` at 1,191), `src/forge/land.py` is already 1,131 lines (69 lines remaining) and `src/forge/review.py` is 1,159 lines (41 lines remaining). Both `RESULT` and `REPAIR` add logic to `land.py` (result publishing, refusal mapping, five routine repair routes, missing-Tasks-row verification, and shared repair eligibility checks that `RESUME` must reuse), leaving no room under the ceiling and no pinned module for `RESUME` to import. Name a small helper module in `RESULT` / `REPAIR`'s Scope to own the land outcome record and shared repair eligibility checks.
   Case: normal use - running the required `test_5_forge_stays_small` check before handback in RESULT or REPAIR
   Gain 4, Work 1, Harm 2
   Disposition: cut Restrict edits in land and review to decision calls and reuse of existing evidence. Give the result record and shared eligibility named modules so those files can stay within the line limit.

6. Advisory: Unproven: item 2: routine stops raised during `merge.merge` (`dirty_retest`, `conflict`, `retest_failed`, and combined-CI `red`)
   Raise: Test
   `src/forge/land.py:295-300` wraps `merge.merge(step)` in a separate `try/except` from `close.close(step)` (`land.py:224-270`) and currently catches only `checks.REFUSALS["conflict"]`. When the default branch moves before an agent merge, `src/forge/merge.py` can raise `merge.REFUSALS["dirty_retest"]` (`merge.py:141`), `close.REFUSALS["conflict"]` / `replay_conflict` (`merge.py:143`), `merge.REFUSALS["retest_failed"]` (`merge.py:184`, which does not save failed test output in `state["tests"]` for `worker._fix_round`), or `checks.REFUSALS["red"]` (`merge.py:205`). Tests in `REPAIR` that only trigger the five stops during `close` would pass while `land.py:297-300` still parks merge-stage routine stops as owner stops.
   Gain 3, Work 2, Harm 2

7. Advisory: Split: RESUME → NOTICE + RESUME
   Raise: Plan gap
   `RESUME` combines two distinct user-facing Done-when items (3: immediate builder-question desktop notices with question-identity deduplication and live recheck; 4: post-upgrade legacy stop reclassification, upgrade PR merge polling, old-checkout handoff, and human/agent merge boundaries) plus three guide copies across 11 files in Scope (plus `src/forge/upgrade.py` and `src/forge/doctor.py` from Findings 3 and 4), which suggests more than ~400 changed lines. Done-when 3 (`NOTICE`: `runner.py`, `stops.py`, `owner_choices.py`, `nextstep.py`, and the notice/answer tests) does not depend on `REPAIR` and shares no production files with it (`After: RESULT`), leaving `RESUME` (`After: REPAIR, NOTICE`) to deliver Done-when 4, the upgrade test, and the guide sync.
   Gain 3, Work 1, Harm 2

## Round 2

No findings.
