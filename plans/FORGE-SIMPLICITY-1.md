# Enforce simplicity in code reviews and repair rounds

2 parts · Risks: none · New moving parts: none

## What changes for you

- Code reviews check the diff's largest addition against deletion or existing code and can flag and block demonstrable, substantial over-engineering (`Simpler:`) when backed by concrete evidence, including bloat introduced during repair rounds — while keeping naming preferences, minor helpers, and existing debt advisory so reviews do not become noisy. (Source: owner request after Neon and Astra over-engineering audit, 16 Dec 2026)
- Forge enforces the `F x H >= 2 x C` simplicity rule in code on review findings that ask for added work (auto-demoting low-value defensive edge-case requests unless covered by Security, Data loss, Migration, or an owner-approved Done-when item) and instructs builders on repair rounds to choose the smallest sufficient fix or reuse existing helpers. (Source: owner request after Neon and Astra over-engineering audit, 16 Dec 2026)
- Review events record each finding's Gain, Work, Harm scores and final disposition (`blocked`, `dismissed`, `split`, `pending`, `follow_up`, or `lived_with`) alongside existing fields so teams can measure simplicity enforcement without breaking older event logs. (Source: owner request after Neon and Astra over-engineering audit, 16 Dec 2026)
- New client repositories receive the updated review and repair rules and event recording at setup and adoption, and existing client repositories receive them on normal upgrade. (Source: Forge upgrade rule)

## Why

An audit of 268 recent code reviews (429 findings) and all 1,783 historical item records (524 findings) found that `Simpler:` was raised only once in recent reviews (0.2%) and blocked 0 merges across all history, while `Not needed:` was never raised (0.0%). `review.md` currently forces `Simpler:` to non-blocking P2, `autoreview.py` auto-demotes new repair-round findings even when a repair bloats the code, and `score.py` never checks the `F x H >= 2 x C` math on `Adds work:` findings — allowing review rounds to push rare defensive additions while never blocking unnecessary complexity.

## Done when

1. **Code reviews can flag and block demonstrable, substantial over-engineering (`Simpler:`) with concrete evidence, including when introduced during a repair round, while keeping minor style preferences and existing debt non-blocking.**
2. **Forge enforces `F x H >= 2 x C` in code on unfloored `Adds work:` findings (auto-demoting findings where `F x H < 2 x C` to non-blocking follow-ups while preserving Security, Data loss, Migration, and explicit Done-when blockers) and repair-round builder guidance requires choosing the smallest sufficient fix or reusing existing helpers.**
3. **Review result events record each finding's scores and final disposition while keeping older review events readable.**
4. **New client repositories get the updated review rules, repair guidance, and event recording at setup/adoption, and existing client repositories get them on normal upgrade.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Update `src/forge/templates/review.md` and `src/forge/autoreview.py`:
   - In `src/forge/templates/review.md`:
     - Under `## What counts`, add `Simplicity: demonstrable, substantial over-engineering in the diff (such as duplicating an existing helper, adding a custom parser/cache/state machine where an existing path works, dead wrappers/abstraction layers, or speculative persistence/recovery not required by Done-when) backed by concrete evidence naming the exact removable code, the simpler replacement or existing helper, the behavior preserved, and the meaningful cost avoided.`
     - Under `## Build simple`, replace the blanket P2-only rule with a clear split:
       - Check the diff's largest addition against deletion or existing repo code; report a finding only when concrete evidence exists (never require a simplicity finding when none exists).
       - Report demonstrable, substantial over-engineering that meets the concrete-evidence bar as `Simpler: <what to cut> → <what replaces it>` with `Raise: Simplicity`, scored on the normal Gain/Work/Harm bar (eligible for P1 and blocking when `score.holds` is true, even if the overall feature is sourced).
       - Keep minor wrappers, naming preferences, equally valid designs, and pre-existing debt advisory (`Simpler:` scored P2 Gain 1–2, or `Simpler (existing):` P3) so reviews do not become noisy or pedantic.
     - Under `## What blocks the merge`, clarify that P2/P3 `Simpler:` advice stays non-blocking, while P1 `Simpler:` under `Raise: Simplicity` follows the normal Gain/Work/Harm blocking bar.
   - In `src/forge/autoreview.py` (`repair_findings`):
     - Keep blocking `Simpler:` findings (`re.match(r"Simpler\s*:", title, re.I)` when `score.holds(finding)` is true) from being auto-downgraded to `REPAIR_FOLLOWUP` during a repair round, so a repair that solves an earlier finding via demonstrable over-engineering still blocks.
     - Preserve existing behavior for all other new non-P0 repair findings (still downgraded to `REPAIR_FOLLOWUP`).
   - Prove via subprocess tests in `tests/test_simplicity_enforcement.py`:
     - A P1 `Simpler:` finding with `Raise: Simplicity` and blocking scores (e.g. `Gain 4, Work 2, Harm 3`) blocks `forge close` on both an initial review and a repair round (introduced while fixing another finding).
     - An advisory P2 `Simpler:` finding (`Gain 2, Work 1, Harm 1`) and a `Simpler (existing):` P3 finding do NOT block `forge close`.
     - Verify rendered review prompts in `forge close` include the concrete-evidence `Simpler:` rule and anti-nitpick guardrails.

2. Update `src/forge/state/score.py`, `src/forge/review.py`, `src/forge/templates/review.md`, and `src/forge/templates/brief.md`:
   - In `src/forge/state/score.py`:
     - Add a strict parser for `Adds work: ...; F <f> x H <h> = <p>; 2 x C = <c>` (accepting `x` or `×` and integers 1–3 for `F`, `H`, `C`). Compute `f * h` and `2 * c` from the parsed `F`, `H`, and `C` values directly (do not trust miscalculated `p` or `c` totals).
     - Add `below_added_work_value(finding)` returning `True` when an unfloored finding (no Security, Data loss, Migration, Constitution, shadcn, Module tables, Database, or Agents floor from `normalise(..., migration=...)`) carries an `Adds work:` line whose parsed `f * h < 2 * c` (and is not `P0` and not `required_done_when`). Keep `below_added_work_minimum` working cleanly alongside it.
   - In `src/forge/review.py` (`bound_review`, keeping `src/forge/review.py` at or under 1,200 lines — move any helper into `src/forge/state/score.py`):
     - Check `score.below_added_work_value(finding, migration=...)` (passing the same migration-aware flag as `normalise` / `autoreview.migration_floor`, never demoting Security, Data loss, Migration-floored, P0, or approved `Not done:` findings). When true, mark `finding["follow_up"] = "Adds work below F x H >= 2 x C bar."` so it does not block the merge even if the reviewer wrote P1 / Gain 3–4.
   - In `src/forge/templates/review.md`:
     - Under `<!-- fix -->` and `## What blocks the merge`, clarify that extra defensive edge cases not promised by a fix's `Done when` line must be marked `Adds work: <what>; F <f> x H <h> = <p>; 2 x C = <c>` rather than `Not done:`.
   - In `src/forge/templates/brief.md` (MUST keep total file size strictly below 46,500 bytes so `tests/test_leaninstr_room.py::test_19_the_coordinator_and_builder_guides_keep_room` passes — tighten verbose wording in `brief.md` to stay byte-neutral or smaller):
     - In the repair-round section, instruct builders repairing review findings to choose the smallest sufficient correction and reuse any existing helper named in the finding (or explain in the commit why the existing path cannot cover the case) rather than building a larger custom subsystem.
   - Prove via subprocess tests in `tests/test_simplicity_enforcement.py` and pure scoring tests:
     - An unfloored `Adds work:` finding with `F 1 x H 2 = 2; 2 x C = 4` (or miscalculated `F 1 x H 2 = 6; 2 x C = 4`) is auto-demoted to a non-blocking follow-up by `forge close` even when scored `Gain 4, Work 2, Harm 3` / P1.
     - An `Adds work:` finding with `F 2 x H 2 = 4; 2 x C = 4` still blocks at `Gain 4, Work 2, Harm 3`.
     - A Security or Data-loss `Adds work:` finding with `F 1 x H 3 = 3; 2 x C = 4` keeps its Harm 4 floor and STILL blocks.
     - Verify `tests/test_leaninstr_room.py::test_19_the_coordinator_and_builder_guides_keep_room` and `tests/test_short_brief.py` pass with the new repair-round guidance in `brief.md`.

3. Update `src/forge/state/score.py` and `src/forge/review.py` (keeping `src/forge/review.py` at or under 1,200 lines):
   - Add `score.event_finding(finding, number, result)` in `src/forge/state/score.py` and call it from `review.py` when recording `"review result"` events in `.git/forge/events.jsonl` (replacing the 3-line inline dict comprehension at `review.py:1089-1091` with a 1-line call so `review.py` actually shrinks by 2 lines!).
   - Each recorded finding entry keeps `title`, `priority`, and `file`, and adds:
     - `gain`, `work`, `harm` (integers, included whenever `score.of(finding)` is present);
     - `disposition`: one of `"blocked"` (if `(number, finding)` is in blocking findings), `"dismissed"` (if dismissed in `result["dismissals"]`), `"split"` (if `score.split(finding)`), `"pending"` (if `score.pending(finding)`), `"follow_up"` (if `finding.get("follow_up")` or `score.RARE.search(finding.get("body", ""))` or `score.bar(scores) == "follow-up"`), or `"lived_with"` (otherwise);
     - `follow_up_reason` (string, included when `finding.get("follow_up")` is set).
   - Prove via subprocess tests in `tests/test_simplicity_enforcement.py`:
     - `forge close` writes `gain`, `work`, `harm`, `disposition`, and `follow_up_reason` (when applicable) to `.git/forge/events.jsonl` across blocked P1 `Simpler:`, auto-demoted `Adds work:` (`follow_up`), dismissed, and advisory P2 `Simpler:` (`lived_with`) findings.
     - `forge board --json` continues reading repositories with a mix of pre-upgrade review events (missing `gain`/`work`/`harm`/`disposition`) and new review events cleanly.

4. New and existing client delivery:
   - New client repositories initialized via `forge init` and adopted repos receive the updated `review.md` / `brief.md` rules and review-event recording automatically from the installed Forge package (no new settings or config files needed; `skill.md` needs no edits because no CLI commands, flags, settings, or coordinator steps change).
   - Existing client repositories upgraded to the installed Forge release continue reading pre-upgrade `.git/forge/events.jsonl` cleanly and apply the updated `Simpler:`, `Adds work:`, and event-disposition behavior on post-upgrade reviews.
   - Verify new-repo delivery in `tests/test_simplicity_enforcement.py` and extend `tests/test_upgrade_to_installed_release.py` in task `EVENTS` to prove an upgraded repository keeps reading legacy review events while recording `gain`/`work`/`harm`/`disposition` and enforcing `Simpler:` / `Adds work:` on a post-upgrade close.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RULES | Enforce simplicity and added-work rules | Make concrete P1 `Simpler:` eligible to block (including repair rounds), enforce `F x H >= 2 x C` on unfloored `Adds work:` findings in `score.py`/`review.py`, and add repair smallest-fix reuse guidance to `brief.md` within byte limits. | 1, 2, 4 | `src/forge/templates/review.md`, `src/forge/templates/brief.md`, `src/forge/autoreview.py`, `src/forge/state/score.py`, `src/forge/review.py`, `tests/test_simplicity_enforcement.py` | `tests/test_simplicity_enforcement.py`, `tests/test_leaninstr_room.py`, `tests/test_short_brief.py`, `tests/test_score.py` | none | no | |
| EVENTS | Record finding scores and dispositions | Record `gain`, `work`, `harm`, `disposition`, and `follow_up_reason` on `"review result"` events via `score.event_finding`, preserve legacy event compatibility, and add installed-release upgrade coverage. | 3, 4 | `src/forge/state/score.py`, `src/forge/review.py`, `tests/test_simplicity_enforcement.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_simplicity_enforcement.py`, `tests/test_upgrade_to_installed_release.py` | RULES | no | |

New moving parts: none

## Notes

- `src/forge/review.py` is currently at 1,197 lines (3 lines of headroom) and `src/forge/templates/brief.md` is at 46,462 bytes (38 bytes below the 46,500-byte room check in `test_leaninstr_room.py`). Keep all new parsing and event-serialization helpers in `src/forge/state/score.py` (233 lines) and `src/forge/autoreview.py` (235 lines), and tighten one or two verbose sentences in `src/forge/templates/brief.md` when adding the repair smallest-fix rule so `brief.md` stays safely below 46,500 bytes.
- Do not change `src/forge/templates/skill.md` or add any new CLI flags, settings, or model calls; all behavior rides on existing review and repair rounds.
- Preserve existing `Not done:` behavior for owner-approved story Done-when items and existing Security, Data loss, Migration, Constitution, shadcn, Module tables, Database, and Agents floors unconditionally.
