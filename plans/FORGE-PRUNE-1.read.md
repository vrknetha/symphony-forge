---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-07T15:21:13.407922+00:00
seconds: 147.206
read_hash: 74a68c4b3287d9858683f81b2ebea0cce0e04727
round: 2
passed: yes
doc_seen: 74a68c4b3287d9858683f81b2ebea0cce0e04727
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: ac5a1c125d646fd5a353282d34a5900553b06467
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

1. Blocking: Upgrade-only tracked cleanup cannot run on Forge's own repository (`repo = "forge-source"`) or between Forge releases
   Raise: Plan gap
   `Done-when details` 2, `Notes`, and `PRUNE` run rollup generation and tracked deletions only inside `forge sync` in "the verified upgrade worktree" (`fix/upgrade-forge-to-*`), while `Why`, `BASELINE`, and `PRUNE` target Forge's own repository (`forge.toml:3` sets `repo = "forge-source"`).
   `src/forge/upgrade.py:145-146` explicitly refuses `forge upgrade` when `repo.config(top)["repo"] == "forge-source"`, so Forge's own repo never has an upgrade worktree and cannot execute the planned cleanup path to prune its 1,659 `.factory` files or prepare `PRUNE`'s compacted and 2x-grown benchmark fixtures.
   In client repos as well, newly merged fixes and released stories accumulate unpruned until a newer Forge version is upgraded to, leaving `Done when` 2 and 4 unmet between releases.
   Case: normal use - Forge's own repo (`repo = "forge-source"`) and any client repo between Forge releases cannot run the upgrade-only cleanup path.
   Gain 5, Work 2, Harm 3
   Disposition: defer tracked cleanup and its rollup until the owner chooses whether to ship the read improvement first or keep cleanup in this story. The benchmark now uses retained history.

2. Blocking: Trap: Windows line endings and shells: item 2 — `upgrade.py` from the previous release passes all deleted paths on argv and exceeds Windows' 32 KiB command-line limit
   Raise: Functional
   `Notes` and `PRUNE` have the installed release's `forge sync` perform tracked deletions inside the upgrade worktree so upgrades started by the previous installed version pick them up, and `src/forge/upgrade.py` is not in Scope.
   The already-shipped `src/forge/upgrade.py:317-329` collects `changed = close.synced_changes(path)` and passes `*changed` and `*adding` directly on argv to `git ls-files`, `git add`, `git diff`, and `git commit`.
   Deleting 1,056+ `.factory/fixes/*.json` files and archived plans (~50+ KiB of path arguments) exceeds Windows' 32,767-character `CreateProcess` limit (the same trap noted at `src/forge/review.py:172`). Either `sync` must commit the compaction itself via stdin/pathspec files (leaving only small adapter changes for the old `upgrade.py`) or the plan must define how old `upgrade.py` avoids passing all deleted paths on argv.
   Case: normal use - running `forge upgrade` from the previous installed release on Windows in a Forge-sized repository fails when `upgrade.py:320-328` passes >1,000 deleted paths on argv.
   Gain 4, Work 2, Harm 3
   Disposition: cut bulk deletions from the upgrade and sync scope, so the previous release never receives the extra path arguments.

3. Blocking: Deleting `.factory/fixes/*.json` drops `state["known"]` (`known_issues`) from fresh-clone board exports and triggers per-PR network fetches
   Raise: Data loss
   `src/forge/board.py:817-822` feeds landed `state` copies into `known_issues.collect(...)`, which reads `state["known"]` directly from `.factory/fixes/*.json` (`src/forge/known_issues.py:134-149`) to populate `known_issues` without fetching historical PR refs.
   None of `FIX-HISTORY`, `BOARD-HISTORY`, or `PRUNE` preserves `known` findings in the compact fix summary or `.factory/finished.json`, and `src/forge/known_issues.py` is omitted from Scope.
   After `PRUNE` deletes landed fix records, a fresh clone running `forge board --out` (required by `Done-when details` 3) either loses all kept review findings from deleted fixes when offline / against a local remote or runs sequential `git fetch origin refs/pull/<N>/head` calls for every deleted fix (`src/forge/known_issues.py:37,148`).
   Case: normal use - pruning landed fix records drops their saved `known` review findings in fresh clones and offline `forge board --out` exports.
   Gain 4, Work 2, Harm 4
   Disposition: cut landed record deletion. The board keeps its local source of saved review findings, including empty lists, and the plan checks a fresh clone with GitHub unavailable.

4. Blocking: `FAST-NEXT` omits `board.numbers_line` (`board._gather`) and `migration_warnings.py`, leaving a full history scan and false open-branch diffs on every cold `forge next`
   Raise: Scale
   `src/forge/nextstep.py:371-372` calls `board.numbers_line(top, ...)` on every `forge next` (current dates are past `board.CHECK_DATE = "2026-11-15"` at `src/forge/board.py:37`). `src/forge/board.py:829-875` (`_gather`) runs a full `board._copies(top, landed)` scan of `.factory/`, a `board._prs(top)` read, and a `story.completed(top, key, landed)` Git-log loop per story, yet `src/forge/board.py` is not in `FAST-NEXT`'s Scope and `BOARD-HISTORY` does not pin `numbers_line` aggregates (`touches`, `approved`, task start/green cycles) in `.factory/finished-next.json`.
   In addition, `src/forge/nextstep.py:178` (and `src/forge/close.py:105`) calls `migration_warnings.warnings(top)`, where `src/forge/migration_warnings.py:70-86` treats a remote `origin/fix/*` branch as merged solely by checking whether `origin/<default>:.factory/fixes/<slug>.json` exists (`landed_spec not in texts`). Once fix records are deleted, any uncleaned remote fix branch is misclassified as open and diffed on every run; `src/forge/migration_warnings.py` is missing from Scope.
   Case: normal use - every cold `forge next` still runs `board._gather`'s full tree/history scan via `board.numbers_line`, and retained remote fix branches are treated as open in `migration_warnings`.
   Gain 5, Work 2, Harm 3
   Disposition: keep - must prove FAST-NEXT: Cold next prints the same three numbers without the full board history scan. A retained remote fix branch with a confirmed landed record never enters the migration diff.

5. Blocking: Archiving `plans/<KEY>.md` for stories closed by `Forge-story-done:` causes `ideas.rows` and `doctor._story_done` to treat finished stories as open
   Raise: Functional
   Normal agent merges record story completion only in the last task's squash commit trailer (`Forge-story-done:` at `src/forge/merge.py:232`), leaving `.factory/stories/<KEY>/story.json` with `status: "approved"`.
   `src/forge/ideas.py:149-175` checks `landed_state.get("status") == "done"` or parses `blobs.get(f"{ref}:plans/{key}.md", "")` directly without calling `story.completed()`. Removing `plans/<KEY>.md` makes `part_paths` empty while `story.json` still says `"approved"`, so `ideas.rows` (used by `forge next`, `forge hook context`, and `ideas.release_lines` on tag push) misreports archived released stories as open `"approved"` stories.
   `src/forge/doctor.py:203-214` (`_story_done`) likewise reads `story.show(top, landed, f"plans/{name}.md")` directly instead of the archived plan or rollup, preventing `tidy_finished` from removing finished `story/<KEY>` worktrees after archival.
   Case: normal use - archiving the plan of a released story closed by `forge merge` turns it back into an open approved story in `forge next`/ideas and breaks finished story worktree cleanup.
   Gain 4, Work 2, Harm 3
   Disposition: cut removal of released plans from the default tree. The current copies still support the completion checks used by ideas and worktree cleanup.

6. Blocking: Stale checkouts revive retired `forge-start/*` tags via `close._push_ready`, and `close.py` is missing from `PRUNE` and unpinned in `FIX-HISTORY`
   Raise: Plan gap
   `Done-when details` 2 requires retiring local and remote start refs "without reviving them from a stale checkout."
   `src/forge/close.py:882-895` (`_push_ready`) collects `git for-each-ref --format=%(refname) --merged <branch> refs/tags/forge-start/` and pushes every matching local tag to `origin`. Normal fetches (`src/forge/merge.py:64`, `src/forge/worker.py:110`, `src/forge/migration_warnings.py:36`) do not prune tags, so any other clone or stale checkout running `forge close` will silently re-push retired local `forge-start/*` tags back to `origin`.
   `src/forge/close.py` is only in `FIX-HISTORY`'s Scope (before rollup/tag retirement exists), is absent from `PRUNE`'s Scope, and no task pins or tests changing `_push_ready` to stop pushing retired start tags.
   Case: normal use - another clone running `forge close` re-pushes retired local `forge-start/*` tags back to `origin`.
   Gain 4, Work 1, Harm 3
   Disposition: cut local and remote start-tag retirement. Clones running older Forge versions can still publish those refs through close.

7. Blocking: Squash commit compact summary contradicts `test_merge_history_preserves_notes.py` and lacks `_bounded_body` protection
   Raise: Plan gap
   `Why` cites the 13.4 KiB median timing/history JSON in commits and `Done when` 2 / `Done-when details` 2 ask to "keep a compact summary in the merge commit" and "Publish the same facts through the existing pull request body for human merges."
   Today `src/forge/merge.py:220,233,253-254` writes the full PR body (including `<!-- forge:time-record {...} -->`, whose `state` at `src/forge/time_records.py:703-705` omits `why`, `done_when`, `kind`, `branch`, `known`, and review dismissals) as the squash commit body, and `tests/test_merge_history_preserves_notes.py:78-79` (which `FIX-HISTORY` extends) asserts `assert refreshed.rstrip() in committed`.
   In addition, `src/forge/close.py:1043,1094` (`_bounded_body`) protects only `<!-- forge:time-record `, `Forge-story-done:`, and `suffix`, so an unprotected compact summary marker in a large PR body will be truncated. The plan does not state whether `FIX-HISTORY` appends a protected compact fix-metadata trailer alongside `refreshed` or trims `<!-- forge:time-record -->` from the squash commit (which conflicts with `test_merge_history_preserves_notes.py:79`).
   Case: normal use - a builder implementing `FIX-HISTORY` cannot resolve whether to keep or replace `time-record` in the squash commit without breaking `test_merge_history_preserves_notes.py:79` or losing required fix fields under `_bounded_body`.
   Gain 4, Work 1, Harm 2
   Disposition: cut changes to the pull request and squash commit body formats. Retained fix records already hold the evidence the proposed marker would supply.

8. Blocking: Retiring remote/local start tags inside `doctor.tidy_finished` conflicts with cold `forge next` having no prior `.git/forge` cache
   Raise: Plan gap
   `src/forge/nextstep.py:157` calls `doctor.tidy_finished(top)` on every cold `forge next`, and `src/forge/doctor.py:127-145,274-283` currently short-circuits in O(1) when there are no worktrees.
   `Notes` requires processing eligible tag deletions "when finished-work cleanup observes the merged compaction, without making cold `forge next` scan or recheck all previously compacted tags", while `Done-when details` 1 runs every timed cold `forge next` with "no prior Forge cache".
   With no local `.git/forge` marker in a fresh clone or cache-cold benchmark run, the plan does not specify how `tidy_finished` avoids scanning `.factory/finished.json` / `refs/tags/forge-start/*` and contacting `origin` on every cold `forge next` while still retiring remote tags after a merged compaction.
   Case: normal use - a fresh clone or cache-cold `forge next` has no local marker under `.git/forge`, so finished-work cleanup either scans compacted tags on every cold run or skips remote tag retirement.
   Gain 4, Work 1, Harm 2
   Disposition: cut tag retirement from finished-work cleanup. Cold next needs no retirement marker, tag scan or remote cleanup pass.

9. Advisory: Four scoped modules are at or within 9 lines of the enforced 1,200-line ceiling (`tests/test_rules.py:66`)
   Raise: Gate
   `tests/test_rules.py:62-67` (`test_5_forge_stays_small`) fails if any `src/forge/*.py` file exceeds 1,200 lines. Current line counts are `src/forge/task.py` at 1,200 lines (0 headroom, in `FIX-HISTORY`), `src/forge/nextstep.py` at 1,200 lines (0 headroom, in `FAST-NEXT`, which has no new helper module in its Scope), `src/forge/board.py` at 1,198 lines (2 lines headroom, in `BOARD-HISTORY`), and `src/forge/close.py` at 1,191 lines (9 lines headroom, in `FIX-HISTORY`).
   Adding queue-summary reconciliation in `FAST-NEXT` without extracting helpers or placing the logic in `finished_history.py` (pinned by `BOARD-HISTORY`) will trip `test_5_forge_stays_small`.
   Gain 3, Work 1, Harm 2

10. Advisory: Split: BOARD-HISTORY → ARCHIVED-PLANS and BOARD-ROLLUP (and PRUNE → PRUNE-CLEANUP and PRUNE-BENCH)
    Raise: Plan gap
    `BOARD-HISTORY` spans 5 production modules (`finished_history.py`, `board.py`, `board_server.py`, `story.py`, `releases.py`) plus 3 integration test files, combining release-ref plan archival/lookup (`git show`, Plan endpoint, completion checks, `story done` updates) with the entire compact rollup builder/reader and full board parity — well above the plan's own ~400-line part target.
    `PRUNE` similarly combines tracked compaction/tag retirement/guide updates across 6 files + 2 test files with preparing the 2x-grown fixture and running the final 15x2 benchmark verification. Splitting each keeps parts within ~400 lines and isolates functional changes from benchmark verification.
    Gain 3, Work 2, Harm 1

11. Advisory: Cross-machine baseline manifest handoff between `BASELINE` and `PRUNE` is underspecified
    Raise: Plan gap
    `Done-when details` 1 saves the baseline manifest, full `forge board --out` output, and timings "outside the checkout" while asking to link them in the baseline PR "so later parts can use them from another worktree or machine", and `PRUNE` runs `scripts/bench_forge_next.py` "using the baseline manifest."
    A local path outside the checkout is unavailable on another machine, and a full `forge board --out` export on 1,659 `.factory` files exceeds GitHub's 64 KiB PR body cap (`src/forge/close.py:1043`). Clarify whether `scripts/bench_forge_next.py` deterministically regenerates baseline outputs from the pinned commit/ref list recorded in the PR (or where the cross-machine manifest lives).
    Gain 3, Work 1, Harm 1

## Round 2

12. Advisory: `QUEUE-HISTORY` carries an unnecessary `After: FORGE-TESTSETUP-1/TOOLS` link for `tests/test_*.py`
    Raise: Plan gap
    `plans/FORGE-PRUNE-1.md:45,54` adds `After: FORGE-TESTSETUP-1/TOOLS` to `QUEUE-HISTORY` solely "because that part owns `tests/test_*.py` until merge," while `QUEUE-HISTORY` only adds the new file `tests/test_next_finished_history_cost.py` and runs existing tests as written.
    `src/forge/task.py:739-741` (`_overlap`) explicitly exempts any path with a `tests` segment from Scope overlaps, so `tests/test_*.py` does not block `QUEUE-HISTORY` and that cross-story `After` link can be removed to avoid waiting on an unrelated story's task.
    Gain 2, Work 1, Harm 1
