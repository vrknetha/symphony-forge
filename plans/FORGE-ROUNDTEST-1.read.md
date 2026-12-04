---
reader: claude (claude-sonnet-5-5)
read_at: 2026-12-04T03:28:59.075694+00:00
seconds: 7.073
read_hash: 3799518e2ef6af18dfe1dac2310e541a38a11f60
round: 2
passed: yes
doc_seen: 3799518e2ef6af18dfe1dac2310e541a38a11f60
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: b1c20b0592e78d504889f8d14b16b9f7c5431cd6
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session: 4700df5a-9904-4d55-9758-7961b3ba2746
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

1. Blocking: In local-test repos, the plan swaps the builder's full-change test run for the 120-second round check, so the builder no longer checks earlier rounds or the incoming merge, and close cannot reuse a passed run.
   Raise: Plan gap. Today the local test step (`src/forge/worker.py:50-58`) has the builder run bare `forge test` over the whole change against the merge base, with no time limit, then rerun what failed and commit the fixes. That run writes a passed record (`src/forge/review.py:654-657`), and close's local run reuses it (`review.py:547-560`).
   The Note says the bounded check "replaces the worker's old end-of-round test instruction" for local-test and CI-test repos alike. Done when 1 and Done when 2 limit that check to this round's files and 120 seconds. Item 4 also keeps the round result out of the reusable records.
   The effect in local-test repos:
   - Failures from earlier rounds or from the default-branch merge now first show up at close, which adds a repair round.
   - A repo whose setup takes longer than 120 seconds gets no builder-side test run at all.
   - Close can no longer skip its test run, so the tests now run twice for each item.
   The Why figures come from Forge's own repo, which is a CI-test repo (`forge.toml:9`). The plan does not say whether local-test repos keep bare `forge test`, and Done when 4 covers only CI.
   Case: normal use - a builder in a local-test repo repairs round 2 after the default branch moved.
   Gain 4, Work 1, Harm 3
   Disposition: cut Limit the new builder check to CI-test repos. Local-test repos keep bare `forge test` across the whole change, and close can still reuse the passed result.

2. Blocking: When the default-branch merge conflicts, the round start point is recorded by the worker, but the plan never says where, so Forge's commit reminder cannot use the same start point.
   Raise: Plan gap. When the merge conflicts, `prepare` aborts it and tells the worker to do the merge itself (`src/forge/worker.py:159-166`). So the only start point Forge holds is the commit from before the merge.
   Done when 3 says "the worker records the base just after committing the resolution" and also says "the commit reminder uses this round's start point too". But `commit_nudge` (`worker.py:784-790`) is built by Forge, and the plan names no file, output line or format that Forge could read the worker's recorded base from.
   With the pre-merge start point, the reminder's `forge test --round` would select everything the default branch brought in. That breaks "keeps … the incoming merge out of selection" and makes a timeout likely. The test for Done when 3 covers an incoming change but not a conflict.
   Case: normal use - two parallel parts edit the same file, and the round's merge of origin/main stops on a conflict.
   Gain 3, Work 2, Harm 2
   Disposition: keep - below the bar (follow-up)

3. Advisory: The plan does not say what `forge test --round` does when the checkout has uncommitted changes.
   Raise: Plan gap. Done when 1 defines selection only "in a clean checkout". The existing picker counts uncommitted and untracked files as changed (`src/forge/fasttest.py:399-400`). Done when 1 does not say whether the round check should do the same, refuse, or ignore them, and no test covers it.
   This case is realistic: the commit reminder exists because builders end turns with work left uncommitted (`worker.py:75-77`).
   Gain 2, Work 1, Harm 1

4. Advisory: In repos with `test_select = "small"`, which includes Forge itself, the round check cannot catch the second failure type the Why names: existing tests broken by removed names or arguments.
   Raise: Plan gap. Small selection keeps only changed test files, Proof list tests and the basic tests (`src/forge/fasttest.py:415-417`, `fasttest.py:961-964`), and Forge's own `forge.toml:10` sets `small`. If a builder removes a name in `src/forge/x.py` and does not touch the test that uses it, the round selects nothing related, so the failure still first shows up in review or the nightly run.
   Done when 1 is met as written, but the Why's second sentence stays unaddressed for the repo the figures were measured on.
   Gain 2, Work 1, Harm 1

## Round 2

No findings.
