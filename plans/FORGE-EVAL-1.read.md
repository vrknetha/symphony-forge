---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-24T03:32:29.660495+00:00
seconds: 157.968
read_hash: d1c1685939ff6b6a9850a99c11f3daa4f8a1fca4
round: 1
passed: no
doc_seen: d1c1685939ff6b6a9850a99c11f3daa4f8a1fca4
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a2a61d-0f17-7e83-bdd9-a9b660a197b7
session:
loop_choice:
loop_reason:
read_bar: narrow
run_started_at: 2026-12-24T03:29:51.627698+00:00
run_ended_at: 2026-12-24T03:32:24.000629+00:00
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
