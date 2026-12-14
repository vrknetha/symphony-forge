---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-07T21:00:48.035345+00:00
seconds: 158.079
read_hash: 5af1614d5412a0fc1d769616309941702ea1ded1
round: 2
passed: yes
doc_seen: 5af1614d5412a0fc1d769616309941702ea1ded1
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: f430166a2cc04e926f2bffd3ce3b10f69370c65a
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

1. Blocking: Cross-task schemas, overlap tie-breakers, and the range HTTP contract are unpinned across `ACCOUNT`, `LOCAL`, `CI`, `WAITS`, `RANGE`, and `REPORT`.
   Raise: Plan gap: `ACCOUNT` owns `src/forge/item_time.py` and `src/forge/time_records.py` (`plans/FORGE-ITEMTIME-1.md:43,54`), while downstream tasks cannot edit them, yet the plan does not pin the shared contracts between tasks.
   - `ACCOUNT` → `RANGE` / `REPORT`: `src/forge/time_records.py:15-18` defines `CATEGORIES` (`building`, `own_tests`, `reviewing`, `fixing_findings`, `waiting_for_ci`, `waiting_in_line`, `waiting_for_owner`, `nothing_running`), and out-of-scope `src/forge/board_app/now.js:80-84` reads `waiting_for_owner` and `nothing_running`. Neither Done-when details 1–2 (`plans/FORGE-ITEMTIME-1.md:33-34`) nor `ACCOUNT` pins the new JSON field names for cold reads, separate approve/answer/merge waits, earlier-part waits, default-branch checks, gaps, and unmeasured time, the exact within-group overlap tie-break order ("Within a group, use a fixed order"), or where the full-accounting marker lives (`src/forge/close.py:1110-1112` strips unknown top-level keys of `forge:time-record` on truncation, so the marker must sit inside a preserved key such as `state` or `events`).
   - `ACCOUNT` → `LOCAL` / `CI` / `WAITS`: none of the event names or payload fields written by `LOCAL` (lane-to-test-run linkage, confirmed stop bounds), `CI` (check-attempt identity, terminal boundary, post-CI step events), or `WAITS` (cold-read round and plan-version fields, carried-over dependency waits, stacked merge block/release, default-branch hold/release) are pinned for `ACCOUNT`'s `item_time.py` to consume.
   - `RANGE` → `REPORT`: `src/forge/board_server.py:323-353` dispatches `/board.json?page=...`, but neither Done-when details 4 (`plans/FORGE-ITEMTIME-1.md:36`) nor `RANGE` (`line 46`) pins the date-range endpoint path, query parameter names (`preset`, `from`, `to`), HTTP status/error shape for rejected Custom dates, or response JSON fields (totals, counts by item kind, newest-first expandable item rows, and incomplete source-coverage signal).
   Case: normal use - builders executing `ACCOUNT`, `LOCAL`, `CI`, `WAITS`, `RANGE`, and `REPORT` from the plan cannot agree on event payloads, board JSON keys, or the range endpoint contract without editing files outside Scope or stopping to ask.
   Gain 5, Work 1, Harm 4
   Disposition: keep the planned reporting. The plan now fixes the shared record fields, overlap order, and web request and response.

2. Blocking: Backend task Scopes omit production and test files required by Done-when 1–3.
   Raise: Plan gap: four tasks cannot satisfy their Done-when items or existing tests within their listed Scope (`plans/FORGE-ITEMTIME-1.md:43-47`).
   - `ACCOUNT`: `tests/test_machine_views.py:543-570` starts three new fixes, advances `FORGE_NOW` by 59 seconds with nothing running, and asserts exact board snapshot equality with `unknown_seconds == 59` and `intervals == [{"category": "unknown", "kind": "unknown"}]`. As soon as `ACCOUNT` marks newly tracked fixes and counts post-start between-step time as a gap (`plans/FORGE-ITEMTIME-1.md:33`), that test fails, but `tests/test_machine_views.py` is outside `ACCOUNT` Scope.
   - `WAITS`: Done-when 2 (`line 34`) requires matching direct cold read starts/results to round and plan version and using last confirmed activity on interruption. Codex direct reads call `repo.record_run` in `src/forge/codex.py:604-607` (no plan version) and Antigravity direct reads call it in `src/forge/antigravity.py:275-295` (no `round` or plan version), and those modules own the `run_id` passed to `repo.record_progress` (`codex.py:671,720,754`; `antigravity.py:453`), yet neither file is in `WAITS` Scope. Done-when 2 also requires using the recorded block and release when a stacked part later waits to merge, which occurs at `src/forge/close.py:527-531` (prints and returns with no event or `ready_path`) and `src/forge/merge.py:288-323` (retargets child PRs on parent merge); neither file is in `WAITS` Scope (and adding `close.py` requires ordering after `CI`). Finally, `src/forge/board.py:638-642,693,734` omits `by_item.get(key)` for stories without PR bodies and constructs unstarted parts with `{}` state, so `board.py` must either wire story events and unstarted readiness in `ACCOUNT` against pinned contracts or be in `WAITS` Scope.
   - `CI`: Done-when 3 (`line 35`) requires accounting for time after CI through the next build round using evidence for each intervening step. When `checks.wait()` fails in `close.py:503`, `src/forge/land.py:225-270` runs `worker._failing` (line 231), `_rerun` (line 243), and `mainred.hold` (line 245, running local pytest on the default branch) before the next build round (line 268), yet `src/forge/land.py` is not in `CI` Scope despite `CI` running `tests/test_land_waits_for_running_checks.py`.
   - `LOCAL`: `src/forge/board.py:185` (`active_runs`) checks `worker_alive` only for `work`/`worker` and `codex` reads—not `kind == "test"` (or Claude/Antigravity reads)—so an abruptly dead test run without `run end` stays reported as active on later board reads unless `ACCOUNT` handles test-run liveness in `board.py` or `LOCAL` includes `board.py`.
   Case: normal use - `ACCOUNT` breaks `tests/test_machine_views.py`, `WAITS` cannot record Codex/Antigravity cold-read plan versions or stacked merge blocks/releases, `CI` misses post-CI retries/holds in `land.py`, and `LOCAL` leaves abruptly killed test runs active in `board.active_runs`.
   Gain 5, Work 2, Harm 4
   Disposition: keep the planned timing coverage. The task scopes now name the files and checks for read identity, merge waits, time after CI, and stopped runs.

3. Blocking: `REPORT` Scope omits `src/forge/board_app/assign.css` for the 40 px phone button rule and `src/forge/templates/run-reference.md` (with synced copies) for the client board guide.
   Raise: Plan gap: `REPORT` (`plans/FORGE-ITEMTIME-1.md:48`) cannot deliver either the phone button height across the board or an accurate client guide within its listed Scope.
   - `What changes for you` (`line 8`) and `Owner's answer` (`line 65`) specify that on phones the board's small buttons are 40 px tall instead of 24 px. `src/forge/board_app/assign.css:18-23,71-77` styles `.assign-open` and `.assign-give` in the item drawer and full item page inside `@scope (.assign)` (loaded by `src/forge/board_app/assign.js:153`) with `padding: 2px var(--space-2)` and no phone height rule, but `assign.css` is missing from `REPORT` Scope.
   - `REPORT` (`line 48`) promises to explain date selection and gaps in recorded history in the guide shipped to clients, listing only `src/forge/templates/skill.md`, `.codex/skills/forge/SKILL.md`, and `.claude/skills/forge/SKILL.md`. However, `src/forge/templates/skill.md:659-664` has only a 6-line summary stating "The run reference explains the board fields and page behaviour," while `src/forge/templates/run-reference.md:189-256` documents all `time_breakdown` categories, unmeasured time, and story-time rules (lines 189–191 and 235–238 will actively contradict the new categories and story precedence). Updating `src/forge/templates/run-reference.md` also requires `.claude/skills/forge/run-reference.md` and `.codex/skills/forge/run-reference.md` in Scope because `src/forge/sync.py:641-662` refuses close if tracked skill copies drift.
   Case: normal use - on phone width the Assign buttons stay ~24 px tall, and clients reading `run-reference.md` get outdated breakdown categories and no documentation of date-range selection or incomplete source coverage.
   Gain 4, Work 1, Harm 4
   Disposition: keep the approved phone button size and client guidance. The UI tasks now own the Assign styles, the shipped reference and both synced copies.

4. Blocking: `WAITS` and `CI` edit modules already at or near the 1,200-line ceiling with no extraction target in Scope.
   Raise: Trap: 1,200-line module limit (`tests/test_rules.py::test_5_forge_stays_small`, required every round by `plans/FORGE-ITEMTIME-1.md:57`): items 2 and 3.
   - In the current checkout, `src/forge/task.py` is 1,200 lines (0 lines left), `src/forge/nextstep.py` is 1,200 lines (0 lines left), `src/forge/close.py` is 1,191 lines (9 lines left), `src/forge/board.py` is 1,198 lines, and `src/forge/repo.py` is 1,194 lines.
   - While `ACCOUNT` adds `src/forge/item_time.py` and `RANGE` adds `src/forge/board_item_time.py` as extraction targets, `WAITS` has zero lines of headroom in both `task.py` and `nextstep.py` and no new module in Scope, and `CI` has only 9 lines left in `close.py` with no extraction target in Scope.
   Case: normal use - adding wait recording to `task.py`/`nextstep.py` in `WAITS` or post-CI transitions to `close.py` in `CI` immediately fails `test_5_forge_stays_small` unless Scope includes a helper module or explicitly delegates shared helpers to an existing smaller module such as `checks.py` or `item_time.py`.
   Gain 4, Work 1, Harm 4
   Disposition: keep the module limit. The plan puts CI recording in the existing checks module and gives dependency recording a scoped module, with size checks in both tasks.

5. Blocking: `WAITS` and `REPORT` exceed the ~400-changed-line task budget and bundle separable work.
   Raise: Split: `WAITS` → `READS` (cold reads, approval waits, default-branch holds) + `DEPS` (dependency and stacked-merge waits); `REPORT` → `ITEM-UI` (drawer/item-page breakdown + phone 40 px buttons) + `RANGE-UI` (Insights range panel + client guides).
   - Notes (`plans/FORGE-ITEMTIME-1.md:57`) set a ~400-changed-line target per part.
   - `WAITS` (`line 47`) combines four distinct recorders across 6 production files (10 once missing Scope files from finding 2 are added) and 4 test suites, and blocks cold reads, approval waits, and default-branch holds on `FORGE-AGENTEFF-1/BUILD` solely because it shares `src/forge/task.py` (`line 55`). Splitting `READS` from `DEPS` keeps both parts within budget and unblocks `READS` immediately after `ACCOUNT`.
   - `REPORT` (`line 48`) spans 12 Scope files (16 once `assign.css` and `run-reference.md` copies are added) covering the item drawer/full page, the entire Insights range panel (4 presets, Custom UTC validation, bar/table, kind counts, expandable rows, 4 data states, keyboard, light/dark), board-wide 40 px phone buttons, client guides, and two Playwright suites.
   Case: normal use - each task will blow past the ~400-line review budget and `WAITS` stalls unrelated cold-read/approval/mainred work behind `FORGE-AGENTEFF-1/BUILD`.
   Gain 4, Work 1, Harm 3
   Disposition: keep the planned behavior in smaller tasks. Only dependency waits need the other build's task changes, and the item view supplies the range view's renderer.

6. Blocking: "This release" is undefined when the latest version tag on the default branch has no date, and incomplete source-coverage triggers against `merged_before_weeks` are unpinned.
   Raise: Unproven: item 4: lightweight or offline version tags and truncated/failed older PR fetches.
   - Done-when 4 (`plans/FORGE-ITEMTIME-1.md:36`) specifies "This release runs from the date of the latest version tag on the default branch through today. When there is no tag, start at the earliest known completion, or today if nothing has finished." In `src/forge/releases.py:38,68`, lightweight tags (`kind != "tag"`) have `date = None` whenever no GitHub Release date is available (or offline). The plan does not pin whether "This release" falls back to the tagged commit's committer date, falls back to earliest completion, or marks the range incomplete.
   - Done-when 4 (`line 36`) also requires flagging incomplete source coverage separately from unmeasured time, but `src/forge/board_facts.py:361-386` (`merged_before_weeks`) caps listings at 1,000 merged PRs and silently turns failed `gh` calls into `[]` (lines 370, 382). Pin what conditions mark a range's source coverage incomplete (unreachable `gh`, 1,000-PR ceiling reached, or a Git-merged item missing its PR body) and test them in `tests/test_board_server.py`.
   Case: normal use - a client repo using lightweight version tags (`git tag v1.0.0`) or running the board offline hits an undefined "This release" start date, and an unreachable or 1,000-PR-truncated `merged_before_weeks` lookup silently drops older items instead of flagging incomplete coverage.
   Gain 4, Work 1, Harm 3
   Disposition: keep the release preset and the existing lookup limit. The plan gives offline lightweight tags a date and requires an incomplete coverage signal and web checks for partial records.

7. Advisory: `time_records._validation_cache` hashes only `time_records.py`, and `_compact` currently folds dropped intervals into only three coarse kinds.
   Raise: Functional: when `ACCOUNT` extracts interval accounting into `src/forge/item_time.py` (`plans/FORGE-ITEMTIME-1.md:43,54`), `src/forge/time_records.py:787-802` computes its cache key solely from `Path(__file__).read_bytes()`, so edits to `item_time.py` will not invalidate `.git/forge/body-validation-cache.json`; and `src/forge/time_records.py:928-935` folds compacted intervals into only `working`, `waiting`, and `unknown`, which would drop per-cause totals needed for single-item reporting (`line 37`) unless `ACCOUNT` extends compaction to retain granular category seconds.
   Gain 3, Work 1, Harm 2

## Round 2

8. Blocking: `READS` and `DEPS` both list `tests/test_board_dependency_timelines.py` in Scope with no `After` link between them, so `plan_scope.check()` refuses approval of the plan.
   Raise: Plan gap: splitting `WAITS` into `READS` (`plans/FORGE-ITEMTIME-1.md:47`, `After: LOCAL`) and `DEPS` (`plans/FORGE-ITEMTIME-1.md:48`, `After: CI, FORGE-AGENTEFF-1/BUILD`) left `tests/test_board_dependency_timelines.py` in both Scope cells with no `After` path between them.
   - `src/forge/approval.py:217` calls `story.check_read(key, path)` (`src/forge/story.py:731-732`), which calls `plan_scope.check(parsed["tasks"])` (`src/forge/plan_scope.py:9-29`). Unlike `plan_scope.say`, `plan_scope.check` checks every Scope entry including test files and refuses any overlapping pair without an `After` link (`Tasks READS and DEPS can change the same file (tests/test_board_dependency_timelines.py, tests/test_board_dependency_timelines.py).`).
   - Either move `READS`'s approval-wait test to another test file in `READS` Scope (or a dedicated approval-wait test) to keep `READS` and `DEPS` independent, or add `READS` to `DEPS`'s `After` column.
   Case: normal use - approving `plans/FORGE-ITEMTIME-1.md` is refused immediately by `story.check_read` / `plan_scope.check`.
   Gain 5, Work 1, Harm 4
   Disposition: keep - must prove all: add a test that proves it

9. Advisory: `src/forge/codex.py` in `READS` Scope is already at the 1,200-line module ceiling.
   Raise: Trap: 1,200-line module limit (`tests/test_rules.py::test_5_forge_stays_small`): item 2.
   - `READS` (`plans/FORGE-ITEMTIME-1.md:47`) adds `src/forge/codex.py` to pass `plan_hash` into `repo.record_run` (`src/forge/codex.py:536-543,604-607`), but `src/forge/codex.py` is currently 1,200 lines (zero lines of headroom). Adding the `plan_hash` parameter and forwarding it must stay at zero net added lines (or trim a line in `codex.py`) so `test_5_forge_stays_small` passes.
   Gain 2, Work 1, Harm 2
