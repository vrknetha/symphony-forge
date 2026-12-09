---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-09T05:49:18.097636+00:00
seconds: 30.176
read_hash: d1565dda6242ec56900b649165c9adadc8daeacf
round: 2
passed: yes
doc_seen: d1565dda6242ec56900b649165c9adadc8daeacf
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 534f785dbad82f164f26408f8d08aa47cd7532b1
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

1. Blocking: `SIZING` leaves the runner's `<!-- answer -->` prompt ambiguous and untested for part revisions.
   Raise: Plan gap. Case: normal use - after a cold read flags a bundled part or missing cases, the runner runs the answer turn to revise parts and sends only the section after `<!-- answer -->` in `src/forge/templates/plan-run.md`.
   `src/forge/planrun.py:34-36` splits `src/forge/templates/plan-run.md` on `\n<!-- answer -->\n` and sends only the second half (`src/forge/templates/plan-run.md:36-54`) when `step == "answer"` (`src/forge/planrun.py:127-129`). `plans/FORGE-PART-SIZING.md:30-31` says "Update the runner's writing prompt and the story checks in the cold-read prompt. Apply the same guidance when a part is revised", and `plans/FORGE-PART-SIZING.md:40` checks only "the writing prompt sent by the runner". A builder who updates only the writing half (`src/forge/templates/plan-run.md:1-33`) passes the test while the answer turn revising parts receives neither the sizing triggers nor the ~250-line test check. State in Done-when details 1 and 2 that `SIZING` updates both the writing section and the `<!-- answer -->` section of `src/forge/templates/plan-run.md`, and checks both planner turns recorded in `plan-turns.jsonl` in `tests/test_runner_plans_a_story_to_approval.py:60-66,326-360` (alongside the read prompt in `claude-calls.jsonl`).
   Gain 4, Work 1, Harm 2
   Disposition: keep The plan now updates and checks both planner prompt sections because the runner sends a separate section for revisions.

2. Blocking: `SHIP`'s `Tests` cell requires a post-release verification that cannot run before `SHIP` merges.
   Raise: Plan gap. Case: normal use - `SHIP` is built and closed before any release after `v1.2.59` exists, so the builder and review cannot run a release-tag verification on the `SHIP` branch.
   `src/forge/__init__.py:6` is currently `"1.2.58"` and `plans/FORGE-PART-SIZING.md:73` states both parts ship together in a release after `v1.2.59`, yet `SHIP`'s `Tests` cell (`plans/FORGE-PART-SIZING.md:61`) includes "Check delivery from the release as described in item 4", referring to `plans/FORGE-PART-SIZING.md:52-54` ("At the release after v1.2.59 that includes both parts, verify in a disposable client pinned to an earlier release..."). Because `src/forge/templates/brief.md:314` and `src/forge/templates/review.md:318` require every check listed in a task's `Tests` column before closing, `SHIP` will stall or fail review waiting for a release that does not exist yet. Keep `SHIP`'s `Tests` cell to the pre-merge checks that run on the branch (`tests/test_story_part_size.py::test_3_the_guide_says_close_only_warns`, `tests/test_split_ships.py::test_3_sync_keeps_previous_output_and_gathers_new_owner`, and `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs`), and state in Done-when detail 4 that the disposable-client release verification is a post-merge check run when cutting that release.
   Gain 4, Work 1, Harm 2
   Disposition: cut Limit SHIP's tests to checks that can run before merge. The existing disposable-client check belongs at release cut.

## Round 2

No findings.
