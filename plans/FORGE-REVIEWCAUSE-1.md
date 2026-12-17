# Explain why reviewed work needs another review

2 parts · Risks: none · New moving parts: none

## What changes for you

- Whenever Forge runs a code review during close, it prints and records in plain English why that review ran (for example, first review, retry after a failed review, open findings from the previous review, changes after a skipped review, product code changed, test or workflow files changed, requirements or plan changed, commit proof or functional check changed, merge repair, branch replay, automatic merge check, stricter review rule, or a quick automatic check that no longer applies) and whether the immediately preceding review was already a clean AI review. (Source: owner's decision to take up the Neon and Astra review plan, 15 Dec)
- The board's machine export (`forge board --json` and `forge board --out`) adds each review's plain-English cause to the recent activity list and adds a `review_repeats` summary field showing repeat close reviews that ran right after an already-clean AI review: total repeat count, breakdown by cause, active review time spent (excluding time waiting in line for a machine slot), and how many caught a blocking problem versus staying clean. Prototype sign-off reviews are excluded. (Source: owner's decision to take up the Neon and Astra review plan, 15 Dec)
- New repositories receive this behavior at setup and adoption, and existing repositories receive it on upgrade while continuing to read earlier review records safely without counting ambiguous pre-upgrade entries as false repeats. (Source: Forge upgrade rule)

## Why

Local review history from 1–14 December 2026 showed 894 review runs across 381 items and 255 model reviews that ran immediately after an already-clean review: 230 stayed clean and 25 caught real blocking problems. Today Forge records only the review outcome and duration, not which condition caused a review to run again. Recording the exact cause and whether it followed a clean AI review gives concrete evidence for which repeat reviews catch real bugs and which are avoidable rounds before changing any reuse rule.

## Done when

1. **Every code review run during close prints and records the plain-English cause that triggered it, whether it was an AI review or an automatic check, and whether it immediately followed a clean AI review.**
2. **The board's machine view shows each review's cause in recent activity and summarizes repeat close reviews after an already-clean AI review by cause, active review time spent, and blocking versus clean outcomes, excluding prototype sign-off reviews.**
3. **New repositories get this behavior at setup and existing repositories get it on upgrade while handling older review records safely.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Classify the review trigger once at the existing freshness decision in `src/forge/close.py` using a new helper module `src/forge/review_cause.py`, so the recorded cause matches the exact branch that invalidated reuse (never a second divergent heuristic).
   - **Preserve per-component comparison inputs on every review and reuse refresh:** Compute a compact `review_inputs` dictionary of SHA-256 digests matching the exact inputs hashed by `review.fingerprint`:
     - `product`: raw diff digest of non-bookkeeping, non-CI-repair product paths in `ancestor..head` (relative to `base`, the same `diff --raw` basis as `branch_diff`)
     - `tests_workflows`: raw diff digest of CI-repair-pattern test/workflow/docs paths (`review.CI_REPAIR_PATH`) in `ancestor..head`
     - `cited`: blob/diff digest of files cited by earlier non-pending findings
     - `requirements`: digest of the story plan, roadmap entry, live task row, owed read notes, or fix `why`/`done_when` (captured live, matching `review.py:195–201`)
     - `review_level`: effective blocking level (`P0` vs `P1`)
     - `proof`: digest of `Functional check:`, `Before coding:`, and `Proof list:` paragraphs
     Store `review_inputs` on the saved review state whenever a review finishes, when `close.py:385–392` refreshes a clean review after a base-only merge from `main`, and when `merge.py:330–335` refreshes saved review fingerprints before waiting for checks. Comparing the saved `review_inputs` against the current commit's `review_inputs` avoids blaming accepted `main` merges and captures live-requirement edits that an old commit cannot reconstruct. When an older pre-upgrade state record lacks `review_inputs`, fall back to `changed diff`.
   - **Closed, complete set of plain-English causes** covering every `not fresh` path in `close.py`:
     - Mechanical reviews (`mechanical = True` on the event): `automatic merge check` (`switch` at `close.py:103–104` when enabling automatic merging), `records-only review`, `docs-only review`, `upgrade-only review`, `skipped review`.
     - Model reviews (`mechanical = False` on the event), checked in exact decision order:
       1. `retry after failed review` — the item's immediately preceding close `review result` event in `.git/forge/events.jsonl` had `outcome == "failed"` (for example when `review_retry.py:313–315` failed before updating saved review state).
       2. `first review` — no prior saved review on the item and no prior failed review event.
       3. `open findings` — the previous saved review still had blocking findings.
       4. `branch replayed` — stacked branch replayed so the previous review commit is no longer an ancestor.
       5. `merge repair` — stacked merge repair commits present after the previous review commit.
       6. `migration review rule` — `autoreview.stale_migration_floor` invalidated reuse.
       7. `mechanical review invalidated` — `review_skip.mechanical_problem` triggered, or new owner decisions arrived after a mechanical review.
       8. `changes after skipped review` — `previous.get("skipped")` was set and the branch changed so `close.py:455` runs a full model review.
       9. `CI repair not eligible for reuse` — `ci_repair is False`.
       10. When an earlier clean review exists and `branch_diff` (or `changed` with accepted dismissals) changed without triggers 1–9, compare saved `review_inputs` to current `review_inputs` in priority order: `product code changed`, `tests or workflows changed`, `cited file changed`, `requirements changed`, `review level changed`, `proof or functional check changed`, or fallback `changed diff`.
       Note: `--reviewer` (`close.py:295–299`) does not invalidate reuse and is not a review cause.
   - **Single immediate-predecessor rule for `after_clean`:** Determine `after_clean` from the item's immediately preceding close `review result` event (excluding `signoff` events): `after_clean = True` if and only if the current review is a non-mechanical model review (`mechanical is False`) AND that immediately preceding close `review result` event was a clean model review (`outcome == "clean"` and `mechanical is False`, or — for a pre-upgrade legacy predecessor lacking `mechanical` — confirmed as a model review using the exact same `timings.jsonl` non-empty `model` check used by the board summary). Any intervening failed review, blocked review, mechanical review (such as a skip, docs-only, records-only, upgrade-only, or automatic merge check), or unconfirmed legacy predecessor breaks the sequence (`after_clean = False`).
   - **Recorded fields:**
     - On `"review result"` events in `.git/forge/events.jsonl`: record `cause`, `after_clean`, and `mechanical` (`True` for mechanical close reviews, `False` for model close reviews); on client sign-off reviews (`signoff_prompt` truthy in `review.py:1084`), record `signoff: True` instead of close-review cause fields.
     - On `"review"` timing rows in `.git/forge/timings.jsonl` (via optional keyword arguments on `event_log.record_timing` and `state.event_log.record_timing`): record `cause`, `after_clean`, and `mechanical` when supplied.
     - Also record `cause` and `after_clean` when a model review fails in `close.py:459–463`.
   - **CLI output:** Print one plain-English line during `forge close` when starting a review that names both the review type (`AI review` vs `automatic check`) and the cause: `Running AI review for <item>: <cause>.` (or `Running AI review for <item> again after a clean review: <cause>.` when `after_clean` is true) for model reviews, and `Running automatic check for <item>: <cause>.` for mechanical reviews.
   - **Tests (`tests/test_review_cause.py`):** Subprocess tests proving real `forge close` runs across: first review (asserting `Running AI review` output), retry after a failed review (verifying `retry after failed review` and that failure breaks a clean sequence), open findings repair, changes after a named skip (modeled on `tests/test_reviewchoice_skip.py:184–200`), automatic merge check (`switch`) vs `--reviewer` on an edited item, clean review surviving a merge from `main` via both `close.py:385–392` and `merge.py:330–335` followed by a proof-only edit (reporting `proof or functional check changed`, NOT `product code changed`), live requirements edit after a clean review (`requirements changed`), product code edit after a clean review (`product code changed`), a pre-upgrade clean model review (no `mechanical` field, confirmed via `timings.jsonl` `model`) followed by a post-upgrade product edit (`after_clean: True`), and mechanical docs-only review (asserting `Running automatic check` output, `mechanical: True`, and breaking `after_clean` for a following model review).

2. Extend `forge board --json` and `forge board --out` (backed by `board.machine_board`) without growing `src/forge/board.py` past 1,200 lines:
   - Recent activity lines in `events` delegate to `review_cause.event_line(e)` (wrapping `review_skip.label(e)`): when `cause` is present, append ` (<cause>)` (e.g. `Review clean (product code changed)` or `Review blocked (open findings)`); when an older event has no `cause`, preserve the exact existing format.
   - Add a top-level `review_repeats` object returned by `review_cause.summary(recorded, timings)`:
     - Exclude all client sign-off events (`e.get("signoff") is True` or `e.get("item") == "client-signoff"`).
     - Use the same single immediate-predecessor rule for every item's ordered close `review result` events:
       - When `after_clean` is recorded on the event, trust it directly (counting only `mechanical is False` and `after_clean is True`).
       - For pre-upgrade legacy events lacking `after_clean`: confirm whether an event and its immediate predecessor were model reviews by checking that neither carries `skipped` / `mechanical_reason` / `mechanical: True` AND each matches a `timings.jsonl` `"review"` row that has a non-empty `"model"` field (since `close.py:443–463` only populates `model` on real model reviews, never on mechanical reviews). If either event's review type cannot be confirmed as a model review (for example, an automatic upgrade review with no `model` timing row or missing timing history), do NOT count that transition as a repeat. Confirmed legacy repeats without `cause` are grouped under `"unattributed"`.
     - Fields of `review_repeats`:
       - `total`: total counted repeat model reviews right after an already-clean model review
       - `clean`, `blocked`, `failed`: outcome counts across those repeats
       - `seconds`: active review duration in seconds (rounded to 1 decimal place) excluding machine-queue wait time, using the same `reviewing` vs `waiting_in_line` distinction as `src/forge/time_records.py:495–508` (derived from matching `run start` / `run end` review intervals when present, falling back to the matched timing row only when no queue-wait span exists)
       - `by_cause`: list sorted by `count` descending, then `cause` ascending, of `{"cause": str, "count": int, "clean": int, "blocked": int, "failed": int, "seconds": float}`.
   - **Tests (`tests/test_review_cause.py`):** Prove `forge board --json` and `forge board --out` on repositories containing: attributed repeat reviews across clean, blocked, and failed outcomes (verifying `clean`, `blocked`, and `failed` counts both overall and per cause in `by_cause`), client sign-off reviews run twice (excluded from `review_repeats`), a pre-upgrade mechanical upgrade review followed by a model review (not counted as a repeat), a confirmed pre-upgrade clean-to-clean model repeat (counted under `"unattributed"`), and a repeat review that waited 60s in line before 5s of active review (modeled on `tests/test_legacy_history_and_review_queue.py:62–75`, reporting active review seconds rather than 65s).

3. New repositories automatically get the new `forge close` and `forge board` behavior at setup and adoption via Forge's installed commands (no new config file or template change is needed because no command, flag, setting, or workflow step changes).
   - Existing repositories upgraded from the previous release continue reading legacy `.git/forge/events.jsonl` and `.git/forge/timings.jsonl` safely without inflating repeat counts from earlier mechanical reviews, and record attributed `cause`, `after_clean`, and `mechanical` on post-upgrade close reviews.
   - Extend `tests/test_upgrade_to_installed_release.py` in task `SUMMARY` to verify legacy review records remain readable after upgrading to the installed release and a post-upgrade repeat review is attributed accurately in `forge board --json`.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RECORD | Record review causes | Add `review_cause.py` (`review_inputs`, `classify`, `event_line`, and `summary` stub), persist `review_inputs` on review and reuse refresh (in `close.py` and `merge.py`), print review type and cause, and record `cause`, `after_clean`, `mechanical`, and `signoff` in `close.py`, `review.py`, and event/timing logs. | 1 | `src/forge/review_cause.py`, `src/forge/close.py`, `src/forge/merge.py`, `src/forge/review.py`, `src/forge/event_log.py`, `src/forge/state/event_log.py`, `tests/test_review_cause.py` | `tests/test_review_cause.py` | none | no | |
| SUMMARY | Summarize repeat reviews on the board | Implement `review_cause.summary` (excluding sign-off, separating queue wait from active review time, and safely handling legacy records), wire `board.py` activity lines and `review_repeats`, and add installed-release upgrade coverage. | 2, 3 | `src/forge/review_cause.py`, `src/forge/board.py`, `tests/test_review_cause.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_review_cause.py`, `tests/test_upgrade_to_installed_release.py` | RECORD | no | |

New moving parts: none

## Notes

- `src/forge/board.py` is currently at 1,200 lines (0 lines of headroom) and `src/forge/review.py` is at 1,195 lines (5 lines of headroom). Keep all cause-classification, `review_inputs`, label formatting, and `review_repeats` aggregation inside `src/forge/review_cause.py`. In `SUMMARY`, replace the inline event-line comprehension expression in `board.py:828–833` with a single delegation call to `review_cause.event_line(e)` so `board.py` stays at or under 1,200 lines.
- Do not change any reuse policy, fingerprint rule, `--reviewer` behavior, or merge gate in this story; this story only observes, prints, records, and summarizes why reviews run.
- Keep internal record formats out of user-facing strings; use plain English labels everywhere.
- No command names, flags, settings, or coordinator/builder steps change, so `src/forge/templates/skill.md` and `src/forge/templates/brief.md` need no edits.
