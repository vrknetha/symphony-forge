---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-24T03:36:48.455413+00:00
seconds: 158.942
read_hash: 3c8c451cba7c12f33a774190185aaea4c9fa636a
round: 2
passed: yes
doc_seen: 3c8c451cba7c12f33a774190185aaea4c9fa636a
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 5c963c540eec6cf1c26e1bd9ea59ed2c52775381
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a2a61d-0f17-7e83-bdd9-a9b660a197b7
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
read_bar: narrow
run_started_at: 2026-12-24T03:34:09.401245+00:00
run_ended_at: 2026-12-24T03:36:48.325525+00:00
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

1. Blocking: Not done: The retrospective can still contact GitHub and start background work.
   Raise: Not done
   Case: normal use - A developer runs the offline report in a checkout with finished work folders.
   `plans/FORGE-EVAL-1.md:35,81` limits the changes to the board handler and its modules. After that handler returns, `src/forge/cli.py:279–293` runs cleanup and wakes the runner. Cleanup can query GitHub at `src/forge/workflows/doctor.py:155–161`. The test environment disables the runner at `tests/conftest.py:772`. Include the command dispatcher in RETRO and bypass maintenance and runner startup for the retrospective.
   Gain 5, Work 2, Harm 3
   Disposition: keep Added `src/forge/cli.py` to RETRO so `--retro` bypasses post-command cleanup and runner startup.

2. Blocking: Not done: The proposed judge call writes files despite the read-only promise.
   Raise: Not done
   Case: normal use - A developer runs the judge with Claude or Codex.
   `plans/FORGE-EVAL-1.md:55,60` assumes disabling conversation history prevents writes. `src/forge/workflows/ask.py:109–113` writes an answer log, and `src/forge/adapters/codex.py:212–221` writes a turn log. The proposed `git status` check cannot see either under `.git/forge`. The call also permits automatic installation at `ask.py:44–56`. Give the judge a genuinely non-writing path and verify the affected files directly.
   Gain 5, Work 4, Harm 3
   Disposition: keep Passed `install_missing=False` and added `log_turn=False` on `ask.read_answer` in JUDGE, scoped promise to repo files and no auto-installs, and verified no repo or `.git/forge/` ask log writes.

3. Blocking: Unproven: item 1: Shortened merge records hide earlier rework.
   Raise: Plan gap
   Case: normal use - A long review closes cleanly after several blocking rounds.
   `plans/FORGE-EVAL-1.md:37–42,48` overlooks records containing both summarized rounds and newer events. `src/forge/workflows/time_records.py:46–75,963–999` replaces older events with counts and shortened text. Sixteen of the latest 30 merge records on `origin/main` contain summaries. One retains only round five as a review event. Count summarized and remaining reviews once each, preserve known finding totals, and identify unavailable detail. Prove this with a shortened record.
   Gain 5, Work 3, Harm 3
   Disposition: keep Specified deduplicated parsing of summarized rounds plus retained events, preserved known finding totals and unavailable detail counts, and added a shortened-record test case.

4. Blocking: The default-branch fallback can report unmerged work.
   Raise: Functional
   Case: normal use - A developer runs the report from a task branch without a remote-tracking default branch.
   `plans/FORGE-EVAL-1.md:7,35` promises default-branch history but falls back to the checked-out branch. `src/forge/git/transport.py:489–496` already provides `landed_ref()` for the remote or local default branch. Use it and test divergent local branches, including a positive `--last 1` window that skips unrelated commits.
   Gain 4, Work 2, Harm 3
   Disposition: keep Switched RETRO to `transport.landed_ref(top)` and added divergent local branch and `--last 1` tests.

5. Blocking: The judge cannot establish exact root-cause counts from its sample.
   Raise: Plan gap
   Case: normal use - A developer requests the last 60 merges or analyzes a clean window.
   `plans/FORGE-EVAL-1.md:52–53` requires three to five recurring causes with exact counts across the window from at most 40 finding lines. The latest 60 records on `origin/main` already contain 44 distinct finding titles in review events alone. Category totals cannot establish counts for causes the model groups differently. Limit cause counts to the supplied sample, disclose omissions, and allow fewer or no recurring causes.
   Gain 4, Work 1, Harm 3
   Disposition: keep Bounded judge counts to the supplied sample, disclosed `omitted_findings`, and allowed 0–5 recurring causes.

6. Blocking: The scorecard comparison can pass without a valid comparison.
   Raise: Plan gap
   Case: normal use - A candidate run stops early, omits a case, or appends a second result for a retried case.
   `plans/FORGE-EVAL-1.md:65–69` compares only matched pairs and allows exit 0 with no regressions. Empty, unmatched or duplicate case sets can therefore hide a regression. Require nonempty, unique and identical `(case, family)` sets before scoring. Refuse invalid comparisons with exit 2 and prove that refusal.
   Adds work: Validate the comparison set; F 2 x H 2 = 4; 2 x C = 2
   Gain 4, Work 2, Harm 3
   Disposition: keep Required nonempty, unique, identical `(case, family)` sets in `tools/eval_rubrics.py` with exit-2 refusals and tests.

7. Blocking: RETRO does not define the interface JUDGE needs.
   Raise: Plan gap
   Case: normal use - The judge builder starts after the deterministic report merges.
   `plans/FORGE-EVAL-1.md:38–42,52,81–82` first names `retro.analyze()` and the model/effort breakdown in JUDGE, which cannot edit `retro.py`. RETRO also assigns itself a `--judge` refusal before JUDGE introduces that flag. Pin the function arguments, returned fields, model/effort aggregation and flag ownership in RETRO. Give the shared board wiring one owner and retain the dependency for the actual analysis.
   Gain 4, Work 2, Harm 2
   Disposition: keep Pinned `retro.analyze()`/`format_text()` contract and `models` output in RETRO and kept `--judge` flag ownership in JUDGE.

8. Blocking: The first pull request adds command options without the required shipped guidance.
   Raise: Gate
   Case: normal use - RETRO reaches review before JUDGE begins.
   `plans/FORGE-EVAL-1.md:81–82` gives all guide updates to the later task. `AGENTS.md:53` requires matching guidance for changed command options in the change that introduces them. Give RETRO its own retrospective guidance and let JUDGE extend it. The plan already permits these guide paths to be shared at `src/forge/templates/plan-reference.md:144–147`.
   Gain 4, Work 2, Harm 2
   Disposition: keep Added shipped guide paths to RETRO for `--retro`/`--last` and let JUDGE extend them for `--judge`.

9. Advisory: Unproven: item 1: A clean review can contain findings.
   Raise: Test
   `plans/FORGE-EVAL-1.md:39,48` does not distinguish an empty review from one containing only nonblocking findings in its test cases. `src/forge/state/score.py:326–350` records clean reviews with dismissed or follow-up findings, including P1 findings. The planned tests would pass if every finding disqualified a first-pass merge. Include a clean review with a nonblocking finding and assert both its clean status and its category count.
   Gain 3, Work 2, Harm 3

10. Advisory: Unproven: item 2: A failed judge gives the wrong retry instruction.
   Raise: Plan gap
   `plans/FORGE-EVAL-1.md:55–61` covers successful and empty runs only. `src/forge/workflows/ask.py:65–68,89–102` directs a failed turn to repeat `forge ask` with the same question. The retrospective constructs that question internally. Specify a failed judge's exit status and retry instruction using the original board command, and exercise a failed model turn.
   Gain 3, Work 2, Harm 3

11. Advisory: Unproven: item 3: The malformed-scorecard test covers only an unknown rubric.
   Raise: Test
   `plans/FORGE-EVAL-1.md:65–69` requires both JSON and JSONL input and rejects missing rubrics, invalid verdicts and unreadable JSON. A comparator accepting incomplete scorecards or ignoring a malformed JSONL row would pass the proposed test. Exercise both input formats and the promised validation failures through the command.
   Gain 3, Work 2, Harm 3

## Round 2

12. Disputed keep 2: The judge still creates conversation records and logs through the agent drivers.
   Raise: Plan gap
   Case: normal use - A developer runs the judge with Claude or Antigravity.
   `plans/FORGE-EVAL-1.md:60,66,89` limits logging changes to `ask.py`. Claude independently writes a session record, turn log and SDK output at `src/forge/workflows/sdk_read.py:40–63,91–95`. Antigravity opens the work log at `src/forge/workflows/antigravity.py:514–524` and `src/forge/adapters/antigravity.py:104`. The new `log_turn=False` cannot prevent these writes. Include the affected drivers in scope or explicitly narrow the guarantee and test to distinguish permitted driver records from saved conversations and answer logs.
   Gain 4, Work 4, Harm 3
   Disposition: keep - must prove all: add a test that proves it

13. Disputed keep 3: Folded review counts can differ from the numbered round range.
   Raise: Plan gap
   Case: normal use - Several earlier reviews are compressed into one summary entry.
   `plans/FORGE-EVAL-1.md:42,53` relies on round numbers to deduplicate reviews. `src/forge/workflows/time_records.py:52–75` preserves a separate `reviews` count and permits entries with no review. One of the latest 30 merged records on `origin/main` has seven reviews in a summary labelled `Rounds 1–6`. Counting the range loses a review. Use the recorded review count for folded entries, exclude worker-only entries and prove both in the shortened-record test.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

14. Advisory: Unproven: item 1: A failed first review followed by a clean retry can inflate the first-pass clean rate.
   Raise: Functional
   `plans/FORGE-EVAL-1.md:44,53` specifies blocking outcomes and CI failures but omits failed review attempts. `src/forge/workflows/close.py:496–501` records `failed` separately from `blocked`. Two of the latest 30 merged records on `origin/main` have a failed first review followed by a clean second review and passing CI. Require a successful first review for first-pass credit and exercise this sequence.
   Gain 3, Work 2, Harm 3

15. Advisory: Unproven: item 1: Shortened records can conceal CI failures even when the review count is known.
   Raise: Plan gap
   `plans/FORGE-EVAL-1.md:39–44,53` provides an unavailable-detail count for findings but treats CI failure totals as complete. `src/forge/workflows/time_records.py:62–75,480–482` drops individual CI outcomes when folding rounds and hides intermediate outcomes after three retries. Four of the latest 30 merged records have folded ranges containing CI wait time. Report known CI failures as a lower bound when outcomes are unavailable and exercise a folded CI history.
   Gain 3, Work 2, Harm 3

16. Advisory: Unproven: item 1: The proposed offline test cannot detect a runner wake-up.
   Raise: Test
   `plans/FORGE-EVAL-1.md:53` checks GitHub calls and finished work folders. `tests/conftest.py:772` disables runner startup independently. `src/forge/workflows/runner_env.py:101–125` returns immediately under that setting, so restoring the unconditional wake call would still pass. Enable the runner in an isolated test environment and assert that the retrospective neither starts it nor signals an existing runner.
   Gain 3, Work 2, Harm 3

17. Advisory: Unproven: item 2: The judge tests do not exercise the missing-SDK refusal.
   Raise: Test
   `plans/FORGE-EVAL-1.md:60,66–67` promises no automatic installation but tests an available driver and a failed model turn. `src/forge/workflows/ask.py:44–56` defaults to installing a missing SDK before any turn starts. Omitting `install_missing=False` would pass both tests. Exercise a missing SDK and assert a clear refusal, the judge retry command and zero installation attempts.
   Gain 3, Work 2, Harm 3
