---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-07T21:19:47.898209+00:00
seconds: 50.609
read_hash: f3543e5dc512bfb498b048f11f75452a0a71ec3a
round: 2
passed: yes
doc_seen: f3543e5dc512bfb498b048f11f75452a0a71ec3a
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: df7e7a6c96ec9d56588f0c718fece73b7c375856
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

1. Blocking: VIEW requires current GitHub merge-queue evidence from existing bulk pull request reads, but `src/forge/board_facts.py` does not query it and is missing from VIEW's Scope
  Raise: Plan gap
  Case: normal use - a repo using GitHub's merge queue runs `forge next --queue` or opens the board while pull requests are queued together
  `plans/FORGE-WORKQUEUE-1.md:32` and `plans/FORGE-WORKQUEUE-1.md:59` tell VIEW to use existing bulk pull request reads and "Check current GitHub queue evidence for newer work". Neither `FIELDS` (`src/forge/board_facts.py:66`) nor `CHECKS_QUERY` (`src/forge/board_facts.py:70-85`) requests `mergeQueue` or `mergeQueueEntry`, and `open_fields` in `src/forge/nextstep.py:167` also omits `title` (needed for older `forge-merge-train/` drafts beyond the 25 PRs in `CHECKS_QUERY`). The `<!-- forge-queue-head: ... -->` body marker written by `src/forge/merge.py:51-53, 292-295` persists after removal (`src/forge/merge.py:87-95`) and carries no group membership; live queue status comes from GraphQL `mergeQueue`/`mergeQueueEntry` (`src/forge/merge.py:61-62`, `src/forge/prcheck.py:335`). Add `src/forge/board_facts.py` to VIEW's Scope (`plans/FORGE-WORKQUEUE-1.md:52`) so `CHECKS_QUERY` can read queue fields while tolerating stubs that omit them, and include `title` in `nextstep.py`'s `open_fields`.
  Gain 4, Work 2, Harm 3
   Disposition: cut Limit group marks to active legacy drafts visible in the bulk check data both views already read. Use the ordinary checks wait when group evidence is missing or stale.

2. Blocking: `runner.py` has no dispatch-time capacity rule, and `machine._queue()` ignores `forge.queueOrder` while `src/forge/machine.py` is outside ORDER's Scope
  Raise: Plan gap
  Case: normal use - the background runner runs on a laptop with one or two build slots after the owner moves a fix above an eligible story part that unblocks another part
  `plans/FORGE-WORKQUEUE-1.md:42` tells ORDER to "Apply existing eligibility, dependency, check, hold, retry, capacity and merge rules at dispatch", but `src/forge/runner.py:686, 762-856` has no capacity gate—it uses `machine.entries()` only to skip already-live items (`src/forge/runner.py:802`) and launches `subprocess.Popen` for every eligible item in `current_items` in the same pass. Build-slot admission happens asynchronously in `src/forge/machine.py:937-940`, which sorts waiting runs by `(_admitted, near_end, unblocks, FIFO)` and ignores `forge.queueOrder`. When slots are scarce, a lower-ranked story part with a dependent part gets `unblocks=True` (`src/forge/machine.py:252`) and jumps ahead of a higher-ranked fix—the exact topology in `test_3_restart_picks_eligible_work_in_saved_order` (`plans/FORGE-WORKQUEUE-1.md:44`). Either pin a dispatch-time capacity rule in `runner.py` or add `src/forge/machine.py` to ORDER's Scope (`plans/FORGE-WORKQUEUE-1.md:53`) so waiting runs in the same repo follow `ordered_ids`, and have `test_3` verify dispatch order under constrained capacity.
  Gain 4, Work 2, Harm 3
   Disposition: keep - must prove ORDER: Use the existing slot admission step because starting child processes in order does not decide which gets a slot. With one slot and both runs waiting, show that the higher-ranked fix is admitted before the part that unblocks other work.

3. Blocking: `runner.next_action()` in plain `forge next` ignores the saved queue order and will contradict the queue preview and runner
  Raise: Functional
  Case: normal use - owner moves a fix above a ready story part and runs `forge next`
  `src/forge/nextstep.py:286-353, 408-410` still emits story `Next:` lines before fix `Next:` lines and passes `report` to `runner.next_action(report)`, which returns the first matching `Next: forge ...` line (`src/forge/runner.py:52-64`). After moving a fix ahead of a ready story part, plain `forge next` will show the fix at position 1 in the queue preview while printing `Runner's next action: start <STORY/PART>.` below it, contradicting both the queue and what the runner dispatches next. Pin updating `runner.next_action` (or its input in `nextstep.py`) in ORDER to follow the saved queue order.
  Gain 4, Work 1, Harm 2
   Disposition: keep - must prove ORDER: After a move, show the same first eligible item in the runner summary and queue because the first story-first advice line can name a different item.

4. Blocking: VIEW adds `forge next --queue` without `src/forge/templates/skill.md` or `docs/commands.md` in Scope, hitting this repo's guide review rule and command-page sync test
  Raise: Gate
  Case: normal use - VIEW opens its pull request for close, CI and review before ORDER starts
  VIEW (`plans/FORGE-WORKQUEUE-1.md:34, 52`) adds the `--queue` option to `forge next` and runs before `FORGE-SOURCES-1/GUIDE` and ORDER, while `src/forge/templates/skill.md` and `docs/commands.md` appear only in ORDER's Scope (`plans/FORGE-WORKQUEUE-1.md:53, 61`). This repo's Review rules mark a changed CLI option without a matching `src/forge/templates/skill.md` update as P1, and updating `COMMANDS["listing"]` in `src/forge/nextstep.py:26-32` without regenerating `docs/commands.md` fails `tests/test_split_page.py:20-27`. Because `src/forge/task.py:18-21` and `tests/test_coordinator_guides_allow_parallel_parts.py:15-33` already exempt the four coordinator guide files from parallel Scope blocking, include the guide and `docs/commands.md` updates in VIEW's Scope (including `.claude/skills/forge/SKILL.md` and `.codex/skills/forge/SKILL.md` if VIEW runs before `FORGE-SOURCES-1/GUIDE`).
  Gain 4, Work 1, Harm 2
   Disposition: keep - must prove VIEW: Ship the view option with its guide and regenerated command reference because VIEW closes before ORDER and each pull request must pass its own documentation checks.

5. Blocking: ORDER adds the `"Moved by you"` tag and move-instruction bar to Queue view, but `src/forge/board_app/now.css` is missing from ORDER's Scope and the `board.py` -> `now.js` queue schema is unpinned
  Raise: Plan gap
  Case: normal use - ORDER adds the move instruction and `"Moved by you"` mark to the Queue view after VIEW merges
  Done-when details 2 (`plans/FORGE-WORKQUEUE-1.md:38-40`) assigns the `"Moved by you"` row mark and the Queue view's move-instruction banner to ORDER, both of which have distinct light/dark styling in `docs/design/FORGE-WORKQUEUE-1/queue-1-desktop.png` and `queue-1-phone.png`, yet `src/forge/board_app/now.css` is only in VIEW's Scope (`plans/FORGE-WORKQUEUE-1.md:52-53`) and VIEW is not told to pre-style or name those classes. Similarly, `src/forge/board.py` is only in VIEW's Scope (`plans/FORGE-WORKQUEUE-1.md:52-53`) without pinning the top-level snapshot field (for example `"queue"` in `src/forge/board.py:820-832`) or that `board.py` passes `workqueue.py` row dicts through verbatim so ORDER can add the moved-by-you field in `workqueue.py` without editing `board.py`. Add `src/forge/board_app/now.css` to ORDER's Scope and pin the snapshot key and row pass-through contract in VIEW.
  Gain 4, Work 1, Harm 2
   Disposition: keep - must prove ORDER: Render the moved mark from the shared snapshot rows and style it and the move instructions in ORDER because VIEW owns the snapshot producer and ORDER owns the move display.

6. Blocking: The plan and approved design conflict on which Forge states count as "held", whether held items are numbered, and whether unapproved stories enter the queue
  Raise: Plan gap
  Case: normal use - a repo has a story held with `forge story drop --later`, a fix or part held by a failing full run on the default branch, or an unapproved story waiting for plan approval
  In this codebase, "held" covers distinct states: a story held with `forge story drop <KEY> --later` (`status == "dropped"`, `drop.later == True` in `src/forge/intake.py:382-386`, currently filtered out by both `src/forge/nextstep.py:616` and `src/forge/board.py:269-273`), work held by a failing full run on the default branch (`src/forge/merge.py:22-24`, `src/forge/board_facts.py:529-540`, shown numbered `8` in `docs/design/FORGE-WORKQUEUE-1/queue-1-desktop.png`), and owner-stopped items (`src/forge/stops.py:134-136`). Meanwhile `docs/design/FORGE-WORKQUEUE-1/SCREENS.md:45` and `t-queue-1.png` show `held by you` unnumbered (`–`) and include planning/unapproved stories (`queue-1-desktop.png` row 5, `t-queue-1.png` row 6), whereas `plans/FORGE-WORKQUEUE-1.md:7, 32` restricts rows to approved `STORY/PART` and started fix keys and `plans/FORGE-WORKQUEUE-1.md:38` resolves `--move` operands against the queue. Pin which exact Forge states produce `Held` rows, whether held rows are numbered (and valid `--move` operands) or unnumbered (`–`), and confirm that unapproved stories remain outside queue rows.
  Gain 4, Work 1, Harm 2
   Disposition: cut Limit queue rows to approved parts and started fixes. Number items held by the failed default-branch run gate so they can be moved. Keep planning and saved-for-later stories in their existing views.

7. Advisory: Conflicting `--queue` flag combinations (`--queue --offline`, `--queue --wait`) are not explicitly refused
  Raise: Plan gap
  `plans/FORGE-WORKQUEUE-1.md:40` rejects moves combined with `--queue`, `--wait`, or `--offline`, but does not specify rejecting `--queue` combined with `--wait` or `--offline`. In `src/forge/cli.py:173-179` and `src/forge/nextstep.py:148-149`, `--offline` and `--wait` return early, so `forge next --queue --offline` or `forge next --queue --wait` would silently ignore `--queue` instead of refusing conflicting flags.
  Gain 2, Work 1, Harm 1

## Round 2

No findings.
