# Size story parts by outcome and hand-edited files

2 parts · Risks: none · New moving parts: none

## What changes for you

- Planners give each part one demonstrable outcome, and cold readers flag parts that bundle separate outcomes.

Design: none (the change is to guidance in the existing planning and review steps)

## Why

Forge’s guidance uses Done-when item counts and about 400 changed lines as size signals. One client part bundled card timing, ownership, revision, typed approval and replay into a single item and took four rounds and 42 commits.

## Done when

1. **The planner and cold reader use one demonstrable outcome, 1–3 short Done-when lines and about 4–8 hand-edited production files as planning triggers. Generated migrations, snapshots and Forge records are excluded from the file count.**
2. **When a part calls for more than about 250 new hand-written test lines, the planner asks which cases can share setup or already prove the same behavior.**
3. **A cold read flags a one-line part that bundles separate outcomes, and Forge treats the sizing triggers as guidance without enforcing numeric caps.**
4. **The updated templates reach new clients at setup or adoption and existing clients on upgrade in a release after v1.2.59.**

## Risks

Risks: none

## For the builders

### Done-when details

1. In `src/forge/templates/plan-run.md`, update the initial writing section and the answer
   section for revisions. Update the story checks in the cold-read prompt.
   A part has one outcome that someone can show working, with 1–3 short Done-when lines
   that describe that outcome. Estimate the distinct
   production files people will edit by hand. Around 4–8 files is a planning signal, and
   smaller parts are fine. Exclude generated migrations, snapshots and Forge records from
   that estimate. In the existing runner planning test, check the prompts sent to the planner
   on both turns in `plan-turns.jsonl` and to the reader in `claude-calls.jsonl`, where a template
   change can be lost or sent to the wrong turn.
2. When the planner estimates more than about 250 new hand-written test lines, both planning
   prompt sections ask which cases can share setup and which already prove the same behaviour.
   Prefer existing coverage or shared setup where each distinct behaviour still has proof.
   The planner resolves this during planning. Check for this instruction in both recorded
   planner turns.
3. Have the reader name the separate outcomes and suggest a split even when they fit in one
   Done-when line. For example, card timing and approval replay can be demonstrated independently.
   When a part has one outcome and exceeds a size estimate, the reader weighs the work and gives
   advice. Keep the existing finding and scoring rules for an actual bundle, including on later
   reads. Check the instructions in the captured read prompt for both cases. Reuse the existing
   close test that proves a large part still proceeds to review and publication. The existing
   roughly 400 changed-line signal and close warning still apply.
4. Align the planning reference with the prompts. Update its source template and regenerate its
   two tracked copies with Forge's existing sync. Extend the existing fresh-init guide test
   to check for the sizing guidance in both delivered guides. Adoption uses the same sync.
   The wheel already bundles the prompt templates, and upgrade runs the target release's sync.
   Reuse the shipped-file and installed-release checks in CI. After both parts merge, verify
   delivery when cutting the release after v1.2.59 that includes them. Use a disposable client
   pinned to an earlier release to check that the upgrade refreshes both guides and the
   installed package supplies the two updated prompts.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| SIZING | Size parts by outcome | The planner and cold reader apply the same sizing guidance to stories | 1, 2, 3 | `src/forge/templates/plan-run.md`, `src/forge/templates/cold-read.md`, `tests/test_runner_plans_a_story_to_approval.py` | Extend `tests/test_runner_plans_a_story_to_approval.py::test_1_runner_plans_a_started_story_to_approval` to check both planner turns and the read prompt. Reuse `tests/test_story_part_size.py::test_1_close_warns_about_a_large_part_and_goes_on`. | | yes | |
| SHIP | Ship the guidance to clients | Setup, adoption and upgrade deliver the matching guidance through the existing release path | 4 | `src/forge/templates/plan-reference.md`, `.claude/skills/forge/plan-reference.md`, `.codex/skills/forge/plan-reference.md`, `tests/test_story_part_size.py` | Extend `tests/test_story_part_size.py::test_3_the_guide_says_close_only_warns`. Reuse `tests/test_split_ships.py::test_3_sync_keeps_previous_output_and_gathers_new_owner` and `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs`. | SIZING | yes | |

New moving parts: none

## Notes

- The prompts are the simplest place to add this rule. A file or line count asks the planner
  to look closer. A split finding names a problem with the part's outcome. The change uses
  the existing commands, settings and release path.
- The sizing part sets the wording first. The shipping part gives the planning reference
  and its tracked copies one owner. Both edit scopes are clear of started parts in other
  stories. The shipping checks owned by the guide story run as existing CI checks.
- Both parts belong in the same release after v1.2.59. Its normal release note tells teams
  what changes on setup, adoption and upgrade.

### Choices made while answering notes

- Use the same sizing guidance and test-line trigger when writing and revising a plan. The
  runner sends a separate prompt section for revisions, so extend the existing runner test
  to check what both planner turns and the reader receive.
- Keep the shipping part's tests to checks that can run before merge. Verify the guides and
  prompts in a disposable client when cutting the release, because that check needs a
  package containing both merged parts.
