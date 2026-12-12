# Give Forge agents leaner instructions

6 parts · Risks: none one-way · New moving parts: none

## What changes for you

- Forge's agents get shorter instructions that state the goal, the limits and the check that proves it, and leave the way to do it to the agent. Builders, planners, readers, reviewers and the coordinator each get one short line that asks them to test their own assumptions, find the real cause of a failure and try another approach when the first one fails, always inside the approved scope. (Source: the owner's request, 12 Dec 2026)
- Instructions that disagreed become consistent. A builder follows its own run mode on tests. Builders, readers and the coordinator ask only when the answer changes the outcome, the authority or the risk, and decide the rest. A late plan read blocks on the same cases that the scoring code uses. Dismissing a finding, filing a Forge bug, reply length and the list of prototype sign-off topics each have one rule. (Source: the owner's request, 12 Dec 2026)
- When a builder repairs a failure, it must find the cause first and then check every place the cause reaches. It is no longer told to fix a shared function by default. (Source: the owner's request, 12 Dec 2026)
- A builder that continues an earlier session no longer gets the same design documents again when they did not change. This lowers the cost of repair rounds. (Source: the owner's request, 12 Dec 2026)
- The rules that keep work safe stay as they are: the approval steps, the ban on changing Forge's own settings, the scope and branch limits, the review gates and the final checklist. (Source: the owner's request, 12 Dec 2026)
- Before any default model or effort changes, Forge records a side-by-side run of the old and the new instructions on past tasks with a GPT, a Claude and a Gemini model. (Source: the owner's request, 12 Dec 2026)
- New client repos get the shorter instructions when they are set up. Existing client repos get them when they upgrade and sync. Their own rules, settings and records stay as they are.

Design: none (no screen changes; the change is in instructions, prompts and their tests)

## Why

Forge's instructions grew over many model versions. Today they tell a builder to write the test first and also not to run it, to ask and also to guess, and a late plan read follows a rare-case rule that the scoring code does not. They name a shared function as the place for every repair before the cause is known, and a continued session gets unchanged design documents again. Two guides are about 50 bytes below their size limit, so any new rule needs a cut first. Tests also lock exact prose that no program reads. On 12 Dec 2026 the owner asked to remove instructions kept for older models, keep the architecture and security rules, state the goal and the checks, and give the agent room to choose how.

## Done when

1. **Agents no longer get two rules that disagree on testing, asking, late plan reads, dismissing findings, bug filing, reply length, prototype review or sign-off topics.**
2. **A builder that repairs a failure finds the cause first and checks every path it reaches.**
3. **A continued session gets new or changed design documents only, and a new or recovered session still gets all it needs.**
4. **Builder, planner, reader, reviewer and coordinator instructions ask the agent to test its own assumptions, and the safety rules, gates and checklists stay.**
5. **The coordinator and builder guides are shorter, with room left under their size limits.**
6. **A recorded comparison on past tasks shows no loss in results with a GPT, a Claude and a Gemini model before any default changes.**

## Risks

<!-- Each one-way step: deleting data, a destructive migration, a new vendor. -->

Risks: none one-way. Each part reverts with its pull request.

Trade-off: Claude and Gemini builders have no role files and rely most on the written rules, so a cut that suits a GPT model can hurt them. Every cutting part keeps the hard tool bans, the first-step ban on reading the coordinator guide, the final checklist and the test-audit gate. The last part checks all three families before any default changes.

## For the builders

<!-- Everything from here down is for the agents. The owner doesn't see it when approving, and
tightening it needs no new approval. -->

Each new test file starts with `STORY = "FORGE-LEANINSTR-1"`. Tests run the forge command and read the text it delivers (a fix's `forge work` brief, the review prompt from `env.prompt()`, `forge init` and `forge sync` output) and never import forge. One test per rule, named `test_<n>_...`. Use exact strings only where a program reads them: the `<!-- ... -->` template markers, the output regex contracts (`Blocking:`, `Advisory:`, `Case:`, `Report:`, `Proof list:`, `Disposition:`), the `| Topic |` table, and the byte limits in `tests/test_prompt_template_byte_limits.py`. Where an existing test pins prose only for its wording (`tests/test_short_guide.py`, `tests/test_short_brief.py`, `tests/test_owner_decides_at_the_round_limit.py`, `tests/test_plain_english_replies_rule.py`, `tests/test_proto_topics.py`), change it in the same part as the text, so that it checks the obligation the agent receives (for example "a builder is told to ask only when the outcome, authority or risk changes") and not the sentence. Keep the ban on `MUST|NEVER|ALWAYS|IMPORTANT|CRITICAL` and `double-check|think carefully` in `skill.md` and `brief.md`.

**Keep, do not cut.** `START_HERE`'s ban on reading `SKILL.md`. The final checklist in `handover.md`. The hard bans on `forge stop`, `forge.toml` edits and `forge fix allow-large`. The `<!-- if ... -->` blocks and their worker gate. The parts of `AGENTS.md` that `story.py` reads as review rules, including the `###` headings and the 13 principles that `tests/test_standards.py` checks. `fde.md` and `.codex/skills/test-audit/SKILL.md` (pinned by `tests/test_trim_skills.py`; the test-audit authoring gate stays). The `| Topic |` table in `skill.md` and its parser in `records.py`.

**Where Astra and Neon differed.** Follow the Neon review where it cites a gate, a parser, a test or Gemini or Claude behaviour. Otherwise take the simpler option. The reader and reviewer line is not "try to disprove each finding": Claude and Gemini reviewers then drop real findings. It is the line below.

**The four lines** (one place per role; the wording is the builder's to tighten):

- Builder and fixer: `Test the assumed cause against the code. When the evidence rules it out, trace the failure to its source and try another approach within scope.`
- Planner: `Check the proposed solution against the existing code. Prefer a simpler approach if it meets every approved outcome.`
- Reader and reviewer: `Check each finding against the current code and one other explanation before you report it. Report a finding you cannot rule out, with the evidence.`
- Coordinator: `Check an uncertain assumption in the repository before you ask the owner. Decide routine, reversible choices yourself and say so.`

**Size and generated files.** `worker.py`, `review.py` and `close.py` are at the 1,200-line ceiling and `story.py` at 1,199: every edit there is line-neutral or a net cut. Generated guides (`.codex/skills/forge/SKILL.md`, `.claude/skills/forge/SKILL.md`, `docs/commands.md`, role files, the root `AGENTS.md` block) are changed through their source and then regenerated. Run the two rule tests from `AGENTS.md` each round. Line numbers below come from the audits and move as parts merge: search for the text before you edit.

**Review rules.** Parts GUIDE and TRIM change `src/forge/templates/skill.md`, and BUILD and TRIM change `src/forge/templates/brief.md`, as the review rules ask for any changed step that coordinators or builders follow. RULES and CONTEXT change no command, option, setting or step. No part renames a command or an option.

### Done-when details

1. Contradictions (parts RULES, BUILD and GUIDE). One rule for each pair:
   - Testing (BUILD): the active brief mode decides whether the builder runs tests. `roles.py` (the `tester` and `refactorer` text; the `instructions.startswith(BUILD)` routing stays) and `brief.md` (the test-first lines near 209 and 235, and the `sample_data` lines near 757-760) say the same thing. The `refactorer` text no longer contradicts itself. A regression proof stays required where a fix has one.
   - Asking (BUILD, GUIDE): `adapters/AGENTS.md` ("Name plausible readings and ask"), `brief.md` and `standards.md` ("pick the reading closer to Done-when and commit `Ruling:`") become one rule. Ask when the answer changes the approved outcome, authority, risk or a one-way step; otherwise decide, record `Ruling:` and go on.
   - Late plan reads (RULES): `cold-read.md` (near 47 and 277), `plan-reference.md` (near 94-96) and `state/score.py` (near 144-146 and 174-181) agree. The owner's rule is that a rare case never holds, and a P0 still holds. The code moves: from round two, a Harm 4 note marked `Case: rare` no longer holds, a P0 does, and the prose says so.
   - Dismissal (RULES, BUILD): the builder gives evidence and never dismisses its own finding; the coordinator dismisses only a non-P0, non-required finding with `file:line` proof; the owner decides the rest. `brief.md` (near 381 and 390), `close-reference.md` (near 33, 49 and 324-328) and `settings-reference.md` (near 216) say this once each, as `review.py` `--dismiss` (near 272-283) works. The line "A coordinator cannot dismiss a P0 or required finding." stays, because a test pins it.
   - Bug filing (GUIDE): `skill.md` and `adapters/AGENTS.md` say the same: tell the person, file after they agree, redact, fill every template field.
   - Reply length (GUIDE): one statement in `adapters/AGENTS.md` and `skill.md`: lead with what changed, what failed and what comes next, and add detail only if it changes the next action. No line count in two places.
   - Prototype review (RULES): `review-light.md` lists what a prototype review checks, including the extra items `review.py` appends (near 518-525: `screens`, `approach`, `added-work`, `always-block`); the "only three" claim in `brief.md` (near 753, BUILD) goes.
   - Sign-off topics (RULES, GUIDE): `review.md` (near 648) and `skill.md` say "the topics in the table", with no count. `tests/test_proto_topics.py` includes `Phone view`.
   - Antigravity (BUILD, GUIDE): `antigravity.py` (near 402-403) uses the same design-skill line as `worker.py` and the Operate overrides in `standards.md`; `delegation.md` tells a Gemini worker to use roles only where the host ships them; `brief.md` (near 92-93), `skill.md` (near 359, 433 and 553-554) and the root `AGENTS.md` name all three hosts for `Question:` records; the "until a live check on 1.5.17" line in `skill.md` (near 386) goes.
   - Tests (new repo, and the adopted fixture through `setup_client(..., True)`, with the stubs from `tests/test_worker.py`): `tests/test_leaninstr_rules.py::test_1_...` to `test_10_...`, one per rule above in the order written (1 testing, 2 asking, 3 late reads, 4 dismissal, 5 bug filing, 6 reply length, 7 prototype review, 8 sign-off topics, 9 Antigravity prompts, 10 Antigravity guide text). Each reads the brief, guide or review prompt that `forge work`, close or `forge init` delivers and asserts the obligation; test 3 runs the scoring through the forge command on a round-two note marked `Case: rare` (no hold) and one marked P0 (hold).
2. Cause first (BUILD). `brief.md` (near 466-471), `standards.md` (near 68-70) and `review.md` (near 279-280, in RULES) replace the shared-function mandate with: find the cause with evidence, fix it where it lives, check every path that reaches it (callers, callees, config, schemas and tests) and show that each path passes. `worker.py` `START_HERE` (near 62-68) widens the search a builder may do from the named files to those paths and keeps the `SKILL.md` ban. The review prompt asks whether another path with the same cause is still open. Test: `tests/test_leaninstr_cause.py::test_2_a_builder_must_trace_the_cause_and_check_every_affected_path` reads the brief of a fix and the review prompt, and asserts that neither says to fix in a shared function by default and that both say to check the other paths.
3. Context (CONTEXT). `worker.py` (near 874 and 897): a continued session (`continued`) no longer gets `PRODUCT.md`, `DESIGN.md` and `SCREENS.md` in full when they have not changed since its earlier turn; a changed document is sent, and a new, recovered or fresh session gets them all. `story.py` (near 324-339) and `review.py` (near 450-452 and 529-530) send each piece of evidence once. Line counts stay or fall. Test: `tests/test_leaninstr_context.py::test_3_a_continued_session_gets_changed_design_documents_only` runs two rounds of a UI fix through `forge work` (the second a repair) and compares the two prompts from `calls(log)`: the design text is in the first, not in the second when unchanged, back in the second when `DESIGN.md` changed, and present in a recovered session.
4. The four lines (BUILD builder; RULES reader and reviewer; GUIDE planner and coordinator). The builder line is in `brief.md` and the `roles.py` worker, fixer and debugger text. The planner line is in the plan write prompt (`plan-run.md`, and `planner` in `roles.py` through BUILD's scope only if needed). The reader and reviewer line is in `cold-read.md`, `review.md` and `review-light.md`. The coordinator line is in `adapters/AGENTS.md` once, and `skill.md` points to it. Each line is in the file that role reads and nowhere else. Test: `tests/test_leaninstr_lines.py::test_4_each_role_is_asked_to_test_its_assumptions` reads the delivered prompt of each role, and asserts that the keep list is still delivered: the `SKILL.md` ban, the final checklist, the three tool bans and the test-audit gate in the builder prompt.
5. Byte budget (TRIM). `brief.md` near 22-24, 62-64, 238-294 (CI internals and narration) and 648-651, but not the `<!-- if starter-feature -->` removal checklists. `skill.md` near 259-282 (waiting-record signatures), 754-767 (the `api-types` text that `brief.md` has) and the runner mechanics near 120-177 (say what to do for each stop that can be seen, not the timing). `skill.md` and `brief.md` each end at least 1,500 bytes under their limits, and the limits stay. Test: `tests/test_prompt_template_byte_limits.py::test_5_the_coordinator_and_builder_guides_keep_room` reads the two files and asserts the margin. An exact-prose test that pinned a cut sentence changes in this part to the delivered obligation.
6. Comparison (COMPARE). Follow [Compare builders on a past fix](../src/forge/templates/settings-reference.md) with at least six past tasks that cover a UI fix, a backend fix, a test-only fix, a plan read, a review and a repair round. Run each on the commit before this story (`git archive`, as that guide says) and on the story's last commit, with GPT-6.2 Sol, Claude Sonnet 5.5 at `low` and at `high`, and Gemini 4 Neon at `high`. Record the acceptance result, elapsed minutes, input tokens and, for reads and reviews, the known defects found. The record is `plans/FORGE-LEANINSTR-1-comparison.md`. Exit rule: for all three families, input is lower on the new instructions, no acceptance check that passed before fails now, no known serious defect is lost and no required safeguard is skipped. A family that regresses keeps its earlier text through a revert of the part responsible, before merge. No default in `forge.toml` or in the model settings of the templates changes in this story. Test: `tests/test_leaninstr_comparison.py::test_6_the_comparison_record_names_three_families_and_the_exit_checks` reads the record and checks that it lists each family, each case, and a pass or fail for every exit rule.

### New and existing repos

- **New repos** (`forge init`, `forge init --starter`): the shorter guides, brief, review, cold-read and role text arrive at setup, and `AGENTS.md` and the generated skill files carry the four lines and the single rules. Tested on a new repo for items 1 to 5.
- **Existing repos** (upgrade, then `forge sync`): the same text arrives through the shared templates and the regenerated files. A repo's own rules, `forge.toml` and records are not touched, and its own text outside Forge's block stays. Tested on the adopted earlier-release fixture moved to this release (the leaninstr tests through `setup_client(..., True)`). The story changes no stored record format, so `tests/test_upgrade_to_installed_release.py` needs no new case. There is no version bump and no release-notes file in this story.

## Tasks

<!-- One row per task. Covers: the Done-when numbers it delivers, at most three. Scope: the paths
it may change. Before writing each Scope, search the code for the files the task needs. The plan
check refuses two tasks whose Scope paths have the same prefix up to the first wildcard, unless
one waits for the other through After, directly or through another task; it names both tasks.
Paths with a segment named `tests`, `test`, `__tests__` or `spec` do not cause Scope overlaps
and can be shared without an After link. Explicit After links still apply.
When tasks need the same production file, put it in the first task's Scope with the shared names and stubs;
tasks that need them wait for that task through After and then own only their files. Keep a file
that a script can make at build time out of the repo and out of every Scope; when the repo keeps such
a file on purpose, give its change to one part that the others wait for. Tests: the
tests it adds or changes. After: the tasks it waits for. When two tasks share a function, field,
file format or command, the first task pins it: it commits the shared names and stubs plus one
test that crosses both sides, and the tasks that use it list it under After. Split tasks so each
owns its files; shared lines (command table, guide list, registry) go to one task or a small last
wiring task; After only when a task needs another task's code. The
Developer column is optional: the lead fills or changes a GitHub username here, below For the
builders, without another approval. Leave it blank for an unassigned part. Forge next uses
the caller's GitHub login; another developer may start it with a warning. Existing tables
without Developer still work. The moving-parts line stays last: "none", or each new dependency, service, datastore,
queue, background job or abstraction layer, with the Done-when item that needs it. -->

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RULES | Review and gate rules agree | Late plan reads, finding dismissal, prototype review and the sign-off topics each have one rule that the code and every review prompt state the same way, the review prompt asks about other paths with the same cause, and the reader and reviewer line. | 1, 4 | `src/forge/state/score.py`, `src/forge/review.py`, `src/forge/templates/cold-read.md`, `src/forge/templates/plan-reference.md`, `src/forge/templates/review-light.md`, `src/forge/templates/review.md`, `src/forge/templates/close-reference.md`, `src/forge/templates/settings-reference.md` | `tests/test_leaninstr_rules.py` (`test_3`, `test_4`, `test_7`, `test_8`, new); `tests/test_proto_topics.py`, `tests/test_owner_decides_at_the_round_limit.py`, `tests/test_short_guide.py` (lines for these rules only) | | no | |
| BUILD | Builder rules agree and find the cause | Testing follows the run mode, ask-or-decide is one rule for builders, the cause-first repair rule replaces the shared-function mandate, the allowed search is wider and bounded, Antigravity prompts match the other hosts, and the builder line. | 1, 2, 4 | `src/forge/roles.py`, `src/forge/worker.py`, `src/forge/antigravity.py`, `src/forge/standards.md`, `src/forge/templates/brief.md`, `src/forge/templates/delegation.md` | `tests/test_leaninstr_rules.py` (`test_1`, `test_2`, `test_9`, new); `tests/test_leaninstr_cause.py` (`test_2`, new); `tests/test_short_brief.py`, `tests/test_worker.py` (lines for these rules only) | RULES | no | |
| CONTEXT | Continued sessions skip unchanged documents | A continued session gets design documents only when they changed, and the story and review prompts send each piece of evidence once. | 3 | `src/forge/worker.py`, `src/forge/story.py`, `src/forge/review.py` | `tests/test_leaninstr_context.py` (`test_3`, new) | BUILD | no | |
| GUIDE | Coordinator guide says one thing | Bug filing, reply length, ask-or-decide for the coordinator and three-host text are one rule each in the guide and the client `AGENTS.md` block, plus the planner and coordinator lines. | 1, 4 | `src/forge/templates/adapters/AGENTS.md`, `src/forge/templates/skill.md`, `AGENTS.md`, `src/forge/templates/plan-run.md`, `src/forge/templates/start.md` | `tests/test_leaninstr_rules.py` (`test_5`, `test_6`, `test_10`, new); `tests/test_leaninstr_lines.py` (`test_4`, new); `tests/test_plain_english_replies_rule.py`, `tests/test_short_guide.py` (lines for these rules only) | RULES | no | |
| TRIM | Reclaim byte budget in the two guides | Repeated and mechanical text in `skill.md` and `brief.md` is cut and margin is left under their limits, with every item of the keep list intact. | 5 | `src/forge/templates/skill.md`, `src/forge/templates/brief.md`, `src/forge/templates/handover.md`, `src/forge/templates/run-reference.md` | `tests/test_prompt_template_byte_limits.py` (`test_5`); `tests/test_short_guide.py`, `tests/test_short_brief.py` (lines for cut text only) | BUILD, GUIDE | no | |
| COMPARE | Three-family comparison before any default changes | The old and the new instructions run on at least six past tasks with a GPT, a Claude and a Gemini model, and the record shows the exit checks. | 6 | `plans/FORGE-LEANINSTR-1-comparison.md` | `tests/test_leaninstr_comparison.py` (`test_6`, new) | RULES, BUILD, CONTEXT, GUIDE, TRIM | no | |

New moving parts: none

## Notes

- **Order.** RULES first. BUILD and GUIDE then run in parallel: they share no production file (`skill.md` belongs to GUIDE and TRIM, `brief.md` to BUILD and TRIM). CONTEXT follows BUILD because both change `worker.py`, and it follows RULES through BUILD because both change `review.py`. TRIM follows both guide parts. COMPARE is last.
- **Line ceilings.** BUILD and CONTEXT edit `worker.py` (1,200 lines) and RULES and CONTEXT edit `review.py` (1,200 lines): each part ends at or below the line count it started with. `story.py` is at 1,199. If a part cannot stay under, it drops a line or moves text to an existing sibling module in the same part.
- **Choice made for the owner to confirm.** For late reads with `Case: rare`, the plan follows the owner's rule that a rare case never holds (a P0 still holds) and changes the scoring code to match. The other option, making the prose match the code, keeps a Harm 4 rare note holding from round two.
- **Choice made for the owner to confirm.** The reader and reviewer line asks for a check against the code and one other explanation, with "report a finding you cannot rule out". It does not ask the agent to try to disprove each finding, because Claude and Gemini reviewers then drop real findings.
- **Not in this story.** Changing any default model or effort (a separate story after the comparison); shortening `fde.md` or the test-audit skill; cutting the conditional starter-feature removal checklists; third-party design skills; a version bump or a release-notes file.
- **Source audits.** The Astra audit and the Neon second review of Forge's agent instructions, in the owner's handoff files, are the evidence for the line numbers above.
- No client repo is named anywhere in this story's code, tests, texts or commits.
