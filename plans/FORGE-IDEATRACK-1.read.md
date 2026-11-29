---
reader: antigravity (gemini-4-neon)
read_at: 2026-11-29T12:33:47.531741+00:00
seconds: 57.256
read_hash: 768702434c1d075428be31c2011041b2e3e86d3c
round: 2
passed: yes
doc_seen: 768702434c1d075428be31c2011041b2e3e86d3c
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 7af47ac1556b848140e2d0223cc22b6ecd1fff25
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice:
loop_reason:
---
# Cold read notes

Written by `forge read`. Under every blocking finding, write one disposition line, amend the
doc, then run `forge read <doc>` again until a round has no blocking notes. Notes marked
`Advisory:` are recorded without requiring a disposition or another round:

- `Disposition: cut` when the doc was edited to remove it;
- `Disposition: defer` when the item moved to the spec's Out of scope;
- `Disposition: keep <one-line reason>` otherwise.

A finding inside What counts is cut or deferred. Keep one only when it falls outside that boundary
or is factually wrong or not worth the change, and give as the reason the Leave out line, the
missing Raise line, the cited fact that disproves it, why it is not worth the change, or the
human's `Decided:` line.

Only a genuine trade-off goes to the human, as a question with options.

## Round 1

1. Blocking: Answering a discovery question leaves the old waiting line open once another fix or story carries or merges it.
   Raise: Plan gap
   In `src/forge/intake.py:234-250`, the carry loop copies `plans/ideas.md` lines from the main checkout into the next fix or story branch and resets the main checkout's file back to the default branch. If any other fix or story starts before the owner answers a discovery question, the waiting line is no longer in the main checkout's file, so Item 1's rewrite ("in the main checkout's file and before the carry loop") finds nothing to rewrite. Even after that carrying branch merges and the default branch is pulled, `src/forge/intake.py:238-245` only appends lines absent from `existing` (`line not in existing.splitlines()`) and never replaces the old waiting line on the new branch; because Item 1's `ideas.rows` joins lines from the default branch and unmerged branches by exact text, the original `Waiting for an answer:` line remains open even after the replacement ships (Done-when 1).
   Case: normal use - asking a discovery question, starting another fix or story before answering it, then answering the question.
   Gain 4, Work 2, Harm 2
   Disposition: keep - fixed in the plan: `forge start` deletes nothing and no longer rewrites a waiting line. A successful answer appends `Answered: <idea>` to the main checkout's file before the carry loop, and the list closes any waiting line (default branch or another carrying branch) that has such a line. Item 1 and `test_1_...` cover the start-another-fix-first case.

2. Blocking: Reading stories only from `story/*` refs and `Forge-story-done` trailers misclassifies default `merge = "human"` stories, pre-trailer done stories, and branch-cleaned partly-merged stories.
   Raise: Plan gap
   `src/forge/repo.py:574` defaults `merge = "human"`, and only `forge merge` writes a `Forge-story-done:` trailer (`src/forge/merge.py:204`); human merges on GitHub and `forge story done` (`src/forge/story.py:461-479`) never write one. Pre-trailer finished stories in this repo (`.factory/stories/FORGE-STEER-1/story.json:19`, `.factory/stories/FORGE-MERGE-1/story.json:19`, `.factory/stories/FORGE-LAND-1/story.json:19`) also store `"status": "done"` only in `story.json` on `origin/main`. Item 3 tells `ideas.py` to read story records only from `story/*` refs plus the `Forge-story-done` log (unlike `src/forge/nextstep.py:582-584` and `src/forge/machine.py:151-157`, which also read `.factory/stories/*/story.json` from `origin/<default>` in O(1) git calls via `ls-tree` + `blob_texts`), so any finished or partly-merged story whose `story/*` ref is gone and which lacks a `Forge-story-done:` trailer is missed and reported by Item 1(d) as "on the roadmap, not started". Item 1(d) also calls `repo.roadmap(top)` (`src/forge/repo.py:1087-1089`), which reads the working tree on disk instead of `origin/<default>:plans/roadmap.json` (or `tagged:plans/roadmap.json` in Item 5), so an old checkout or worktree gives a different answer.
   Case: normal use - any repo using default `merge = "human"`, any upgraded repo with pre-trailer done stories, or any repo where a story branch was deleted after parts merged.
   Gain 4, Work 2, Harm 2
   Disposition: keep - fixed in the plan: finished stories are read as `machine._unblocks` does (one ls-tree and one blob batch on `origin/<default>`; done by record or by every plan task merged), with no trailer, so human merges, older stories and deleted branches classify correctly. The roadmap is read from `origin/<default>:plans/roadmap.json`, and `tagged:plans/roadmap.json` at release. Item 2 and `test_2_...` use a human-merge repo.

3. Blocking: Tag-only open fixes have no working start, hold or drop command, and promoted fixes stay open forever.
   Raise: Plan gap
   Item 1(c) includes `refs/tags/forge-start/fix/*` whose branch is gone as open fixes (including the six audit fixes), and Done-when 3 requires `forge next` to give a working start, hold and drop command for each stale item. Both `task.fix_drop` (`src/forge/task.py:1033-1041`) and `land` / `task.pick_up` (`src/forge/land.py:101-108`, `src/forge/task.py:278-314`) read only `fix/<name>` and `origin/fix/<name>` and refuse with `Fix <name> has not started.` when both branches are gone; neither `src/forge/task.py` nor `src/forge/land.py` is in Scope, leaving no working command to start, hold or drop a tag-only fix. Separately, `story._promote` (`src/forge/story.py:1102-1113`) leaves `origin/fix/<slug>` and `refs/tags/forge-start/fix/<slug>` with `"status": "started"` and never merges `.factory/fixes/<slug>.json`. Unlike `src/forge/nextstep.py:282,319,343` and `src/forge/board.py:271-274`, Item 1(c) does not exclude fixes named in task `from_fix` fields, so every promoted fix stays permanently open and stale.
   Case: normal use - acting on a tag-only fix surfaced in `forge next`, or promoting any fix to a story with `forge story new --from-fix`.
   Gain 4, Work 2, Harm 2
   Disposition: keep - fixed in the plan: open fixes are only local `fix/*` branches (the runner's rule), so tag-only fixes are not listed and promoted fixes, which lose their local branch in `story._promote`, never show. The six lost fixes leave the list and the cleanup says no command can act on them. This is an accepted limit.

4. Blocking: `drop.rest` state contradicts itself between Item 1 and Item 2, and `intake.story_drop` leaves `drop.later` set when retiring the rest of a held story.
   Raise: Plan gap
   Item 1(b) states "a plain drop and a `drop.rest` story are not open" and "Shipped, dropped and retired-rest are not open", whereas Item 2 states "A story is merged only when every part of its plan is merged or retired with `--rest`" and "A story retired with `--rest` counts as shipped once its merged parts are in a tag" (making it "merged and waiting for a release", an open state, until tagged, and shipping in Item 5). A builder cannot satisfy both rules for a story retired with `--rest` before its merged parts are tagged. Also, `src/forge/intake.py:259,316,329-331` copies the existing `drop` dict when `previous == "dropped"` and never clears `drop["later"]`, nor does it refuse `--rest` with `--later`/`--undo` or `--rest` when every part is already merged (whose `story.json` remains `status: "approved"` after a `Forge-story-done:` merge); retiring the rest of a held story leaves `drop["later"] = True` and keeps it listed as held.
   Case: normal use - retiring the rest of a partly merged story before the next release tag, or retiring the rest of a story currently held with `--later`.
   Gain 4, Work 1, Harm 2
   Disposition: cut - the `--rest` option and the `drop.rest` field are removed from the plan, so the contradiction and the leftover `drop.later` cannot happen. A story with a merged part is held (`--later`, which already works), and its drop line says so.

5. Blocking: The `plans/ideas.md` folding rule contradicts held fixes and shipped answered items.
   Raise: Plan gap
   Item 1 says any `plans/ideas.md` line that starts with a story key or names a fix "folds into that item's row, so the line is the link and leaves the open list only when the item ships." Item 3 holds a fix by running `forge fix drop <fix> --because "The owner wants it later"` (marking it `status: "dropped"`, excluded from open fixes by Item 1(c)) and writing `Do this later: ... (kept on fix <fix>)` to `plans/ideas.md` (matching `plans/ideas.md:2`), and Item 2 keeps a follow-up line for already-shipped `FORGE-AFFECTED-1` on `plans/ideas.md`. If folding hides lines whenever the named item is not open, every held fix and the `FORGE-AFFECTED-1` line vanish from the open list; if folding applies only to open items, an `(answered; now <fix>)` line reappears on the open list as soon as `<fix>` ships or is dropped. Neither rule is pinned or tested in `test_1_...`.
   Case: normal use - holding a fix with Item 3's two-step command, or shipping a fix started from an answered discovery question.
   Gain 4, Work 1, Harm 2
   Disposition: keep - fixed in the plan: the only folding left is one narrow rule (a key-led line is hidden while that story has its own open row; otherwise it shows). Held fix lines and the AFFECTED-1 line are ordinary lines, and answered discovery lines close by an `Answered:` line, not by a link. `test_1_...` pins each case.

6. Blocking: Unproven: item 5: pushing a locally created release tag causes `release_lines` to select `tag` itself as the previous tag.
   Raise: Test
   In normal use (`git tag vX.Y.Z && git push origin vX.Y.Z`), `refs/tags/<tag>` already exists locally at commit `tagged` when `src/forge/githooks.py:193-208` runs `pre_push`. Item 5 does not specify excluding `tag` (and tags outside `tagged`'s ancestry) when finding the previous `releases.VERSION` tag; reusing Item 2's newest-tag lookup picks `tag` itself and prints an empty `Ships in <tag>:` section. Item 5 models `test_5_...` on `tests/test_release_notes.py:32-38`, which feeds `refs/tags/v9.9.9 <sha> ...` to `forge hook pre-push` without first creating the local tag with `git tag`, so the test passes while real tag pushes fail to list shipping items.
   Case: normal use - creating a version tag locally with `git tag` and pushing it with `git push origin <tag>`.
   Gain 4, Work 1, Harm 2
   Disposition: keep - fixed in the plan: the previous release is the newest version tag that is an ancestor of `tagged` and is not the pushed tag (`git tag --merged <tagged>`, skipping `tag`). `test_5_...` creates the tag with `git tag` first and asserts `Ships in` is not empty.

7. Blocking: Unproven: item 2: `records.roadmap_retire` still refuses a newly added status-less roadmap item, and three existing tests fail under `LIST`.
   Raise: Plan gap
   `src/forge/records.py:729-731` checks `if status != "pending":` on line 730 after assigning `status` on line 729; changing only line 729 to `item.get("status") in (None, "pending")` leaves `status` as `None` when `not started` and refuses retiring every new status-less roadmap row (`"without a status"`), while `tests/test_retire_a_replaced_roadmap_item.py:13-15` sets `"status": "pending"` on every fixture and never tests a missing status. In addition, three existing tests outside `LIST`'s Tests cell will fail with `LIST`'s changes: `tests/test_next.py:54-57` asserts exact equality `context.stdout == "Run forge next for the full picture.\n"` with an open story/task/fix; `tests/test_records.py:205-208` asserts `"status": "pending"` on a row added by `forge roadmap add`; and `tests/test_start_sorts_ideas.py:440-451` (`test_5_...`, `move == "later"`) asserts `fix not in repo.forge("next", cwd=top).stdout` after saving `(kept on fix <fix>)` on `plans/ideas.md` (Item 1 only notes updating `test_4_...`).
   Case: normal use - retiring a roadmap item created after this change, and running the existing test suite in `LIST`.
   Gain 4, Work 1, Harm 2
   Disposition: keep - fixed in the plan: `roadmap_retire` now reads `current = item.get("status") or "pending"` before the started check, so a status-less row retires. The plan updates `tests/test_retire_a_replaced_roadmap_item.py` (adds the status-less case), `tests/test_records.py`, `tests/test_next.py` and `tests/test_start_sorts_ideas.py::test_5_...`, and lists them in LIST's Tests.

8. Advisory: `forge next` omits "merged and waiting for a release" items even though "What changes for you" and the session block point to `forge next` for the full list.
   Raise: Not done
   "What changes for you" bullet 4 states that the session block summarizes held, merged-and-waiting, and stale ideas and "`forge next` lists them in full", and Item 3's session summary prints `N merged and waiting for a release` followed by `Run forge next for the list.` Item 3 defines `ideas.next_lines` to print only the held block, waiting/later lines, and stale blocks, while `src/forge/nextstep.py:284-288,323-341` skips finished stories and merged fixes, so `forge next` never lists items that are merged and waiting for a release.
   Gain 3, Work 1, Harm 1
   Disposition: keep - below the bar (follow-up)

## Round 2

No findings.
