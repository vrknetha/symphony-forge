---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-12T08:00:06.721248+00:00
seconds: 133.453
read_hash: 89929be76ebfa688f5640692eb483309833d2641
round: 2
passed: yes
doc_seen: 89929be76ebfa688f5640692eb483309833d2641
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 9d90da41dfb5b5fc9aeaef68acba042f2d98d501
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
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

1. Blocking: Duplicate test criterion numbers across `FORGE-LEANINSTR-1` test files fail `test_4_one_test_per_rule`.
   Raise: Plan gap
   Case: normal use - running the required rule check `tests/test_rules.py::test_4_one_test_per_rule` on BUILD, CONTEXT, GUIDE or COMPARE fails on duplicate criterion numbers.
   `tests/test_rules.py:48-65` enforces unique `(STORY, <n>)` pairs across all `tests/test_*.py` files that share `STORY`. `plans/FORGE-LEANINSTR-1.md:43` assigns `STORY = "FORGE-LEANINSTR-1"` to every new test file, while `plans/FORGE-LEANINSTR-1.md:72` uses `test_1_...` through `test_10_...` in `tests/test_leaninstr_rules.py` and `plans/FORGE-LEANINSTR-1.md:73-77` reuses `test_2`, `test_3`, `test_4` and `test_6` in `tests/test_leaninstr_cause.py`, `tests/test_leaninstr_context.py`, `tests/test_leaninstr_lines.py` and `tests/test_leaninstr_comparison.py`. Assign distinct criterion numbers across all files using `STORY = "FORGE-LEANINSTR-1"`.
   Gain 4, Work 1, Harm 2
   Disposition: cut - every new test file now has unique criterion numbers 1 to 21 in the plan (rules 1-5, build 6-11, context 12, guide 13-18, room 19 and 21, comparison 20).

2. Blocking: Task order and test ownership make `RULES`, `BUILD` and `GUIDE` test rules that unmerged or parallel tasks deliver.
   Raise: Plan gap
   Case: normal use - building RULES, then BUILD and GUIDE in parallel, fails their assigned tests against unchanged files owned by another task.
   `plans/FORGE-LEANINSTR-1.md:110,112,120` run `BUILD` and `GUIDE` in parallel (`After: RULES`), yet `GUIDE` owns `tests/test_leaninstr_lines.py::test_4_each_role_is_asked_to_test_its_assumptions` (`plans/FORGE-LEANINSTR-1.md:75,112`), which checks the delivered prompt of every role including the builder line added by `BUILD` in `src/forge/templates/brief.md` and `src/forge/roles.py`. Likewise, `RULES` (`plans/FORGE-LEANINSTR-1.md:109`) owns `test_4` (Dismissal, whose `src/forge/templates/brief.md:390` contradiction is fixed later in `BUILD`) and `test_7` (Prototype review, whose `src/forge/templates/brief.md:753` claim is fixed later in `BUILD`), and `BUILD` (`plans/FORGE-LEANINSTR-1.md:110`) owns `test_2` (Asking, whose `src/forge/templates/adapters/AGENTS.md:29` contradiction is fixed in parallel by `GUIDE`). Move each cross-task test to the task that waits for every file it asserts (or split assertions so each task checks only its own files).
   Gain 4, Work 1, Harm 2
   Disposition: cut - each test now sits in the part that waits for every file it asserts: the dismissal rule is split into test 2 (RULES, close and review prompts) and test 8 (BUILD, brief), sign-off topics into tests 4 (RULES) and 18 (GUIDE), asking into tests 7 (BUILD) and 15 (GUIDE), and the keep-list check is test 21 in TRIM.

3. Blocking: The late plan-read rule in `RULES` relies on a `P0` marker that cold-read notes do not have and leaves round-one rare cases contradictory.
   Raise: Plan gap
   Case: normal use - a builder implementing RULES cannot change `src/forge/state/score.py` or write `test_3` without asking what distinguishes a P0 cold-read note from a Harm 4 rare note and whether round one changes too.
   `plans/FORGE-LEANINSTR-1.md:65,72` state "from round two, a Harm 4 note marked `Case: rare` no longer holds, a P0 does" and require `test_3` to score a round-two note "marked P0 (hold)", citing `src/forge/state/score.py:144-146` and `:174-181`. In `src/forge/state/score.py:140-152`, `holds()` checks `finding.get("priority") == "P0"` for JSON code-review findings, not plan reads; plain-text cold-read notes (`src/forge/templates/cold-read.md:54-56,315-318`, `src/forge/state/score.py:164-182`) have no `P0` field, only `Gain/Work/Harm` scores, `Case: rare`, and `Advisory:`/`Not fixed <n>:`/`Disputed keep <n>:`. Round one (`src/forge/state/score.py:166-168`, `src/forge/templates/cold-read.md:47`, `src/forge/templates/plan-reference.md:11-12`) also still holds `Case: rare` at Harm 4 or 5, contradicting "a rare case never holds" (`plans/FORGE-LEANINSTR-1.md:65`). Specify the exact `note_holds()` and `read_bar()` conditions for Harm 4, Harm 5 and `Case: rare` in both round one and round two, and include `src/forge/templates/plan-reference.md:11-12` alongside lines 94-96.
   Gain 4, Work 1, Harm 2
   Disposition: cut - the plan no longer changes gate behaviour: item 1 states the exact round-one and round-two conditions from note_holds() and read_bar() for Harm 4, Harm 5 and Case: rare, drops the P0 wording for plan reads, names plan-reference.md lines 11-12 and 94-96, and test 1 checks each case.

4. Blocking: `COMPARE` cannot run or revert regressions as written under its `After` chain, Scope and `git archive` procedure.
   Raise: Plan gap
   Case: normal use - a builder starting COMPARE cannot run the six past tasks across old and new Forge instructions or revert regressed parts before merge.
   `plans/FORGE-LEANINSTR-1.md:114` sets `After: RULES, BUILD, CONTEXT, GUIDE, TRIM` and limits `COMPARE`'s Scope to `plans/FORGE-LEANINSTR-1-comparison.md`, so all five instruction parts are already merged before `COMPARE` starts, contradicting `plans/FORGE-LEANINSTR-1.md:77` ("keeps its earlier text through a revert of the part responsible, before merge"). In addition, `src/forge/templates/settings-reference.md:274-307` compares two models on one past fix's parent (`git archive <merged-commit>^1`) with the same prompt, whereas `plans/FORGE-LEANINSTR-1.md:77` tells the builder to run six unnamed tasks (including a UI fix, plan read, review and repair round—none covered by that guide, with no UI-fix commit named in this CLI repo) on "the commit before this story (`git archive`, as that guide says) and on the story's last commit", where past fixes are already merged and no method is given for pairing old vs new Forge instructions with each task's pre-fix state. Name the six past tasks and commits, state how old vs new Forge instructions are supplied for builds, reads, reviews and repairs, and replace "before merge" with the post-merge revert step.
   Gain 4, Work 2, Harm 3
   Disposition: cut - COMPARE is now a post-merge measurement with no revert inside the story; item 6 names the six past tasks with their commits, says old instructions are Forge at base commit f5febb90d and new are Forge after the five parts, and says how each case type is run.

5. Blocking: Testing ordinary instruction rules through `setup_client(..., True)` contradicts `AGENTS.md`'s Review rule.
   Raise: Plan gap
   Case: normal use - a builder following lines 72 and 82 adds ten duplicate earlier-adopted test cases that code review must reject under `AGENTS.md`.
   `AGENTS.md:49` states under `## Review rules`: "Test ordinary rules on new repos only; flag duplicate earlier-adopted cases for deletion." `plans/FORGE-LEANINSTR-1.md:72,82` note that the story changes no stored record format and needs no new upgrade case, yet require running `tests/test_leaninstr_rules.py::test_1_...` through `test_10_...` on both a new repo and the adopted earlier-release fixture via `setup_client(..., True)`. Test the ordinary instruction rules on new repos only.
   Gain 4, Work 1, Harm 1
   Disposition: cut - the plan tests the instruction rules on new repos only and removes the adopted-fixture cases.

6. Advisory: Cutting `## Waiting records` in `TRIM` leaves `src/forge/templates/brief.md:600-601` pointing to a removed section unless its new home is named.
   Raise: Plan gap
   `plans/FORGE-LEANINSTR-1.md:76` lists `src/forge/templates/skill.md:259-282` (waiting-record signatures) to cut in `TRIM`, without saying whether to delete them or move them to a reference file. `src/forge/templates/brief.md:600-601` tells builders in apps without the `notifications` module to build it from "the Waiting records names in the guide", and `src/forge/templates/skill.md:259-282` is the only template defining those names (also checked by `tests/test_after_demo_guide.py:81-97`). State whether `TRIM` moves `## Waiting records` to a reference doc and updates `brief.md:600-601`, or removes both.
   Gain 3, Work 1, Harm 2
   Disposition: cut - TRIM keeps the Waiting records section and its names and cuts only the repeated signatures, so brief.md lines 600-601 and tests/test_after_demo_guide.py stay valid.

7. Advisory: `CONTEXT` changes evidence assembly in `story.py` and `review.py` with no test exercising either file.
   Raise: Test
   `plans/FORGE-LEANINSTR-1.md:74,111` include deduplicating prompt evidence in `src/forge/story.py:324-339` and `src/forge/review.py:450-452,529-530` under `CONTEXT`, but `tests/test_leaninstr_context.py::test_3_a_continued_session_gets_changed_design_documents_only` only runs `forge work` on a UI fix and never invokes `forge read` or `forge close` (note `tests/test_signoff_keeps_reported_priorities.py:38` also splits review prompts on `Settled findings:` from `src/forge/review.py:451`). Either cover the deduplicated read and review prompts in `CONTEXT`'s tests or omit the `story.py`/`review.py` edits from `CONTEXT`.
   Gain 2, Work 1, Harm 1
   Disposition: cut - CONTEXT no longer edits story.py or review.py; its scope is worker.py only.

## Round 2

8. Not fixed 4: Four of the six commits named in `COMPARE` do not match the task type or acceptance test the plan specifies.
   Raise: Plan gap
   Case: normal use - the COMPARE builder tries to run the six named commits and cannot reproduce the cold-read defects, find a dismissed finding, run a sample-data prototype fix, or reproduce the Windows-only failure on macOS/Linux.
   In `plans/FORGE-LEANINSTR-1.md:82`, `ed075c0ff` is the merged commit of `FORGE-AFFECTED-1/OWN` after round 3 of cold read (`plans/FORGE-AFFECTED-1.read.md:6-7`, `round: 3`, `passed: yes`), so the round-1 blocking defects in `plans/FORGE-AFFECTED-1.read.md:36-45` are already fixed in `ed075c0ff:plans/FORGE-AFFECTED-1.md:70-71`; the pre-round-1 draft commit in git history is `fd8ef10cc`. In `plans/FORGE-LEANINSTR-1.md:81`, neither `fd8b32470` (`fd8b32470:.factory/fixes/close-does-not-say-which-dismissals-it-r.json`) nor its fallback `82b5f7aa9` (`82b5f7aa9:.factory/fixes/close-treats-test-and-workflow-repairs-a.json`) has any dismissed finding (`"dismissals": []` and every `known` entry has `"outcome": "follow-up"`), so there is no dismissed finding for round two. In `plans/FORGE-LEANINSTR-1.md:80`, neither `354f56d95` (a Python fix in `src/forge/gaps.py`) nor `e3e60b39d` (`FORGE-PRODGAP-1/GUIDE`, a docs/guide story task) is a `sample_data = true` prototype fix (`forge-source` has no sample-data mode). In `plans/FORGE-LEANINSTR-1.md:77`, `2972b2cb8` is a Windows-only 3-line fix in `src/forge/land.py` with no new test (`2972b2cb8:.factory/fixes/forge-merges-the-fix-on-windows-but-leav.json` `done_when` requires `windows-latest`), so its test cannot fail on the parent commit on macOS/Linux as `src/forge/templates/settings-reference.md:278-280` requires. Replace `ed075c0ff` with `fd8ef10cc` and replace the other three commits with verified commits (or specify an explicit synthetic fixture/wrong finding for the sample-data and wrong-finding cases) whose pre-fix failures reproduce locally.
   Gain 4, Work 2, Harm 3
   Disposition: cut - COMPARE now uses fd8ef10cc for the cold read, 8d4d65a93 for the small fix (its test fails on the parent, checked), and synthetic fixtures for the sample-data case (a dummy sample_data fix in a temp repo) and the repair case (one deliberately wrong review finding).
