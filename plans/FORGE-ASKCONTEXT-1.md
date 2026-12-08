# Keep context across Forge questions

2 parts · Risks: none · New moving parts: none

## What changes for you

- In the same checkout, follow-up questions continue your last Forge conversation by default when you use the same model family. (Source: the owner's story request, 8 Dec 2026.)
- Use `forge ask --new` to start fresh, or switch model families to start a new conversation in the selected family. (Source: the owner's story request, 8 Dec 2026.)

Design: none (the existing command still takes a question and prints its answer, with no screen or separate flow).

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

1. Use each provider's existing resume support. Save only the family and the conversation ID returned by the last successful CLI ask in this checkout, in Forge's existing Git-local thread area with a separate key for each worktree. Replace the record atomically after a successful answer. Send only the current question to the provider. Choose the model and effort on every turn so changing either within the same family still resumes. Keep the per-turn log and the separate runner call to `read_answer` as they work today. Extend the existing CLI tests to check a fresh start followed by resume of the same provider ID on Codex, Claude and Gemini. For live acceptance, ask each family for a short word of its choice and then ask what word it chose without repeating it. Check the answer and confirm both Codex turns appear in one Desktop chat.
2. Start fresh with `--new` or when the chosen family differs from the saved one. Switching back to an earlier family starts fresh too. A failed turn leaves the saved conversation available for retry, and retry guidance keeps an explicit `--new`. Where a provider already recovers from a missing conversation by starting fresh, save the replacement ID when the ask succeeds. Add one CLI regression for reset and switching back. Assert a fresh provider start rather than relying on the Codex test stub to issue different IDs. Check that the follow-up after a reset resumes that new conversation and that another worktree starts independently.
3. Use the existing read-only settings on every turn. Codex keeps its read-only sandbox, Claude keeps plan mode and its tool restrictions, and Gemini resumes through its read profile with a fresh filtered copy of the checkout for each question. Extend the existing protection test to cover both fresh and resumed asks for every family. Check the provider settings and verify that the original tracked and untracked files and Git status are unchanged.
4. Update `forge ask --help`, the generated command listing, the shipped Forge skill and settings reference, and the public guide. Explain when the last conversation continues, how to start fresh, and that read-only mode applies each time. Extend the existing init check to inspect the installed guidance for Claude and Codex and exercise the new option in an initialized repo. Use the existing earlier-to-installed upgrade check for skill delivery. In a client pinned to the earlier release, verify the installed guidance after a normal upgrade, then run a fresh ask and a follow-up without any extra setup.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| CONTEXT | Keep asking in the same conversation | Provider resume, fresh starts, read-only turns, and the matching command listing and shipped skill summary | 1, 2, 3 | src/forge/ask.py, src/forge/antigravity.py, docs/commands.md, src/forge/templates/skill.md, .claude/skills/forge/SKILL.md, .codex/skills/forge/SKILL.md, tests/test_ask_command.py, tests/test_ask_effort.py, tests/test_ask_context.py | tests/test_ask_command.py, tests/test_ask_effort.py, tests/test_ask_context.py, tests/test_ask_recovers_file_answer.py, tests/test_ask_requires_an_answer.py, tests/test_runner_answers_builder_questions.py, live provider and Codex Desktop checks | | yes | |
| GUIDE | Explain follow-ups in client guides | The settings reference and public guide, with checks that new and upgraded clients receive the feature and guidance | 4 | src/forge/templates/settings-reference.md, .claude/skills/forge/settings-reference.md, .codex/skills/forge/settings-reference.md, docs/guide.md, tests/test_ask_command.py | tests/test_ask_command.py::test_2_a_new_repos_guide_shows_ask, tests/test_ask_effort.py::test_4_guide_and_listing_show_effort_and_old_settings_still_work, tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs, earlier-client upgrade check | CONTEXT | yes | |

New moving parts: none

## Notes

- CONTEXT owns the ask entry in the shared command listing and the ask lines in the shared coordinator skill. These exact paths can be shared with the command and guide work already in progress. Regenerate the tracked copies from the current templates with `forge sync` and carry forward the other stories' edits. GUIDE needs the option and behavior from CONTEXT.
- The runner and provider state work can proceed separately. Use the existing calls from the runner and to the provider drivers. The shared test paths use the current fixtures, so the test setup, runner and upgrade suites can be run as checks without editing them. Add coverage to the existing ask cases where they already cover the behavior. The reset case runs through the CLI and uses the existing provider stubs.
- Init and upgrade use the usual Forge installation paths. The conversation record lives with existing local Forge data, so clients need no new settings or data conversion.
