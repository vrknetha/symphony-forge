# Enforce simplicity in code reviews and repair rounds

3 parts · Risks: none · New moving parts: none

## What changes for you

- Code reviews check the diff's largest addition against deletion or existing code and can flag and block demonstrable, substantial over-engineering (`Simpler:`) when backed by concrete evidence, including bloat introduced during repair rounds — while keeping naming preferences, minor helpers, and existing debt advisory so reviews do not become noisy. (Source: owner request after Neon and Astra over-engineering audit, 16 Dec 2026)
- Forge enforces the `F x H >= 2 x C` simplicity rule in code on review findings that ask for added work (auto-demoting low-value defensive edge-case requests unless covered by Security, Data loss, Migration, or an owner-approved Done-when item) and instructs builders on fresh and resumed repair rounds to choose the smallest sufficient fix or reuse existing helpers. (Source: owner request after Neon and Astra over-engineering audit, 16 Dec 2026)
- Review events record each finding's Gain, Work, Harm scores and final disposition (`blocked`, `dismissed`, `split`, `pending`, `follow_up`, or `lived_with`) after close and owner choices finalize them, so teams can measure simplicity enforcement without breaking older event logs. (Source: owner request after Neon and Astra over-engineering audit, 16 Dec 2026)
- New client repositories receive the updated review rules, coordinator and builder guides, and event recording at setup and adoption, and existing client repositories receive them on normal upgrade. (Source: Forge upgrade rule)

## Why

An audit of 268 recent code reviews (429 findings) and all 1,783 historical item records (524 findings) found that `Simpler:` was raised only once in recent reviews (0.2%) and blocked 0 merges across all history, while `Not needed:` was never raised (0.0%). `review.md` currently forces `Simpler:` to non-blocking P2, repair-review rules and the round limit demote new simplicity findings, resumed repair briefs miss `brief.md`, and `score.py` never checks the `F x H >= 2 x C` math on `Adds work:` findings — allowing review rounds to push rare defensive additions while never blocking unnecessary complexity.

## Done when

1. **Code reviews can flag and block demonstrable, substantial over-engineering (`Simpler:`) with concrete evidence, including when introduced during a repair round or at the review round limit, while keeping minor style preferences and existing debt non-blocking, and both fresh and resumed repair briefs require choosing the smallest sufficient fix or reusing existing helpers.**
2. **Forge enforces `F x H >= 2 x C` in code on unfloored `Adds work:` findings (auto-demoting findings with `F x H < 2 x C` that were scored at blocking Gain to non-blocking follow-ups while keeping Gain 1–2 findings lived-with and preserving Security, Data loss, Migration, and explicit Done-when blockers).**
3. **Review events record each finding's scores and final disposition (after dismissals, declines, round limits, and owner accept/split updates) while keeping older review events readable.**
4. **New client repositories get the updated review rules, coordinator and builder guides, and event recording at setup/adoption, and existing client repositories get them on normal upgrade.**

## Risks

Risks: none

## For the builders

### Done-when details

1. **Part `SIMPLER` — Blocking P1 `Simpler:`, round-limit preservation, repair-round reviewer and builder guidance, and synced coordinator guides:**
   - **`src/forge/templates/review.md`:**
     - Under `## What counts`, add `Simplicity: demonstrable, substantial over-engineering in the diff (such as duplicating an existing helper, adding a custom parser/cache/state machine where an existing path works, dead wrappers/abstraction layers, or speculative persistence/recovery not required by Done-when) backed by concrete evidence naming the exact removable code, the simpler replacement or existing helper, the behavior preserved, and the meaningful cost avoided.`
     - Under `## Build simple`, replace the blanket P2-only rule:
       - Check the diff's largest addition against deletion or existing repo code; report a finding only when concrete evidence exists (never require a simplicity finding when none exists).
       - Report demonstrable, substantial over-engineering meeting the concrete-evidence bar as `Simpler: <what to cut> → <what replaces it>` with `Raise: Simplicity`, scored on the normal Gain/Work/Harm bar (eligible for P1 and blocking when `score.holds` is true, even when the overall feature is sourced).
       - Keep minor wrappers, naming preferences, equally valid designs, and pre-existing debt advisory (`Simpler:` scored P2 Gain 1–2, or `Simpler (existing):` P3) so reviews do not become noisy.
     - Under `## What blocks the merge`, clarify that P2/P3 `Simpler:` advice stays non-blocking while P1 `Simpler:` under `Raise: Simplicity` follows the normal Gain/Work/Harm bar.
     - Under `<!-- repair-review -->` (`review.md:548-562`), explicitly permit new P1 `Simpler:` findings under `Raise: Simplicity` alongside P0 problems and mandatory/plan checks so repair reviewers are instructed to flag repair-introduced bloat.
   - **`src/forge/autoreview.py` (`repair_findings`):**
     - Preserve blocking P1 `Simpler:` findings (`re.match(r"Simpler\s*:", title, re.I)` when `score.holds(finding)` is true and `score.severity(finding) == "P1"`) during repair rounds instead of converting them to `REPAIR_FOLLOWUP`. Keep all other new non-P0 repair findings downgraded to `REPAIR_FOLLOWUP`.
   - **`src/forge/owner_choices.py` (`review_limit`):**
     - Preserve blocking P1 `Simpler:` findings (`score.severity(f) == "P1"` and `score.identity("", f["title"])[1].startswith("simpler:")`) alongside `test_findings` at the round limit (`at_limit`) so a solo blocking `Simpler:` finding (on a fix's first review or a story part's second review) stops for an owner choice instead of silently becoming `ROUND_LIMIT_FOLLOW_UP`.
   - **`src/forge/worker.py` (`REVIEW_LOOP`) and `src/forge/templates/brief.md`:**
     - Add one concise sentence to `REVIEW_LOOP` in `src/forge/worker.py` (shared by both fresh briefs and resumed repair briefs at `worker.py:916`; keep `src/forge/worker.py` at or under 1,200 lines by folding into existing lines of `REVIEW_LOOP`) and mirror it in `src/forge/templates/brief.md` (tightening verbose prose in `brief.md` so its total size stays strictly below 46,500 bytes for `tests/test_leaninstr_room.py`): when repairing a finding, choose the smallest sufficient fix and reuse any existing helper named in the finding (or explain in the commit why the existing path cannot cover the case) rather than building a larger custom subsystem.
   - **`src/forge/templates/skill.md`, `src/forge/templates/close-reference.md`, and synced host copies:**
     - Update `src/forge/templates/skill.md:804-806` (keeping total size strictly under 61,500 bytes) so `Simpler:` notes both unnamed moving parts and demonstrable substantial over-engineering (`P1`, including on repair rounds).
     - Update `src/forge/templates/close-reference.md:26-40` so it documents that blocking P1 `Simpler:` findings stay open on repair rounds and wait for an owner choice at the review round limit alongside `Test:` findings.
     - Run `forge sync` to refresh `.claude/skills/forge/SKILL.md`, `.claude/skills/forge/close-reference.md`, `.codex/skills/forge/SKILL.md`, and `.codex/skills/forge/close-reference.md`.
   - **Tests (`tests/test_simplicity_enforcement.py`, `tests/test_phases.py`, `tests/test_leaninstr_room.py`, `tests/test_short_brief.py`, `tests/test_short_guide.py`):**
     - Update `tests/test_phases.py:71-84` to assert the updated `Simpler:` blocking/advisory contract instead of the old blanket P2 rule.
     - Subprocess tests in `tests/test_simplicity_enforcement.py`:
       - Initial review P1 `Simpler:` (`Gain 4, Work 2, Harm 3`, `Raise: Simplicity`) blocks `forge close`; advisory P2 `Simpler:` (`Gain 2, Work 1, Harm 1`) and P3 `Simpler (existing):` do not block.
       - Repair-round P1 `Simpler:` introduced while fixing an earlier finding (with no other blocker remaining) stays blocking through both `repair_findings` and `owner_choices.review_limit` (stopping for owner choice at the round limit) and the rendered second-round prompt includes the repair-round `Simpler:` instruction.
       - Both fresh and resumed worker repair briefs (`forge work` resuming an existing conversation after a blocked review) contain the smallest-fix reuse instruction.
       - `tests/test_leaninstr_room.py`, `tests/test_short_brief.py`, and `tests/test_short_guide.py` pass on the updated templates and synced guides.

2. **Part `ADDED-WORK` — Enforce `F x H >= 2 x C` on unfloored `Adds work:` findings:**
   - **`src/forge/templates/review.md`:**
     - Update `review.md:219-221` AND `<!-- added-work -->` (`review.md:525-530`) to use one aligned format that includes the raw cost: `Adds work: <what>; F <f> x H <h> = <p>; 2 x C <cost> = <doubled>` (for example, `Adds work: retry transient lookup; F 1 x H 2 = 2; 2 x C 2 = 4`).
     - Under `<!-- fix -->` and `## What blocks the merge`, clarify that extra defensive edge cases not promised by a fix's `Done when` line must be marked `Adds work: ...` rather than `Not done:`.
   - **`src/forge/state/score.py` and `src/forge/review.py` (`bound_review`, keeping `src/forge/review.py` <= 1,200 lines):**
     - In `src/forge/state/score.py`, add `added_work_value(body)` parsing:
       - New explicit format: `F <f> x H <h> = <p>; 2 x C <cost> = <doubled>` (accepting `x` or `×`, integers 1–3 for `f`, `h`, `cost`), computing `f * h` and `2 * cost` directly from the parsed integers (ignoring miscalculated `p` or `doubled`).
       - Legacy format fallback for older findings: `F <f> x H <h> = <p>; 2 x C = <doubled>` where `f`, `h` are integers 1–3 and `doubled` is in `{2, 4, 6}`, comparing `f * h < doubled`.
       - Short `Adds work: <what>` without figures returns `None` (falling through cleanly to existing `below_added_work_minimum`, preserving `tests/test_review_bar.py:38-47`).
     - Add `below_added_work_value(finding, *, migration: bool = False)` in `src/forge/state/score.py`: returns `True` only when `scores` exist, `bar(scores) in HOLD` (so Gain 1–2 findings remain `"Lived with"` as `tests/test_four_principles.py:116-132` expects, never reclassified as `follow_up`), `not holds(finding, "P0")`, no score floor applies from `normalise(..., migration=migration)`, and parsed `f * h < 2 * c`.
     - Wire `below_added_work_value` into `review.bound_review` right beside `below_added_work_minimum`, setting `finding["follow_up"] = "Adds work below F x H >= 2 x C bar."` (and clearing that reason if a later revision passes the bar). Security, Data loss, Migration-floored, P0, and approved `Not done:` findings still hold unconditionally.
   - **Tests (`tests/test_simplicity_enforcement.py`, `tests/test_score_logic.py`, `tests/test_four_principles.py`, `tests/test_review_bar.py`):**
     - Pure logic tests in `tests/test_score_logic.py` covering explicit `2 x C <cost> = <doubled>` (including miscalculated `p` or `doubled`), legacy `2 x C = <doubled>`, figureless `Adds work: <what>`, Gain 1–2 staying `lived_with`, and floored Security/Data-loss/Migration findings staying blocking.
     - Subprocess tests in `tests/test_simplicity_enforcement.py` proving `forge close` auto-demotes an unfloored P1 / Gain 4 `Adds work:` finding with `F 1 x H 2 = 6; 2 x C 2 = 4` (wrong total `6`, real `1 * 2 = 2 < 4`) to a non-blocking follow-up, keeps `F 2 x H 2 = 4; 2 x C 2 = 4` blocking, keeps a Security/Data-loss `Adds work:` finding with `F 1 x H 3 = 3; 2 x C 2 = 4` blocking, and keeps `tests/test_four_principles.py` and `tests/test_review_bar.py` passing.

3. **Part `EVENTS` — Record final finding scores and dispositions on review events + upgrade proof:**
   - **`src/forge/state/score.py`, `src/forge/review.py`, and `src/forge/close.py` (keeping `review.py` and `close.py` <= 1,200 lines by placing serialization logic in `src/forge/state/score.py`):**
     - Add `score.event_findings(result, blocking_numbers)` in `src/forge/state/score.py` producing for each finding: `title`, `priority`, `file`, optional `gain`, `work`, `harm` (when scored), `disposition` (`"blocked"`, `"dismissed"`, `"split"`, `"pending"`, `"follow_up"`, or `"lived_with"`), and optional `follow_up_reason` (when `follow_up` is set).
     - For normal close runs (non-signoff, non-failure), defer recording the `"review result"` event until `src/forge/close.py` finishes applying dismissals, worker declines, and `owner_choices.review_limit` (using the review's existing `id` or returning the recorded event ID so `result["id"]` stays populated and every normal close still writes exactly one `"review result"` event with its true final dispositions; failed reviews and sign-off reviews continue recording directly inside `review.run`).
     - When `close.py` mutates an already-saved review without running Autoreview (reused-review declines/dismissals or `--resolve accept` / `--resolve split` at `close.py:143-179`), emit a `"review disposition"` event carrying `review_id` and the updated `findings` list from `score.event_findings(...)` so reused reviews record their final owner disposition without double-counting `"review result"` events.
   - **New and upgraded client delivery (Done-when 4):**
     - Verify in `tests/test_simplicity_enforcement.py` (new repo via `forge init`) that `forge close` writes accurate final `gain`, `work`, `harm`, `disposition`, and `follow_up_reason` across blocked P1 `Simpler:`, auto-demoted `Adds work:` (`follow_up`), dismissed (`dismissed`), round-limit follow-up (`follow_up`), advisory P2 `Simpler:` (`lived_with`), and owner `--resolve accept`/`split` (`review disposition` event on reused review), and that `forge board --json` reads mixed legacy + new review events cleanly.
     - Extend `tests/test_upgrade_to_installed_release.py` to prove an existing repository upgraded to the installed release keeps reading legacy pre-upgrade `.git/forge/events.jsonl` cleanly, receives the updated `skill.md` and `close-reference.md` via `forge sync`, and enforces `Simpler:` / `Adds work:` while recording `gain`/`work`/`harm`/`disposition` on a post-upgrade close.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| SIMPLER | Block demonstrable over-engineering and guide smallest-fix repairs | Allow concrete P1 `Simpler:` to block (initial, repair review, and round limit), add smallest-fix reuse to fresh and resumed repair briefs, and update synced coordinator guides. | 1, 4 | `src/forge/templates/review.md`, `src/forge/templates/brief.md`, `src/forge/templates/skill.md`, `src/forge/templates/close-reference.md`, `.claude/skills/forge/SKILL.md`, `.claude/skills/forge/close-reference.md`, `.codex/skills/forge/SKILL.md`, `.codex/skills/forge/close-reference.md`, `src/forge/autoreview.py`, `src/forge/owner_choices.py`, `src/forge/worker.py`, `tests/test_simplicity_enforcement.py`, `tests/test_phases.py` | `tests/test_simplicity_enforcement.py`, `tests/test_phases.py`, `tests/test_leaninstr_room.py`, `tests/test_short_brief.py`, `tests/test_short_guide.py` | none | no | |
| ADDED-WORK | Enforce F x H >= 2 x C on added-work findings | Align `Adds work:` format with raw cost in `review.md` and auto-demote unfloored blocking-Gain `Adds work:` findings with `F x H < 2 x C` in `score.py` and `review.py`. | 2, 4 | `src/forge/templates/review.md`, `src/forge/state/score.py`, `src/forge/review.py`, `tests/test_simplicity_enforcement.py`, `tests/test_score_logic.py` | `tests/test_simplicity_enforcement.py`, `tests/test_score_logic.py`, `tests/test_four_principles.py`, `tests/test_review_bar.py` | SIMPLER | no | |
| EVENTS | Record final finding scores and dispositions | Record `gain`, `work`, `harm`, `disposition`, and `follow_up_reason` after close/owner finalization (plus `"review disposition"` updates for reused reviews) and prove legacy compatibility and installed-release upgrade delivery. | 3, 4 | `src/forge/state/score.py`, `src/forge/review.py`, `src/forge/close.py`, `tests/test_simplicity_enforcement.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_simplicity_enforcement.py`, `tests/test_upgrade_to_installed_release.py` | ADDED-WORK | no | |

New moving parts: none

## Notes

- Line and byte budgets: `src/forge/review.py` (1,197 lines), `src/forge/worker.py` (1,197 lines), and `src/forge/close.py` (1,194 lines) sit close to the 1,200-line ceiling; `src/forge/templates/brief.md` (46,462 bytes) sits 38 bytes below the 46,500-byte room check; `src/forge/templates/skill.md` (61,294 bytes) sits 206 bytes below the 61,500-byte ceiling. Place new parsing, classification, and event-serialization helpers in `src/forge/state/score.py` (233 lines), `src/forge/autoreview.py` (235 lines), and `src/forge/owner_choices.py` (251 lines); keep edits in `worker.py`, `review.py`, and `close.py` line-neutral or shrinking; and tighten verbose wording in `brief.md` and `skill.md` to stay safely under their ceilings.
- Choices made while answering round-1 cold-read notes:
  - **Explicit raw cost in `Adds work:` (`2 x C <cost> = <doubled>`, Notes 1 & 6):** Aligned both `review.md:219-221` and `<!-- added-work -->` (`review.md:525-530`) to include `<cost>`, recompute `f * h` and `2 * cost` independently, support legacy `2 x C = <doubled>` (`{2, 4, 6}`), and keep figureless `Adds work: <what>` on `below_added_work_minimum`.
  - **Preserve P1 `Simpler:` at round limits and in repair prompts (Notes 2 & 3):** Updated `owner_choices.review_limit`, `autoreview.repair_findings`, and `review.md` `<!-- repair-review -->` together so repair-introduced over-engineering blocks end-to-end.
  - **Record final dispositions after close/owner choices (Note 4):** Deferred normal close `"review result"` recording until after dismissals/declines/`review_limit`, and added `"review disposition"` events for `--resolve accept|split` / reused-review mutations so repeat-review event counts stay exact.
  - **Shared repair smallest-fix guidance (Note 5):** Placed the rule in `worker.py` `REVIEW_LOOP` (shared by fresh and resumed repair briefs) as well as `brief.md`.
  - **Aligned existing tests and coordinator guides (Notes 7 & 8) and split into 3 parts (`SIMPLER`, `ADDED-WORK`, `EVENTS`, Note 9):** Updated `skill.md`, `close-reference.md` (plus synced copies), and `tests/test_phases.py`, preserved `tests/test_four_principles.py` (`Lived with` for Gain 1–2) and `tests/test_review_bar.py`, and replaced `test_score.py` with `test_score_logic.py`.
