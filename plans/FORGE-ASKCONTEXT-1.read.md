---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-09T12:05:34.773960+00:00
seconds: 132.828
read_hash: 0ad9acbef98860ded8ce3e13a099eef5baba3cad
round: 2
passed: yes
doc_seen: 0ad9acbef98860ded8ce3e13a099eef5baba3cad
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: d2d4c562dfd90c937343981adb3a5c5ba0563dd5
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

1. Blocking: Both CLI/documentation tasks are marked `User-facing: yes` with `Design: none`, which misroutes them as UI/design work.
   Raise: Plan gap
   `plans/FORGE-ASKCONTEXT-1.md:10, 40-41` sets `Design: none` and marks both `CONTEXT` (Python CLI and docs) and `GUIDE` (markdown guides and tests) as `User-facing: yes`. In `src/forge/repo.py:706-709`, `src/forge/worker.py:226, 771-772, 817-821, 843-849, 868-869, 898-899`, `src/forge/review.py:439, 473-478`, and `src/forge/antigravity.py:251-253`, `User-facing: yes` routes tasks to `[models.design]`, injects `DESIGN.md`/theme-token/browser-walk requirements into builder briefs, and injects frontend design skills (`impeccable` and `emil-design-eng`) into code review. `src/forge/templates/story.md:20-22` restricts `Design: none (<why>)` to small changes to existing screens and omits it for non-UI stories (as in `plans/FORGE-ASKEFFORT-1.md:47` and `plans/FORGE-ASKFAMILY-1.md:48`, both `User-facing: no`).
   Case: normal use - `forge work` and `forge close` treat both CLI/doc tasks as frontend design work, routing them to design models and applying irrelevant UI/browser/DESIGN.md gates.
   Gain 4, Work 1, Harm 2
   Disposition: cut

2. Blocking: `What changes for you` omits what new clients get at init or adoption and what existing clients get on upgrade.
   Raise: Gate
   This repository's Review rules (`AGENTS.md`) make it a P1 if a Forge change omits what new clients get at init or adoption, or what existing clients get on upgrade. `plans/FORGE-ASKCONTEXT-1.md:5-9` (`What changes for you`, which is the text the owner approves) describes only follow-up questions and `forge ask --new`, leaving init, adoption, and upgrade behavior out of the owner-facing section (only partial mentions appear under `Risks` at line 25 and `Notes` at line 49).
   Case: normal use - the owner approves `What changes for you` without seeing what new, adopted, and upgraded client repos receive, tripping the repository's P1 review rule.
   Gain 4, Work 1, Harm 2
   Disposition: keep one line added to What changes for you says new clients get it at init and existing clients after upgrade and sync

3. Blocking: Done-when item 4's deliverable files and builder details are split inconsistently across `CONTEXT` and `GUIDE`.
   Raise: Plan gap
   Workers and reviewers receive only the `Done-when details` for the items their task `Covers` (`src/forge/templates/story.md:56-57`). In `plans/FORGE-ASKCONTEXT-1.md:40-41`, `CONTEXT` covers only `1, 2, 3` yet owns `src/forge/ask.py` (`--help` and `listing`), `docs/commands.md`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, and `.codex/skills/forge/SKILL.md`, so `CONTEXT`'s worker and reviewer never receive detail 4's required text ("Explain when the last conversation continues, how to start fresh, and that read-only mode applies each time"). Conversely, `GUIDE` covers `4` and receives detail 4 (`plans/FORGE-ASKCONTEXT-1.md:34`) requiring updates to `forge ask --help`, the generated command listing, and the shipped Forge skill, none of which are in `GUIDE`'s Scope (`plans/FORGE-ASKCONTEXT-1.md:41`).
   Case: normal use - `CONTEXT` builds the CLI help, command listing, and `SKILL.md` without seeing item 4's documentation requirements, while `GUIDE` is assigned item 4 without Scope to edit those files.
   Gain 4, Work 1, Harm 2
   Disposition: keep Covers now match files: CONTEXT owns ask.py and its tests, GUIDE owns the listing, skill and guide files, and item 2 carries the help text wording

4. Blocking: `GUIDE`'s upgrade test instructions contradict `AGENTS.md`'s upgrade-test rule and its own `Scope` and `Notes`.
   Raise: Plan gap
   `AGENTS.md` states: "Test ordinary rules on new repos only; flag duplicate earlier-adopted cases for deletion. ... Extend the single earlier-to-installed upgrade test (`tests/test_upgrade_to_installed_release.py`) for upgrade record conversions." `plans/FORGE-ASKCONTEXT-1.md:49` confirms clients need no new settings or data conversion, and `plans/FORGE-ASKCONTEXT-1.md:48` says upgrade suites are run without editing them. Yet `plans/FORGE-ASKCONTEXT-1.md:34, 41` directs `GUIDE` to run `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs` (which only asserts `SKILL.md` and `prototype-reference.md` at `tests/test_upgrade_to_installed_release.py:105-119`, not `settings-reference.md`, and is outside `GUIDE`'s Scope) and also requires an undefined `"earlier-client upgrade check"` ("In a client pinned to the earlier release, verify the installed guidance after a normal upgrade, then run a fresh ask and a follow-up without any extra setup"). A builder cannot tell whether to add an automated earlier-client test (which `AGENTS.md` flags for deletion) or treat it as a manual check.
   Case: normal use - `GUIDE`'s builder either adds a duplicate earlier-client upgrade test that review rejects under `AGENTS.md`, edits `tests/test_upgrade_to_installed_release.py` outside Scope, or stalls on the undefined check name.
   Gain 4, Work 1, Harm 2
   Disposition: cut

5. Blocking: Gemini (Antigravity) resume across fresh filtered checkout copies leaves `cwd` stability and concurrent-ask safety unpinned.
   Raise: Plan gap
   `plans/FORGE-ASKCONTEXT-1.md:33` states "Gemini resumes through its read profile with a fresh filtered copy of the checkout for each question", but `src/forge/antigravity.py:336-339` currently runs `kind == "ask"` inside a disposable `TemporaryDirectory(dir=folder, prefix="explore-")` that is deleted when turn 1 finishes. On turn 2, `antigravity.turn` sends `session/resume` with the new random `cwd` (`src/forge/antigravity.py:537-538`), whereas Forge's only existing resuming read path (`kind == "grill"`, `src/forge/antigravity.py:338`) keeps a stable `folder / "read" / target` directory and `tests/test_antigravity_live.py:126-130` only verifies live `session/resume` with an unchanged `cwd`. Meanwhile `tests/stubs/agy:106-124` ignores `cwd` on `session/resume`, so stub tests pass even if live Antigravity rejects or resets a session whose `cwd` changed or was deleted. Conversely, switching `kind == "ask"` to a single shared per-checkout folder without locking races with `shutil.rmtree(dest)` (`src/forge/antigravity.py:208-209`) when two Gemini asks run concurrently (multi-core `machine.agent_slot` or `FORGE_WORKER=1` at `src/forge/ask.py:61`). The plan needs to pin which directory strategy `antigravity.read` uses for `kind == "ask"` (and how it accepts `resume` and returns the session ID).
   Case: normal use - a Gemini follow-up ask either fails live resume across deleted `TemporaryDirectory` paths while stub tests stay green, or clobbers a concurrent ask's filtered checkout via `shutil.rmtree`.
   Gain 4, Work 2, Harm 3
   Disposition: keep item 3 now pins a stable per-checkout Gemini folder, a busy lock that refuses a second concurrent ask, and a stub that fails resume from a different folder

6. Advisory: Unproven: item 1: runner auto-answer calls to `ask.read_answer` do not resume or overwrite the checkout's saved CLI ask conversation.
   Raise: Plan gap
   `src/forge/stops.py:586` calls `ask.read_answer(tree, prompt, install_missing=False)` to answer a builder's question from checked sources only (`src/forge/stops.py:575-580`). `plans/FORGE-ASKCONTEXT-1.md:31` says to save only CLI asks and keep the runner call to `read_answer` as today, and `CONTEXT`'s `Tests` cell runs `tests/test_runner_answers_builder_questions.py`, but `tests/test_runner_answers_builder_questions.py:131-195` never runs a CLI `forge ask` before or after the runner call and never checks whether repeated auto-answers pass `resume`. If a builder adds continuation as the default inside `read_answer` (`src/forge/ask.py:36-38`) instead of opting in from `ask()` (`src/forge/ask.py:31-33`), every planned test still passes while runner auto-answers inherit and overwrite the owner's `forge ask` conversation.
   Gain 3, Work 1, Harm 2

7. Advisory: Trap: `codex.tidy` requires a subfolder under `.git/forge/threads/`: item 1.
   Raise: Plan gap
   `plans/FORGE-ASKCONTEXT-1.md:31` places the per-worktree ask context record "in Forge's existing Git-local thread area" without naming the subfolder. `codex.tidy` (`src/forge/codex.py:886-891`) iterates `threads.rglob("*.*")` and unpacks `folder, item = base.relative_to(threads).as_posix().split("/", 1)`. Saving the record directly in `.git/forge/threads/` instead of under `.git/forge/threads/ask/` (via `codex._item_file(..., kind="Ask")` at `src/forge/codex.py:819-820`) causes `forge doctor` to crash with `ValueError`.
   Gain 3, Work 1, Harm 2

## Round 2

8. Disputed keep 3: Splitting `src/forge/ask.py`'s `listing` edit (`CONTEXT`) from `docs/commands.md` and `src/forge/templates/skill.md` (`GUIDE`) breaks CI and review on `CONTEXT`, and leaves `GUIDE` unable to fix `tests/test_ask_effort.py:110`.
   Raise: Plan gap
   In `plans/FORGE-ASKCONTEXT-1.md:33, 41-42`, `CONTEXT` updates `src/forge/ask.py:15` (`--new` and its `listing` text) without `docs/commands.md` or `src/forge/templates/skill.md` in Scope, deferring both to `GUIDE` (`After: CONTEXT`). Three concrete failures follow at the current commit:
   - `tests/test_split_page.py:20-27` (`test_4_sync_keeps_the_command_page_current`) runs `forge sync` and asserts `generated == (ROOT / "docs/commands.md")... "Command page is stale; run forge sync."` Updating `ask.py`'s `listing` without regenerating `docs/commands.md` in `CONTEXT` makes CI fail on `CONTEXT`'s pull request.
   - `AGENTS.md`'s Review rule makes it a P1 if a changed command or option lacks a matching update in `src/forge/templates/skill.md` or `src/forge/templates/brief.md`, so `CONTEXT`'s pull request adding `--new` fails review without `skill.md`.
   - `GUIDE`'s `Tests` cell (`plans/FORGE-ASKCONTEXT-1.md:42`) runs `tests/test_ask_effort.py::test_4_guide_and_listing_show_effort_and_old_settings_still_work`, whose line `tests/test_ask_effort.py:110` asserts the exact string `f"| `{usage}` |"` in `docs/commands.md` (`usage` omits `[--new]`). When `GUIDE` regenerates `docs/commands.md` with `[--new]`, that assertion fails while `tests/test_ask_effort.py` is outside `GUIDE`'s Scope.
   Case: normal use - `CONTEXT` cannot pass `test_split_page.py` in CI or the `AGENTS.md` skill review gate, and `GUIDE` fails `test_ask_effort.py:110` without Scope to update it.
   Gain 5, Work 1, Harm 3
   Disposition: keep - must prove all: add a test that proves it

9. Disputed keep 5: Using `codex.hold(top, "<worktree key>-busy", "Ask")` emits a wrong `forge work <worktree key>-busy` refusal and Next command.
   Raise: Plan gap
   `plans/FORGE-ASKCONTEXT-1.md:34` pins `codex.hold(top, "<worktree key>-busy", "Ask")` to refuse a second concurrent Gemini ask. `codex.hold` (`src/forge/codex.py:870-873`) delegates to `round_notes.hold`, where `src/forge/round_notes.py:104` hardcodes `command = "read" if kind == "Grill" else "work"` and refuses with `codex.REFUSALS["busy"]` (`src/forge/codex.py:108-109`): `"forge work <worktree key>-busy is already running as process <pid>, and only one runs per item; wait for it to finish."` and `Next: forge work <worktree key>-busy`. `src/forge/round_notes.py` is outside `CONTEXT`'s Scope (`plans/FORGE-ASKCONTEXT-1.md:41`), so this lock tells the user the wrong command and leaks an internal worktree key instead of refusing with a plain-English ask-busy message and `again` (as `src/forge/antigravity.py:107-119` does with `codex._try_lock`).
   Case: normal use - a second concurrent Gemini ask in the same checkout prints an invalid `forge work <worktree key>-busy` error and Next line.
   Gain 4, Work 1, Harm 2
   Disposition: keep - must prove all: add a test that proves it

10. Advisory: `Notes` calls for editing a runner test that is not in `CONTEXT`'s Scope.
    Raise: Plan gap
    `plans/FORGE-ASKCONTEXT-1.md:49` states that the runner test suite is run without editing "except the one runner case that checks a builder-question answer leaves the saved ask record unchanged", but `tests/test_runner_answers_builder_questions.py` is listed only in `CONTEXT`'s `Tests` cell and not in `CONTEXT`'s `Scope` (`plans/FORGE-ASKCONTEXT-1.md:41`). Either add `tests/test_runner_answers_builder_questions.py` to `CONTEXT`'s Scope or place the runner-isolation check in `tests/test_ask_context.py`.
    Gain 2, Work 1, Harm 1
