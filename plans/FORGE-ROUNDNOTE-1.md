# Send coordinator notes to the current builder round

1 part · Risks: none · New moving parts: none

## What changes for you

- The coordinator can use the existing note command to guide a builder round that is starting or already running.

Design: none (the same command and coordination steps apply, with no new screens)

## Why

After an automated check fails, the runner can start a repair round before the coordinator sends guidance, so Forge refuses the note and the builder never sees it.

## Done when

1. **A note sent while the repair round is starting reaches that round's builder when it starts.**
2. **A note sent while the builder is running reaches the same round without starting a second round.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Publish which build round is starting when Forge commits to it, before announcing the repair or waiting for a builder. A note from another checkout of the same repo reaches that round's first brief under “From the coordinator,” alongside the failed check. Route `forge work <item> --note` and `forge land <item> --note` for a single item to the active round before checkout preparation or the land lock can refuse them. Keep the existing behavior when there is no active round, including a note that answers a stopped worker's question. Prove it by pausing an actual `forge land` repair before its first builder request, submitting a note in a second Forge process, and checking the first request for the failure and the note.
2. Once the first request has started, deliver the note at the next point Forge can send a message to the same conversation or subagent, before it records the round as finished. Reuse the existing follow-up or native handback path, with the same round and builder place. A receipt confirms the note was queued. Keep accepted notes in order and clear them when their round ends. If the targeted round has already stopped or finished by the time Forge can accept a note, report that and leave the later round alone. Prove it by sending guidance while the first request is held, checking the same builder receives it before the round finishes, and checking that the next round receives no copy. For a native builder, exercise the handback that keeps the same subagent and lets the coordinator pass on the note before completing the handback.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| NOTE | Send notes to the active builder | Use the existing per-item build ownership and message paths to deliver notes through startup and completion. Update the coordinator guide. | 1, 2 | `src/forge/cli.py`, `src/forge/repo.py`, `src/forge/land.py`, `src/forge/worker.py`, `src/forge/codex.py`, `src/forge/native.py`, `src/forge/round_notes.py`, `src/forge/templates/skill.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/SKILL.md`, `docs/guide.md`, `tests/test_round_notes.py`, `tests/test_steer_docs.py`, `tests/stubs/codex-app-server`, `tests/stubs/claude_agent_sdk.py`, `tests/stubs/agy` | Add `test_1_starting_repair_gets_the_note_in_its_first_brief` and `test_2_running_builder_gets_the_note_in_the_same_round` in `tests/test_round_notes.py`. Exercise both note commands. Cover late delivery to the runner's Codex, Claude and Antigravity builders and to a native subagent. Update `tests/test_steer_docs.py`. Run `tests/test_steer_note.py`, `tests/test_steer_question.py`, `tests/test_land_guides_one_round.py` and `tests/test_tools_native_work.py` to check existing behavior. | | Yes | |

New moving parts: none

## Notes

- The reported failure is in the gap between the runner choosing a repair and the builder receiving its brief. `forge work` can enter checkout preparation during release selection, and `forge land` holds its own lock even while it waits for checks. Use live ownership of the build round, with its identity checked when accepting and draining notes. A land command waiting for checks or a lock held by a build from an older release cannot receive active notes. Give the coordinator the next action in those cases.
- Keep pending notes with the existing local round ownership across linked checkouts on the runner's machine. Synchronize accepting notes with publishing the first brief and closing the round so a note goes to one of those delivery points. Use the existing provider follow-up for an in-flight request and the existing same-subagent handback for native work. Keep the original round's commit, proof, and question handling in force. Leave the existing release selection in place when a note starts a round. Notes do not change approved Scope.
- New repos get the behavior and guidance at initialization or adoption. Existing repos get the behavior on upgrade and the coordinator guidance on `forge sync`. There is no record migration.
