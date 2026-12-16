---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-16T17:37:54.032307+00:00
seconds: 58.586
read_hash: d9ec4c82a6c89002b8413cb9397fe867328c2e29
round: 3
passed: yes
doc_seen: d9ec4c82a6c89002b8413cb9397fe867328c2e29
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: f8dd892e7e8440b8f98cd591883bc36b081587c8
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a27fe2-d935-70b3-adf8-a25f5a0a5ab7
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
read_bar: narrow
run_started_at: 2026-12-16T17:36:55.294456+00:00
run_ended_at: 2026-12-16T17:37:53.864706+00:00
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

1. Blocking: The added-work formula does not supply the cost needed to verify its arithmetic.
   Raise: Plan gap
   Case: normal use - A reviewer reports `F 2 x H 2 = 4; 2 x C = 4` but calculated the cost incorrectly.
   `plans/FORGE-SIMPLICITY-1.md:49` requires computing both totals independently. The format in `src/forge/templates/review.md:219–221` supplies only the doubled cost. Include the raw cost, for example `2 x C 2 = 4`, and define how existing findings using the old format are handled.
   Gain 5, Work 2, Harm 3
   Disposition: keep - amended the plan to require `2 x C <cost> = <doubled>` in `review.md`, recompute both sides from `F`, `H`, and `<cost>`, and accept the legacy `2 x C = <doubled>` form (`doubled` in `{2, 4, 6}`) for existing findings.

2. Blocking: The round limit still prevents the promised repair-round simplicity blocker.
   Raise: Functional
   Case: normal use - A story's second review finds newly duplicated code scored Gain 4, Work 2, Harm 3.
   `src/forge/owner_choices.py:29–40` converts this finding into a follow-up at the two-round limit, even after the proposed change to `repair_findings`. Fixes reach that limit on their first review. `plans/FORGE-SIMPLICITY-1.md:40–43` requires the finding to block close but omits this second decision. Define the exception at the round limit and prove it with no other blocker present.
   Gain 5, Work 3, Harm 3
   Disposition: keep - added `src/forge/owner_choices.py` to `SIMPLER` so blocking P1 `Simpler:` findings are preserved alongside `Test:` findings at the round limit (requiring an owner choice instead of converting to `ROUND_LIMIT_FOLLOW_UP`), with a solo-blocker round-limit test.

3. Blocking: The repair reviewer is still instructed to leave out new simplicity findings.
   Raise: Not done
   Case: normal use - A repair introduces a custom parser where an existing helper works.
   `src/forge/templates/review.md:548–562` restricts new repair findings to P0 problems and mandatory or listed plan checks. `src/forge/review.py:528–533` appends these instructions after the general rules. The changes at `plans/FORGE-SIMPLICITY-1.md:33–45` leave that restriction intact. Update the repair instructions and check the rendered second-round prompt.
   Gain 5, Work 2, Harm 3
   Disposition: keep - amended `SIMPLER` to update `<!-- repair-review -->` (`review.md:548-562`) to explicitly permit new P1 `Simpler:` findings under `Raise: Simplicity` and verify the rendered second-round prompt in `tests/test_simplicity_enforcement.py`.

4. Blocking: Review events are written before Forge decides the final disposition.
   Raise: Functional
   Case: normal use - A developer dismisses a finding with evidence, or close turns an ordinary blocker into a follow-up at the round limit.
   `src/forge/review.py:1085–1091` writes the event before `src/forge/close.py:492–505` applies dismissals, declines and round limits. Owner splits and acceptances also change saved reviews at `src/forge/close.py:143–179` without requiring another review. The serializer at `plans/FORGE-SIMPLICITY-1.md:64–70` can therefore record `blocked` for a finding that close has released. Record the final decision and cover changes to reused reviews.
   Gain 5, Work 3, Harm 3
   Disposition: keep - amended `EVENTS` (adding `src/forge/close.py` to Scope) to record the `"review result"` event for normal closes after dismissals, declines, and `owner_choices.review_limit` finalize dispositions (keeping sign-off/failure recording in `review.py`), and to emit a `"review disposition"` update event when `--resolve accept|split` or reused-review declines/dismissals update a saved review without re-running Autoreview.

5. Blocking: Resumed builders can miss the new repair guidance entirely.
   Raise: Not done
   Case: normal use - Forge resumes the builder's original conversation after a blocked review.
   `src/forge/worker.py:385–393,887–932` constructs a shorter repair brief and returns before loading `brief.md`. The original brief also excludes the conditional repair section at `src/forge/templates/brief.md:367–390` when there are no findings. Put the rule in instructions shared by both paths and verify the resumed builder receives it. The size checks named at `plans/FORGE-SIMPLICITY-1.md:61` cannot prove this.
   Gain 5, Work 2, Harm 3
   Disposition: keep - amended `SIMPLER` (adding `src/forge/worker.py` to Scope, staying <= 1,200 lines) to place the smallest-fix reuse instruction in shared `REVIEW_LOOP` (delivered to both fresh and resumed repair briefs) as well as `brief.md`, with a test proving resumed repair briefs include it.

6. Blocking: The added-work rule can be bypassed by following Forge's own instructions.
   Raise: Plan gap
   Case: normal use - A repository sets `added_work_min_gain` and its reviewer reports `Adds work: retry the upload` without the arithmetic.
   `src/forge/review.py:523–525` appends `src/forge/templates/review.md:525–530`, which requests exactly that shorter form. `tests/test_review_bar.py:38–47` exercises it. The strict parser at `plans/FORGE-SIMPLICITY-1.md:49–54` cannot evaluate it. Align both prompt sections and specify what happens when a new finding omits the required figures.
   Gain 4, Work 2, Harm 3
   Disposition: keep - amended `ADDED-WORK` to align `<!-- added-work -->` (`review.md:525-530`) with the full `Adds work: <what>; F <f> x H <h> = <p>; 2 x C <cost> = <doubled>` format while explicitly specifying that an unfloored `Adds work:` finding without figures continues to use `below_added_work_minimum` (preserving `tests/test_review_bar.py`).

7. Blocking: The proposed tests leave existing assertions that contradict the new rules.
   Raise: Test
   Case: normal use - The full test suite runs after the review template and added-work classification change.
   `tests/test_phases.py:71–84` requires the blanket P2 instruction being removed. `tests/test_four_principles.py:116–132` requires a below-value finding under `Lived with`, while the plan requires `follow_up` and `src/forge/pr_block.py:121–134` separates those outcomes. Update these existing tests in RULES and include them in its Tests cell. The listed `tests/test_score.py` is absent. Existing pure scoring tests are in `tests/test_score_logic.py:1–15`.
   Gain 4, Work 2, Harm 2
   Disposition: keep - updated task Tests to name `tests/test_phases.py`, `tests/test_four_principles.py`, `tests/test_review_bar.py`, and `tests/test_score_logic.py`; kept Gain 1-2 below-value `Adds work:` findings under `Lived with` (`test_four_principles.py`) while auto-demoting Gain >= 3 `Adds work:` findings with `f * h < 2 * c` to `follow_up`.

8. Blocking: The coordinator guide will contradict the review rules delivered to clients.
   Raise: Not done
   Case: normal use - A coordinator checks whether a substantial duplication finding can block a repair.
   `src/forge/templates/skill.md:804–806` permits P1 simplicity findings only for unnamed moving parts. `src/forge/templates/close-reference.md:34–40` says new findings below P0 become repair follow-ups. `plans/FORGE-SIMPLICITY-1.md:74,90` explicitly prohibits updating the first guide and omits the second. Update both descriptions to match the new blocking rule.
   Gain 4, Work 2, Harm 2
   Disposition: keep - amended `SIMPLER` to update `src/forge/templates/skill.md:804-806` (staying under 61,500 bytes), `src/forge/templates/close-reference.md:26-40`, and synced `.claude/` and `.codex/` copies via `forge sync`.

9. Advisory: Split: RULES → simplicity review and repair guidance, then added-work scoring.
   Raise: Plan gap
   `plans/FORGE-SIMPLICITY-1.md:82` combines two independently demonstrable outcomes. A repair can block unnecessary complexity without changing added-work arithmetic, and the arithmetic can demote a defensive request without changing repair reviews. Give each outcome its own command-level proof and order the parts through their shared review files.
   Gain 3, Work 2, Harm 2

## Round 2

10. Disputed keep 7: The new raw-cost format breaks an existing prompt assertion.
    Raise: Test
    Case: normal use - The added-work task runs its listed tests.
    `plans/FORGE-SIMPLICITY-1.md:60,71` changes the review format and requires `tests/test_four_principles.py` to pass. Lines 121–128 of that test require both the cold-read and review prompts to contain the old literal `2 x C = <c>`. Update the assertion separately for each prompt while retaining the existing low-Gain check.
    Gain 4, Work 1, Harm 2
    Disposition: keep - added `tests/test_four_principles.py` to `ADDED-WORK` Scope and explicitly updated its lines 121–128 assertion to check `2 x C = <c>` on the cold-read prompt and `2 x C <cost> = <doubled>` on the review prompt while retaining the existing low-Gain (`Lived with`) and Security-floor checks.

11. Blocking: A rare-case label can still release a finding protected by a Security or Data-loss floor.
    Raise: Data loss
    Case: rare - A reviewer reports a P1 data-loss risk during recovery, marks it `Case: rare`, and requests a safeguard below the added-work threshold.
    `plans/FORGE-SIMPLICITY-1.md:68` promises unconditional protection. `src/forge/state/score.py:144–148` returns false for rare findings before evaluating their Harm floor. `src/forge/review.py:1159–1164` then assigns a follow-up before reaching the proposed arithmetic check. Prove that a protected finding with both labels still blocks close.
    Gain 4, Work 2, Harm 4
    Disposition: keep - amended `ADDED-WORK` to add `score.floored(finding, migration=...)` and honor Security, Data loss, and Migration floors before `RARE` in `score.holds` (while preserving unfloored `Case: rare` findings such as `tests/test_two_round_limit.py:156-165`), with unit and subprocess tests proving a P1 `Raise: Data loss` + `Case: rare` + below-bar `Adds work:` finding still blocks close.

12. Advisory: Deferring review events can erase review-round numbers and finding counts.
    Raise: Functional
    `plans/FORGE-SIMPLICITY-1.md:76` moves event recording after `src/forge/close.py:496`. By then lines 468 and 480 have recorded the timing and advanced the review step. `src/forge/review.py:862–868` returns no round number when timings outnumber events. `src/forge/time_records.py:434–450` then treats the finding history as unknown. Capture the round number before recording the timing and preserve `tests/test_item_time_history.py:399–413`.
    Gain 4, Work 2, Harm 3

13. Advisory: The proposed review ID assignment can break automatic repair authorization.
    Raise: Functional
    `plans/FORGE-SIMPLICITY-1.md:76` allows assigning the review ID from the event recorded after `review_limit`. However, `src/forge/owner_choices.py:43–52` already reads `result["id"]` when granting an automatic repair round. Establish the same ID before that call and retain it on the event. `tests/test_standing_review_policy.py:17–50` exercises this path.
    Gain 4, Work 2, Harm 3

14. Advisory: A corrected added-work calculation can remain dismissed by an earlier review.
    Raise: Functional
    `plans/FORGE-SIMPLICITY-1.md:68` requires clearing the reason when a later revision passes the threshold. `src/forge/review_history.py:118–122` records the earlier follow-up as settled, and `src/forge/review.py:1061–1068,1171–1177` carries that dismissal forward. Its removal rule recognizes only the existing minimum-Gain reason. Cover a repeated finding whose corrected figures now justify blocking.
    Gain 3, Work 2, Harm 3

15. Advisory: The event contract leaves owner acceptance ambiguous.
    Raise: Plan gap
    `plans/FORGE-SIMPLICITY-1.md:75–79` requires an updated event after acceptance without specifying its disposition. `src/forge/close.py:170–176` stores acceptance as a dismissal, while `src/forge/state/score.py:205–218` records it as a follow-up in Known issues. Specify which disposition the event reports and assert that exact value in the acceptance test.
    Gain 3, Work 1, Harm 2

16. Advisory: Split: SIMPLER → blocking simplicity reviews and smallest-fix builder guidance.
    Raise: Plan gap
    `plans/FORGE-SIMPLICITY-1.md:43–55,86` combines two independently demonstrable outcomes. Reviewers can block excessive complexity without changing builder instructions. Builders can receive the reuse rule without changing merge decisions. The proposed tests already demonstrate these outcomes separately.
    Gain 2, Work 2, Harm 1

## Round 3

17. Disputed keep 11: A migration finding already scored Harm 4 can still be released as rare.
    Raise: Functional
    Case: rare - A reviewer assigns Harm 4 to a P1 finding about a migration the branch changes and marks the case rare.
    `plans/FORGE-SIMPLICITY-1.md:67–68` relies on a floor marker or an explicit migration flag. `src/forge/autoreview.py:208–218` skips findings already scored Harm 4 or higher, and `src/forge/state/score.py:53–54` adds the marker only when raising Harm. The proposed `floored(finding)` call therefore misses this protected finding. Preserve the migration decision even when Harm needs no adjustment and prove it through close.
    Gain 4, Work 2, Harm 4
    Disposition: keep - amended `ADDED-WORK` (adding `src/forge/autoreview.py` to Scope) to persist `finding["migration_floor"] = True` in `autoreview._finding` and `autoreview.migration_floor` whenever the branch changes a migration and the finding mentions a migration (even when already scored Harm 4+), clear it when the migration edit is reverted, honor `finding.get("migration_floor")` in `score.floored`, and prove it via `forge close`.

18. Disputed keep 11: Previously saved rare-case follow-ups bypass the new protection after upgrade.
    Raise: Data loss
    Case: rare - An upgraded repository reuses a review containing a P1 data-loss finding previously classified as `Rare case outside normal use`.
    `src/forge/close.py:346–347` reclassifies the saved review. `src/forge/state/score.py:146–147` returns false when `follow_up` is already set, independently of the proposed rare-case change. `src/forge/review.py:1130–1133` therefore cannot clear the old reason. Recheck automatic rare-case follow-ups against the protected floors while preserving explicit owner decisions.
    Gain 4, Work 2, Harm 4
    Disposition: keep - amended `ADDED-WORK` to clear an automatic `follow_up == score.RARE_REASON` ("Rare case outside normal use") and carried `known: Rare case outside normal use` dismissal on any floored finding in `review.bound_review` before `score.holds(finding, "P0")` (preserving explicit owner accepts, splits, and declines), with a reused-review close test proving it blocks.

19. Advisory: The corrected-figures test conflicts with the existing round limit.
    Raise: Test
    `plans/FORGE-SIMPLICITY-1.md:74` requires a repeated ordinary Gain 4 finding to block close on a later review. `src/forge/owner_choices.py:28–40` converts that finding to a follow-up on a fix's first blocking review or a story part's second review. Prove that the old dismissal clears and the normal round-limit rule applies. Use an initial story review to prove that passing figures can block.
    Gain 3, Work 2, Harm 2

20. Advisory: The event instructions require fields that the current review event does not contain.
    Raise: Plan gap
    `plans/FORGE-SIMPLICITY-1.md:82` calls `cause`, `after_clean` and `mechanical=False` existing fields. `src/forge/review.py:1086–1091` records none of them, and `src/forge/event_log.py:35–42` supplies none automatically. Remove those requirements and preserve the actual existing fields.
    Gain 2, Work 1, Harm 1
