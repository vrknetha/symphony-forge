---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-07T02:07:03.155516+00:00
seconds: 36.387
read_hash: 21efabd13485382ddd2cad4029c4bc17f8b23465
round: 2
passed: yes
doc_seen: 21efabd13485382ddd2cad4029c4bc17f8b23465
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 8712b015afc1e942da6b662f12b17e4654d23482
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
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

1. Blocking: Hosted `workflow_dispatch` full-suite runs fail on task branches, stalling both `BASELINE` and `SUITE`
   Raise: Plan gap
   Case: normal use - A builder closes `BASELINE` or `SUITE` on its task branch and tries to dispatch two hosted full-suite runs to record the baseline or decide whether five groups passes.
   `src/forge/fullrun.py:83-92` permits `workflow_dispatch` only when `GITHUB_REF == f"refs/heads/{default}"` and `GITHUB_SHA == head`, and otherwise refuses with exit 1 (`"The full run must use the latest commit on <default>"`), enforced by `tests/test_testplace_fullrun.py:305-320`. Workers also cannot push branches or dispatch and wait on CI (`src/forge/templates/brief.md:172,186-188`).
   `BASELINE` requires dispatching two green six-group runs and saving the recorded baseline before `SUITE` edits any tests, yet `BASELINE` cannot dispatch those runs from its task branch and its Scope (`src/forge/prcheck.py`, `.github/workflows/forge.yml`) names no file where the baseline numbers, collection counts or subprocess audit are stored.
   `SUITE` likewise requires comparing two green five-group hosted runs via the same trigger against the baseline to decide whether to keep five groups or stay at six, which cannot run via `workflow_dispatch` on `SUITE`'s task branch before merge.
   Pin where the recorded baseline lives and how the default-branch measurements sequence across merges (for example, merge `BASELINE`, record its default-branch runs in a pinned path, and separate the post-merge measurement from the commit that switches `groups`).
   Gain 5, Work 2, Harm 3
   Disposition: keep - must prove after merge BASELINE (owner Forge coordinator): Record two complete six-group attempts on the default branch in the BASELINE pull request because task-branch dispatches are refused. The plan uses the same post-merge method for SUITE and puts the pre-pilot inventory in the BASELINE commit proof.

2. Blocking: Done-when item 4 contradicts Done-when detail 4 and cannot plausibly be met by `SUITE`'s Scope
   Raise: Plan gap
   Case: normal use - `SUITE` finishes every scoped edit, measures five groups, and still cannot cut median total CPU seconds by 10% while keeping slowest-group wall time flat, leaving Done-when item 4 unmet.
   Done-when item 4 promises *"Comparable full CI runs show materially lower total CPU time with fewer than six groups"*, while Done-when detail 4 requires at least 10% lower median total CPU seconds, both candidate runs below either baseline run, and slowest candidate group no slower than the slowest baseline group — and adds *"If measurements fail that check, keep six groups and record which condition remains open."* Keeping six groups contradicts Done-when item 4 and blocks review as `Not done`.
   `SUITE`'s Scope only permits `from forge.score import …`, extracts repeated pure cases from `tests/test_score_bar.py` into `tests/test_score_logic.py` while keeping all subprocess tests in `tests/test_score_bar.py`, and moves `tests/test_score_table.py` and `tests/test_review_finding_scores.py` intact with fixtures and subprocesses preserved. In `.test_durations:2627-2629`, all three parametrized cases of `test_2_only_notes_at_the_bar_hold_work_and_the_rest_are_listed` total 15.57s (`6.96s + 7.38s + 1.23s`) out of ~3,412 test cases across six groups, which cannot plausibly save 10% of full-suite CPU or offset adding ~20% more cases per group when dropping from six groups to five.
   Align Done-when item 4 with the pilot scope (establish the guard, pilot one pure module and two file moves, measure, and record whether a group reduction is earned) or move the group-count reduction into a follow-up story after `BASELINE` shows enough subprocess work to convert.
   Gain 5, Work 2, Harm 3
   Disposition: keep - must prove after merge SUITE (owner Forge coordinator): Record the six-group pilot comparison in the SUITE pull request, or why it is inconclusive. The focused pilot can measure its effect at six groups, so the five-group trial and 10% target are deferred.

3. Blocking: `SUITE` edits `forge.toml` without naming `forge.toml` in Done when, so pre-commit and `forge close` will refuse it
   Raise: Plan gap
   Case: normal use - A worker stages or closes `forge.toml` (`groups = 5`) on the `SUITE` task branch.
   `src/forge/githooks.py:212-216` and `src/forge/close.py:269` (via `src/forge/task.py:204-233`) refuse any non-version change to `forge.toml` unless the literal string `"forge.toml"` appears in the task's covered Done-when items or their Done-when details (`return "forge.toml" in done`, `src/forge/task.py:233`).
   `SUITE` includes `forge.toml` in its Scope and covers items `2, 3, 4`, but `"forge.toml"` appears nowhere in Done when 2–4 or Done-when details 2–4 (detail 4 only writes *"with the existing `groups` setting"*). Name `forge.toml` explicitly in Done-when detail 4.
   Gain 4, Work 1, Harm 2
   Disposition: cut the `forge.toml` edit and SUITE workflow regeneration because the pilot uses the existing six groups.

4. Blocking: `BASELINE` omits `forge-source`-only gating for `/proc/stat` CPU reporting in `src/forge/prcheck.py` and has no automated test for the new reporting
   Raise: Plan gap
   Case: normal use - `forge sync` renders `full-suite` for a client repo (including macOS or Windows runners) or breaks the `/proc/stat` reporting or exit handling on `forge-source`.
   `src/forge/prcheck.py:423-451` renders `full-suite` for every CI repo, while Forge-only steps like `<full-timings>` are gated with `if source else ""` (`src/forge/prcheck.py:557-566`). Done-when detail 1 asks to add `/proc/stat` and `getconf CLK_TCK` reporting to the workflow renderer without pinning `source`-only gating; emitting Linux-only `/proc/stat` steps into client workflows would violate the Notes guarantee that existing clients keep their workflow behavior and would break `tests/test_testplace_fullrun.py:287-298`, which executes every `- run:` command in a client `full-suite` job on macOS and Windows.
   `BASELINE`'s only automated test, `tests/test_nightly_group_results.py::test_1_nightly_groups_record_one_result` (`tests/test_nightly_group_results.py:27-48`), runs only on client repos (`_new_client` and `_adopted_client`) and never verifies `forge-source` CPU reporting, active-tick math or exit-code preservation when `forge test --full` fails, and `BASELINE`'s Scope omits any test file.
   Pin `if source else ""` gating in Done-when detail 1 and add an automated test in `BASELINE`'s Scope and Tests covering `forge-source` CPU reporting (including non-zero exit preservation) and unchanged client `full-suite` output.
   Gain 4, Work 2, Harm 2
   Disposition: keep - must prove BASELINE: Test the source-only reporting, CPU seconds and failed-test outcome through the generated workflow, and check the new client workflow for absence of reporting because `/proc/stat` is Linux-specific.

5. Blocking: Setting `groups = 5` in `forge.toml` breaks `tests/test_fix_gate_on_split_checks.py`, which is missing from `SUITE`'s Scope and Tests
   Raise: Plan gap
   Case: normal use - `SUITE` sets `groups = 5` in `forge.toml` and CI runs `tests/test_fix_gate_on_split_checks.py`.
   `tests/test_fix_gate_on_split_checks.py:78-111` copies `ROOT / "forge.toml"` for `kind == "source"`, runs `forge sync`, then hardcodes `count = 1 if kind == "new" else 6` (`tests/test_fix_gate_on_split_checks.py:103`) and asserts `[1, 2, 3, 4, 5, 6]` (line 109) and `&& 1 || 6` (line 111) in the rendered `tests` job.
   `SUITE`'s Scope and Tests omit `tests/test_fix_gate_on_split_checks.py`, even though Done-when detail 4 requires verifying the wider pull-request path and its required `tests` gate (checked in `tests/test_fix_gate_on_split_checks.py:126-133`). Add `tests/test_fix_gate_on_split_checks.py` to `SUITE`'s Scope and Tests so the `source` case reads `settings.get("groups", 6)` while unconfigured earlier-adopted clients still assert `6`.
   Gain 4, Work 1, Harm 2
   Disposition: cut the five-group trial that would require the split-check test repair. The pilot uses the six groups covered by that test.

6. Advisory: Cut or defer: mapping every CLI command, hook and refusal message repo-wide in Done-when detail 2
   Raise: Plan gap
   Done-when detail 2 asks to *"map every command, hook and refusal message to a retained subprocess test that exercises it, then use the map to check the candidate"*, even though `SUITE` only moves repeated pure cases out of `tests/test_score_bar.py` (`tests/test_score_bar.py:45-148`) and relocates `tests/test_score_table.py` and `tests/test_review_finding_scores.py` intact. Auditing every command (up to 27 commands in `tests/test_rules.py:73`), hook and refusal across 537+ test files adds manual ceremony for untouched subprocess tests; limiting the map to the commands, hooks and refusals exercised by `tests/test_score_bar.py` delivers the same protection for this change.
   Gain 2, Work 1, Harm 1

## Round 2

No findings.
