# Explain why reviewed work needs another review

1 part · Risks: none · New moving parts: none

## What changes for you

- Whenever Forge runs a code review during close, it prints and records in plain English why that review ran (for example, first review, open findings from the previous review, product code changed, test or workflow files changed, requirements or plan changed, commit proof or functional check changed, merge repair, branch replay, reviewer switch, stricter review rule, or a quick automatic check that no longer applies) and whether the previous review was already clean. (Source: owner's decision to take up the Neon and Astra review plan, 15 Dec)
- The board's machine export (`forge board --json` and `forge board --out`) adds each review's plain-English cause to the recent activity list and adds a `review_repeats` summary field showing repeat reviews that ran right after an already-clean review: total repeat count, breakdown by cause, review time spent, and how many caught a blocking problem versus staying clean. (Source: owner's decision to take up the Neon and Astra review plan, 15 Dec)
- New repositories receive this behavior at setup and adoption, and existing repositories receive it on upgrade while continuing to read earlier review records without a recorded cause as unattributed. (Source: Forge upgrade rule)

## Why

Local review history from 1–14 December 2026 showed 894 review runs across 381 items and 255 model reviews that ran immediately after an already-clean review: 230 stayed clean and 25 caught real blocking problems. Today Forge records only the review outcome and duration, not which condition caused a review to run again. Recording the exact cause and whether it followed a clean review gives concrete evidence for which repeat reviews catch real bugs and which are avoidable rounds before changing any reuse rule.

## Done when

1. **Every code review run during close prints and records the plain-English cause that triggered it and whether the previous review was already clean.**
2. **The board's machine view shows each review's cause in recent activity and summarizes repeat reviews after an already-clean review by cause, review time spent, and blocking versus clean outcomes.**
3. **New repositories get this behavior at setup and existing repositories get it on upgrade while keeping older review records without a recorded cause readable.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Classify the review trigger once at the existing freshness decision in `src/forge/close.py` using a new pure-helper module `src/forge/review_cause.py`, so the recorded cause matches the exact branch that invalidated reuse (never a second divergent heuristic).
   - Causes use a closed, stable set of plain-English labels covering every `not fresh` path in `close.py`:
     - `first review` (no prior recorded review on the item)
     - `open findings` (previous review still had blocking findings)
     - `branch replayed` (stacked branch replayed so the previous review commit is no longer an ancestor)
     - `merge repair` (stacked merge repair commits present after the previous review commit)
     - `migration review rule` (`stale_migration_floor` invalidated reuse)
     - `mechanical review invalidated` (`mechanical_problem` or new owner decisions after a mechanical review)
     - `reviewer switched` (`--reviewer` switch on a non-mechanical or blocked prior review)
     - `records-only review` / `docs-only review` / `upgrade-only review` / `skipped review` (for mechanical reviews that still record a `review result` event)
     - `CI repair not eligible for reuse` (`ci_repair is False` — e.g. edits outside CI-repair paths or after a non-CI failure)
     - When an earlier clean model review exists and `branch_diff` (or `changed` with accepted dismissals) changed without one of the triggers above, compare the prior reviewed commit against `HEAD` (using the same inputs `review.fingerprint` hashes) to classify the primary trigger in priority order:
       1. `product code changed` (any non-bookkeeping, non-test/workflow/docs product file changed between the previous review and `HEAD`, or the branch diff relative to base changed on those files)
       2. `tests or workflows changed` (only test/workflow/README paths changed outside product code)
       3. `cited file changed` (a file cited by an earlier non-pending finding changed)
       4. `requirements changed` (the story plan, roadmap entry, live task row, owed read notes, or fix `why`/`done_when` changed)
       5. `review level changed` (`blocking_level` changed, e.g. `P0` prototype floor to `P1`)
       6. `proof or functional check changed` (`Functional check:`, `Before coding:`, or `Proof list:` paragraph changed while code and requirements were unchanged)
       7. `changed diff` (fallback if none of the specific deltas matched, e.g. missing prior commit object in a shallow history)
   - Record `cause` (string) and `after_clean` (boolean: `True` when the immediately preceding recorded review for the item was clean and non-mechanical, or `False` otherwise; also distinguish `mechanical: True` when mechanical) on:
     - the `"review result"` event in `.git/forge/events.jsonl` (both model reviews in `review.run`, failed reviews in `close.py`'s `finally`, and mechanical reviews in `close.py`)
     - the `"review"` timing row in `.git/forge/timings.jsonl` (via optional keyword arguments on `event_log.record_timing` and `state.event_log.record_timing` so existing callers remain unchanged).
   - Print one plain-English line during `forge close` when starting a review, e.g. `Reviewing <item>: <cause>.` (and `Reviewing <item> again after a clean review: <cause>.` when `after_clean` is true).
   - Keep `close.py`, `review.py`, `board.py`, and `event_log.py` at or below the 1,200-line ceiling; put classification, formatting, and aggregation in `src/forge/review_cause.py`.
   - Proved by subprocess tests in `tests/test_review_cause.py` exercising real `forge close` runs across first review, open findings repair, product edit after a clean review, proof-only edit after a clean review, requirements edit after a clean review, and mechanical docs-only review, checking stdout, `.git/forge/events.jsonl`, and `.git/forge/timings.jsonl`.

2. Extend `forge board --json` and `forge board --out` (both backed by `board.machine_board`) without growing `src/forge/board.py` past 1,200 lines:
   - Recent activity lines in `events` include the recorded cause when present (e.g. `Review clean (product code changed)` or `Review blocked (open findings)`), and fall back cleanly to the existing format when an older event has no `cause`.
   - Add a top-level `review_repeats` object produced by `review_cause.summary(recorded, timings)`:
     - `total`: total number of non-mechanical repeat reviews that ran immediately after an already-clean non-mechanical review (using `after_clean` when recorded, and inferring from the item's ordered non-mechanical `review result` events when older records lack `after_clean` so pre-upgrade history still counts accurately).
     - `clean`: count of those repeats whose outcome was `clean`.
     - `blocked`: count of those repeats whose outcome was `blocked`.
     - `failed`: count of those repeats whose outcome was `failed`.
     - `seconds`: total review duration in seconds matched from `timings.jsonl` across those repeat reviews (rounded to 1 decimal place).
     - `by_cause`: list sorted by count descending (ties broken by cause name) of `{"cause": <label>, "count": int, "clean": int, "blocked": int, "failed": int, "seconds": float}`. Records without a stored `cause` are grouped under `"unattributed"`.
   - Match timing rows to repeat reviews conservatively (same item and round/order, preferring `after_clean` + `cause` on timing rows when present) so unrelated runs never inflate duration.
   - Proved by `tests/test_review_cause.py` running `forge board --json` and `forge board --out` on a repo containing both newly recorded causes and pre-upgrade legacy events/timings without `cause`/`after_clean`.

3. New client and Forge repos automatically get the new `forge close` and `forge board` behavior via Forge's installed commands (no new config file or template change is needed because no command, flag, setting, or workflow step changes).
   - Existing repos upgraded from the previous release continue to read legacy `.git/forge/events.jsonl` and `.git/forge/timings.jsonl` entries (reporting them under `"unattributed"` in `review_repeats`) and record `cause` and `after_clean` on new close runs after upgrade.
   - Extend `tests/test_upgrade_to_installed_release.py` to cover reading pre-upgrade legacy review events/timings after upgrading to the installed release and recording attributed causes on a post-upgrade review.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| CAUSE | Record and summarize review causes | Classify why each close review runs in `review_cause.py`, emit `cause` and `after_clean` on review events and timings, and surface causes and `review_repeats` on `forge board --json` and `--out`. | 1, 2, 3 | `src/forge/review_cause.py`, `src/forge/close.py`, `src/forge/review.py`, `src/forge/event_log.py`, `src/forge/state/event_log.py`, `src/forge/board.py`, `tests/test_review_cause.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_review_cause.py`, `tests/test_upgrade_to_installed_release.py` | none | no | |

New moving parts: none

## Notes

- `src/forge/board.py` is currently at 1,200 lines (0 lines of headroom) and `src/forge/review.py` is at 1,195 lines (5 lines of headroom). Keep all cause-classification, label formatting, and `review_repeats` aggregation inside `src/forge/review_cause.py`, and replace inline event-line formatting in `board.py` with a single delegation call so `board.py` stays at or under 1,200 lines.
- Do not change any reuse policy, fingerprint rule, or merge gate in this story; this story only observes, prints, records, and summarizes why reviews run.
- Keep internal record formats out of user-facing strings; use plain English labels everywhere.
- No command names, flags, settings, or coordinator/builder steps change, so `src/forge/templates/skill.md` and `src/forge/templates/brief.md` need no edits.
