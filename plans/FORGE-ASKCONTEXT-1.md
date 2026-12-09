# Keep context across Forge questions

2 parts · Risks: none · New moving parts: none

## What changes for you

- In the same checkout, follow-up questions continue your last Forge conversation by default when you use the same model family. (Source: the owner's story request, 8 Dec 2026.)
- Use `forge ask --new` to start fresh, or switch model families to start a new conversation in the selected family. (Source: the owner's story request, 8 Dec 2026.)
- A new client gets this from `forge init`. An existing client gets it after it upgrades and runs `forge sync`. No setting or data changes. (Source: the owner's story request, 8 Dec 2026.)

Design: none (the existing command still takes a question and prints its answer, with no screen or separate flow)

## Why

Forge starts a separate conversation for every question, so people have to repeat context and each Codex follow-up adds another chat to the owner's list.

## Done when

1. **A same-family follow-up can use a detail from the first answer, and a Codex follow-up appears in the same chat.**
2. **Using `forge ask --new` or switching model families starts a fresh conversation without carrying over earlier answers.**
3. **Every fresh and resumed ask runs as a read-only turn.**
4. **The command listing, shipped skill, and guide describe the default and the new option, with the updated behavior and guidance available at init for new clients and on upgrade for existing clients.**

## Risks

No one-way steps. When upgrading from a release that opens a chat for every question, the first ask in each checkout starts a fresh conversation. Earlier provider chats stay in their original apps.

## For the builders

### Done-when details

1. Use each provider's existing resume support. Save only the family and the conversation ID returned by the last successful CLI ask in this checkout, in Forge's existing Git-local thread area with a separate key for each worktree. Replace the record atomically after a successful answer. Only the `forge ask` command opts in to resume and save. The runner's call to `read_answer` for a builder's question stays a fresh one-off turn that neither resumes nor writes the record, so repeated runner answers never replace the owner's conversation. Keep the record file under `.git/forge/threads/ask/`, named for the worktree key, through the existing `codex._item_file(..., "Ask")`, so `codex.tidy` and `forge doctor` still read it. Send only the current question to the provider. Choose the model and effort on every turn so changing either within the same family still resumes. Keep the per-turn log as it works today. Extend the existing CLI tests to check a fresh start followed by resume of the same provider ID on Codex, Claude and Gemini. For live acceptance, ask each family for a short word of its choice and then ask what word it chose without repeating it. Check the answer and confirm both Codex turns appear in one Desktop chat.
2. Start fresh with `--new` or when the chosen family differs from the saved one. Switching back to an earlier family starts fresh too. A failed turn leaves the saved conversation available for retry, and retry guidance keeps an explicit `--new`. Where a provider already recovers from a missing conversation by starting fresh, save the replacement ID when the ask succeeds. Add `--new` to the ask command in `src/forge/ask.py`, with help text and listing wording that say the last conversation continues in the same checkout and family, `--new` starts fresh, and every turn is read-only. Add one CLI regression for reset and switching back. Assert a fresh provider start rather than relying on the Codex test stub to issue different IDs. Check that the follow-up after a reset resumes that new conversation and that another worktree starts independently.
3. Use the existing read-only settings on every turn. Codex keeps its read-only sandbox, Claude keeps plan mode and its tool restrictions, and Gemini resumes through its read profile with a fresh filtered copy of the checkout for each question. A Gemini ask that continues runs in a stable folder for the checkout, `<antigravity home>/ask/<worktree key>`, not the `TemporaryDirectory` that `antigravity.read` uses today for `kind == "ask"`, so the session's folder is the same on every turn. Refill that folder with the existing filtered copy before each turn, and pass the saved session ID as `resume`. Hold the existing lock helper a per-checkout ask lock taken with the existing `codex._try_lock` pattern (as in `src/forge/antigravity.py`), refusing a second concurrent Gemini ask with a plain "another forge ask is running in this checkout" message and its retry line for the whole Gemini turn, so a second concurrent Gemini ask in that checkout is refused with the helper's busy message instead of clearing the folder of the first. The runner's one-off Gemini turns keep the temporary folder. Extend the Gemini stub in `tests/stubs/agy` so `session/resume` fails when the folder differs from the one that opened the session, then test a fresh ask followed by a resumed ask, and a second ask refused while the first holds the lock. Extend the existing protection test to cover both fresh and resumed asks for every family. Check the provider settings and verify that the original tracked and untracked files and Git status are unchanged.
4. CONTEXT writes the `forge ask --help` text and the listing line in `src/forge/ask.py` (item 2). Regenerate the command listing in `docs/commands.md`, and update the shipped Forge skill and its two installed copies, the settings reference and the public guide. Explain when the last conversation continues, how to start fresh, and that read-only mode applies each time. Extend the existing init check to inspect the installed guidance for Claude and Codex and exercise the new option in an initialized repo. Nothing converts on upgrade: the guidance reaches existing clients through the usual `forge sync`, so add no upgrade test and leave `tests/test_upgrade_to_installed_release.py` unchanged.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| CONTEXT | Keep asking in the same conversation | Provider resume, fresh starts, read-only turns, the `--new` option with its help text, the command listing and the shipped skill | 1, 2, 3 | src/forge/ask.py, src/forge/antigravity.py, tests/test_ask_command.py, tests/test_ask_effort.py, tests/test_ask_context.py, tests/stubs/agy, docs/commands.md, src/forge/templates/skill.md, .claude/skills/forge/SKILL.md, .codex/skills/forge/SKILL.md, tests/test_runner_answers_builder_questions.py | tests/test_ask_command.py, tests/test_ask_effort.py, tests/test_ask_context.py, tests/test_ask_recovers_file_answer.py, tests/test_ask_requires_an_answer.py, tests/test_runner_answers_builder_questions.py, live provider and Codex Desktop checks | | no | |
| GUIDE | Explain follow-ups in client guides | The settings reference and public guide, with a check that new clients receive the guidance | 4 | src/forge/templates/settings-reference.md, .claude/skills/forge/settings-reference.md, .codex/skills/forge/settings-reference.md, docs/guide.md, tests/test_ask_command.py | tests/test_ask_command.py::test_2_a_new_repos_guide_shows_ask, tests/test_ask_effort.py::test_4_guide_and_listing_show_effort_and_old_settings_still_work | CONTEXT | no | |

New moving parts: none

## Notes

- CONTEXT owns the ask command's code, option, help text and listing line in `src/forge/ask.py`. GUIDE owns the shared command listing and coordinator skill files, which can be shared with other work already in progress. Regenerate the tracked copies from the current templates with `forge sync` and carry forward the other stories' edits. GUIDE needs the option and behavior from CONTEXT.
- The runner and provider state work can proceed separately. Use the existing calls from the runner and to the provider drivers. The shared test paths use the current fixtures, so the test setup and runner suites can be run as checks without editing them, except the one runner case that checks a builder-question answer leaves the saved ask record unchanged. Add coverage to the existing ask cases where they already cover the behavior. The reset case runs through the CLI and uses the existing provider stubs.
- Init and upgrade use the usual Forge installation paths. The conversation record lives with existing local Forge data, so clients need no new settings or data conversion, and no upgrade test is needed.
