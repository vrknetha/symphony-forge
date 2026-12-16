---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-15T09:55:41.158778+00:00
seconds: 66.302
read_hash: 6e11a8d741d59973dc72caa52253d86911fdf991
round: 2
passed: yes
doc_seen: 6e11a8d741d59973dc72caa52253d86911fdf991
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 4d9fff1563d11029e2281148567536b40611a458
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a2791b-310c-7ef3-aaf8-b1dcff836f0b
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
read_bar: narrow
run_started_at: 2026-12-15T09:54:33.995895+00:00
run_ended_at: 2026-12-15T09:55:40.261417+00:00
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

1. Blocking: Comparing the last reviewed commit with HEAD can report the wrong cause.
   Raise: Functional
   Case: normal use - A clean review survives a merge from main, then the worker changes only the proof.
   `src/forge/close.py:385–392` updates the saved fingerprints while retaining the original review commit. The comparison in `plans/FORGE-REVIEWCAUSE-1.md:40–46` can therefore blame product changes already accepted from main. Also, `src/forge/review.py:195–201` reads live requirements that the old commit cannot reconstruct. Preserve the relevant comparison inputs when reuse is refreshed and test both cases.
   Gain 5, Work 3, Harm 3
   Disposition: keep Amended the plan to save per-component `review_inputs` digests (including live requirements) on review and on reuse refresh at `close.py:385–392`, and added tests for both base-only merges followed by a proof edit and live requirement edits.

2. Blocking: The plan mistakes the automatic merge setting for a reviewer switch.
   Raise: Plan gap
   Case: normal use - A person chooses another reviewer while closing an edited item.
   `src/forge/close.py:103–104` defines `switch` as the fix that enables automatic merging. Lines 295–299 save `--reviewer` separately, and lines 362–382 do not invalidate reuse because the reviewer changed. The cause at `plans/FORGE-REVIEWCAUSE-1.md:37` would misreport why the review ran and leaves the automatic merge check unnamed. Distinguish the two without changing reuse.
   Gain 4, Work 2, Harm 3
   Disposition: cut Removed the mistaken `reviewer switched` cause, named `switch` accurately as `automatic merge check`, and added a test covering both without changing reuse.

3. Blocking: The first model review after a named skip has no applicable cause.
   Raise: Plan gap
   Case: normal use - A person skips review, then the worker edits product code and closes again.
   `src/forge/review_skip.py:385–389` still recognizes the valid skip. `src/forge/close.py:455` runs a full review after the edit. The prior review exists, is mechanical, and has no mechanical problem. None of the conditions at `plans/FORGE-REVIEWCAUSE-1.md:31–47` covers this case. Define its cause and prove it with the journey at `tests/test_reviewchoice_skip.py:184–200`.
   Gain 4, Work 2, Harm 3
   Disposition: keep Added `changes after skipped review` to the cause list and specified a test following the journey in `tests/test_reviewchoice_skip.py:184–200`.

4. Blocking: A failed review leaves the next attempt without a defined cause.
   Raise: Plan gap
   Case: normal use - The first reviewer fails to finish and the worker retries close without editing anything.
   `src/forge/review_retry.py:313–315` refuses the failed attempt. `src/forge/close.py:459–463` records the failure before the saved review is updated at lines 499–506. The retry has a recorded predecessor but no saved review to compare. The closed list at `plans/FORGE-REVIEWCAUSE-1.md:30–47` provides no retry cause. Define it and test that a failure also breaks a sequence of clean reviews.
   Gain 4, Work 2, Harm 3
   Disposition: keep Added `retry after failed review` detected from the immediately preceding failed close review event and required tests proving a failure breaks a clean-review sequence.

5. Blocking: Earlier mechanical reviews can inflate the repeat count after upgrade.
   Raise: Functional
   Case: normal use - An upgrade passes automatically, then a hand edit requires a model review.
   `src/forge/close.py:445–452` saves `mechanical` on the item but omits it from the event. An automatic upgrade event can look identical to a clean model review. `tests/test_upgrade_skips_model_review.py:50–62` demonstrates this sequence. Also, plan lines 48 and 58 disagree on whether an intervening mechanical review breaks the sequence. Use one immediate-predecessor rule and specify how to handle older entries whose review type cannot be established.
   Gain 5, Work 3, Harm 3
   Disposition: keep Standardized one immediate-predecessor rule across close and board, added explicit `mechanical` on every close `review result` event, and required legacy inference to confirm model reviews via `timings.jsonl` `model` entries while excluding ambiguous older transitions.

6. Blocking: The board can count client sign-off reviews as repeated close reviews.
   Raise: Functional
   Case: normal use - Customer answers change after a clean prototype review and sign-off runs again.
   `src/forge/records.py:577–578` calls the same review function that writes `review result` at `src/forge/review.py:1084–1089`. `tests/test_signoff_reuse.py:72–116` proves that sign-off can run twice. The inference at `plans/FORGE-REVIEWCAUSE-1.md:58` would count that second review as unattributed. Exclude sign-off from the close summary and prove the exclusion.
   Gain 4, Work 2, Harm 3
   Disposition: keep Marked sign-off review events with `signoff: True`, excluded both `signoff: True` and `item == "client-signoff"` from `review_repeats`, and added a test proving exclusion.

7. Advisory: Unproven: item 2: Review duration includes time waiting for a reviewer.
   Raise: Test
   Case: normal use - A repeat review waits for an available machine slot.
   `src/forge/close.py:430–463` measures the entire attempt. `tests/test_legacy_history_and_review_queue.py:62–75` demonstrates a 65-second timing row containing only 5 seconds of review. The existing board separates those times at `src/forge/time_records.py:495–501`. Plan lines 62–65 would allow the summary to report all 65 seconds as review time. Use the existing distinction and verify the result.
   Gain 3, Work 3, Harm 3

8. Advisory: Split: CAUSE → Record review causes and Summarize repeat reviews.
   Raise: Plan gap
   `plans/FORGE-REVIEWCAUSE-1.md:75` combines two independently demonstrable outcomes. Close can print and record causes before the board consumes them. `src/forge/close.py:443–463` and `src/forge/board.py:827–848` are separate delivery points. Let the first task define the recorded fields and the second depend on them, including the upgrade coverage.
   Gain 3, Work 2, Harm 2

## Round 2

9. Disputed keep 5: The first review after upgrade loses a confirmed clean predecessor.
   Raise: Functional
   Case: normal use - A clean AI review runs before upgrade and a product edit triggers another review immediately afterward.
   `src/forge/review.py:1084–1089` writes no `mechanical` field on earlier model reviews. Plan line 52 therefore sets `after_clean` to false, and line 65 requires the board to trust it. The timing evidence accepted at line 66 is never consulted for this transition. Apply the same legacy confirmation rule when close reads its predecessor and test this upgrade boundary.
   Gain 4, Work 2, Harm 3
   Disposition: keep Amended the plan so close applies the same legacy `timings.jsonl` `model` confirmation rule when reading a pre-upgrade predecessor without `mechanical`, and added a test for this upgrade boundary.
   Disposition: keep - must prove all: add a test that proves it

10. Disputed keep 1: The merge command refreshes review fingerprints outside the planned scope.
   Raise: Plan gap
   Case: normal use - Main absorbs a reviewed product change, Forge merges main into the branch, checks fail, and the worker changes only the proof before closing again.
   `src/forge/merge.py:330–335` saves updated fingerprints before waiting for checks at lines 342–347. Neither task at plan lines 82–83 includes this file. The newly saved comparison inputs can therefore remain stale despite the requirement to refresh them every time. Include this refresh path in RECORD and prove that the subsequent proof edit receives the correct cause.
   Gain 3, Work 3, Harm 3
   Disposition: keep Added `src/forge/merge.py` to `RECORD` Scope, required `merge.py:330–335` to refresh `review_inputs` alongside saved fingerprints, and added a test proving a subsequent proof edit reports the right cause.
   Disposition: keep - must prove all: add a test that proves it

11. Advisory: The prescribed close output omits the review type promised by item 1.
   Raise: Not done
   Case: normal use - A developer sees a docs-only check or a first AI review during close.
   Plan line 17 promises to print whether the review is an AI review or an automatic check. Neither output format at line 57 states the type. The existing output at `src/forge/close.py:534` uses `src/forge/review_skip.py:91–95`, which reports the outcome or named skip. Include the type in the starting line and assert it for both kinds of review.
   Gain 3, Work 2, Harm 2

12. Advisory: Unproven: item 2: Blocking and failed repeat reviews are counted separately.
   Raise: Test
   Case: normal use - A repeat review after a clean result catches a blocking problem or fails to finish.
   `src/forge/review.py:1084–1089` records blocked outcomes, while `src/forge/close.py:459–463` records failed attempts. Plan line 72 specifies no board assertion for either outcome. A summary that counts every repeat as clean could pass the listed clean-repeat examples. Verify both outcome counts overall and by cause.
   Gain 3, Work 2, Harm 3
