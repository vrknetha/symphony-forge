---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-20T11:37:48.260338+00:00
seconds: 56.591
read_hash: 04ddaac4a13fc58a2d6c324f5064241d91308ce8
round: 2
passed: yes
doc_seen: 04ddaac4a13fc58a2d6c324f5064241d91308ce8
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 1d71ee17f86867ec666d88f1529bc0db28569730
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a29338-ac95-7113-b870-2c3a63e7fe1d
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
read_bar: narrow
run_started_at: 2026-12-20T11:36:51.495899+00:00
run_ended_at: 2026-12-20T11:37:48.068900+00:00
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

1. Blocking: Not done: item 1 exempts modules with ordinary, statically checkable attributes.
   Raise: Not done. `plans/FORGE-REALTEST-1.md:30` skips entire modules with dynamic attributes. `src/forge/workflows/repo_runtime.py:61–64` handles only `_command_cache` dynamically and rejects every other unknown name. `src/forge/workflows/machine.py:463–470` overrides assignment only. The proposed exemption lets missing attributes on both modules pass.
   Case: normal use - a builder misspells `repo.config` in `src/forge/workflows/worker.py:183` and selective CI stays green. Limit exemptions to genuinely dynamic lookups and prove a missing ordinary attribute still fails.
   Gain 5, Work 2, Harm 3
   Disposition: keep Fixed in Done-when details 1: extract literal `__getattr__` names and delegating `ModuleType` targets instead of exempting whole modules, never exempt `__setattr__`-only subclasses like `machine.py`, and add fixtures proving misspelled attributes on both fail.

2. Blocking: The new rules for test fakes contradict the instructions builders and reviewers receive.
   Raise: Gate. `plans/FORGE-REALTEST-1.md:40–44` permits operating-system and clock fakes while forbidding edits to `brief.md` and `review.md`. Both currently permit only third-party service fakes at `src/forge/templates/brief.md:291` and `src/forge/templates/review.md:332`. `tests/test_fix_end_to_end_test_guidance.py:12–43` pins that restriction. `AGENTS.md:53` also requires a matching update for changed builder steps.
   Case: normal use - a builder uses an operating-system command stub allowed by the new standards and a reviewer rejects it under the existing instructions. Include the conflicting instructions and their guidance test in the task.
   Gain 4, Work 2, Harm 3
   Disposition: cut Removed the wording that widened allowed fakes to OS/clock stubs; kept the existing "Fake only third-party services at their edge" rule (plus the existing test-only-route clock exception in standards.md) unchanged and aligned `templates/conventions/testing.md`, so `standards.md`, `test-audit`, `brief.md`, `review.md`, and `tests/test_fix_end_to_end_test_guidance.py` stay consistent with no new builder steps.

3. Blocking: Not done: item 2 leaves the planning and cold-read rules incomplete.
   Raise: Not done. `plans/FORGE-REALTEST-1.md:47–48` omits the edge-only fake rule from both planning templates and omits both that rule and built-artifact proof from the cold-read check. Line 52 nevertheless requires the generated plan and planning guides to contain the fake rule. The current scaffold at `src/forge/templates/story.md:54–60` supplies no such rule.
   Case: normal use - a packaging story specifies concrete scenarios using internal monkeypatches and tests only the checkout. It satisfies the proposed cold-read check despite violating item 2. Align the template instructions, cold-read check and assertions.
   Gain 4, Work 2, Harm 3
   Disposition: keep Updated Done-when details 2 and 3 so `standards.md`, `templates/conventions/testing.md`, `.codex/skills/test-audit/SKILL.md`, `story.md`, `plan-reference.md`, and `cold-read.md` all consistently include all three rules (scenarios + assertions, no internal monkeypatching, and built-artifact smoke checks) and aligned the test assertions.

4. Blocking: Trap: a newly initialized client cannot start the proposed story scaffold test: item 3.
   Raise: Plan gap. `plans/FORGE-REALTEST-1.md:52` goes directly from initialization to story creation. `src/forge/workflows/init.py:259–262` creates a prototype. `src/forge/workflows/story.py:131–135` refuses story creation until client sign-off and an approved app constitution exist.
   Case: normal use - the new-client test stops before checking any scaffolded rules. Use the accepted sign-off and constitution setup demonstrated in `tests/test_journey_next.py:118–133` and inspect the generated story worktree.
   Gain 4, Work 1, Harm 2
   Disposition: keep Updated Done-when details 3 to complete prototype sign-off and approved constitution setup (per `tests/test_journey_next.py:118-133`) before running `forge story new` and inspecting the generated story worktree.

5. Blocking: The plan assumes ordinary client pull requests already run the production browser check.
   Raise: Plan gap. `plans/FORGE-REALTEST-1.md:69` describes the full browser suite as pull-request CI. For ordinary changes, `src/forge/workflows/fasttest.py:173–180` delegates to `src/forge/workflows/proof.py:46–55`, which selects `fast_test`. `src/forge/templates/starter/scripts/test.mjs:146–149` runs browser tests only without a base argument.
   Case: normal use - an app-routing change passes selective CI without loading the production build. Specify where builders run and record the required smoke check when selective CI omits it. Keep the existing fast command unchanged.
   Gain 4, Work 1, Harm 3
   Disposition: keep Updated Done-when details 2 and Notes: removed the inaccurate claim about selective PR CI running browser tests, kept `fast_test` unchanged, and specified that packaging/build/app-shell tasks name the built-artifact smoke command in `Done-when details`/`Tests` and builders run it locally and record it as a `check:` line in the commit `Proof list:`.

6. Advisory: Unproven: item 1: missing attributes on function-local module imports.
   Raise: Test. `plans/FORGE-REALTEST-1.md:35–38` tests missing attributes through aliases and valid local shadowing, but no failing lookup explicitly uses a function-local import. `src/forge/workflows/box_rounds.py:704–712` uses exactly that pattern for `autoreview.STANDARDS`, one of the failures named in the story.
   A checker that ignores function-local imports could pass every proposed fixture. Put one existing failing alias lookup inside a function that imports the module there.
   Gain 3, Work 1, Harm 3

7. Advisory: Trap: the test-audit guide has a pinned content hash: item 2.
   Raise: Plan gap. `tests/test_trim_skills.py:34–40,64–65` compares the canonical guide against a fixed SHA-256 value. Editing the guide and syncing its copies as directed at `plans/FORGE-REALTEST-1.md:46–49` necessarily fails that check before wheel installation begins. Explicitly include refreshing the approved guide hash while preserving the distribution check.
   Gain 3, Work 1, Harm 2

## Round 2

8. Disputed keep 5: The new smoke-check recording step triggers a mandatory review finding.
   Raise: Gate. `plans/FORGE-REALTEST-1.md:49–51,73` now requires a `check:` proof entry for runtime changes. `src/forge/templates/review.md:119–126` explicitly requires reviewers to report such an entry as P1. `src/forge/templates/brief.md:684–685` restricts when `check:` can replace a test. The new builder step also requires a matching brief update under `AGENTS.md:53`.
   Case: normal use - a builder changes app routing, runs the production smoke check and records it exactly as instructed. Review must reject the entry. Keep the named runtime test in the proof list, record the additional smoke result separately and align the builder brief.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

9. Advisory: Item 3 promises a client file that Forge does not sync.
   Raise: Plan gap. `plans/FORGE-REALTEST-1.md:54–56` lists `conventions/testing.md` among files clients receive during setup. `src/forge/workflows/agent_tools.py:22–23` resolves conventions inside the installed package, and `src/forge/workflows/worker.py:845–847` supplies that location to builders. `src/forge/workflows/story_ships.py:12–25` copies the standards and planning guides separately. Describe the convention as packaged guidance and verify that delivery through the installed wheel.
   Gain 3, Work 1, Harm 2

10. Advisory: The testing convention still demonstrates the hollow assertions the new rule rejects.
   Raise: Plan gap. `plans/FORGE-REALTEST-1.md:45–47` adds persisted-state and unchanged-on-failure requirements to the convention. Its existing example at `src/forge/templates/conventions/testing.md:53–63` checks only a non-null cancellation timestamp and describes refusals through status codes alone. The proposed text-presence test would pass with these contradictory examples intact. Update the example to re-query the order after cancellation and verify the refusal reason and unchanged order after failure.
   Gain 3, Work 2, Harm 2
