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

1. Publish which build round is starting when Forge commits to it, before announcing the repair or waiting for a builder. A note from another checkout of the same repo reaches that round's first brief under “From the coordinator,” alongside the failed check. For a single item, route both `forge work <item> --note` and `forge land <item> --note` before release selection or checkout preparation. If a build round can receive the note, the land lock does not block delivery. Use the existing start path only if the command sees no live build lock and can claim the existing per-item land lock before it prepares the checkout. This keeps the path for a fresh command that answers a stopped worker's question. Prove startup delivery by pausing an actual `forge land` repair before its first builder request. Send a note in a second Forge process and check the first request for the failure and the note.
2. Once the first request has started, deliver the note at the next point Forge can send a message to the same conversation or subagent, before it records the round as finished. Reuse the existing follow-up or native handback path, with the same round and builder place. A receipt confirms the note was queued. Keep accepted notes in order and clear them when their round ends. A note targets the round that the command first sees, including a round that still holds the build lock while it finalizes. Check that round's identity again when accepting the note. Prove that the same builder receives a late note before the round finishes and that the next round receives no copy. For a native builder, exercise the handback that keeps the same subagent and lets the coordinator pass on the note before completing the handback.

   Both commands exit with status 1 in these cases. They give no queued receipt and neither prepare the checkout nor start another round.

   - The targeted round has stopped, is in finalization, or loses its identity before Forge can queue the note. Print “That build round for {item} no longer accepts notes.” Give `Next: run forge next for the current step.` Forge leaves any later round alone.
   - A live build lock has no round-note information, as with a build from an older Forge release. Print “The current build of {item} cannot receive notes.” Give `Next: wait for the build to end, then run forge next.`
   - There is no live build lock and a land run holds the land lock, including during close or a wait for checks. Print “The land run for {item} has no active build round to receive the note.” Give `Next: wait for the land run to end, then run forge next.`

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| NOTE | Send notes to the active builder | Use the existing per-item build ownership and message paths to deliver notes through startup and completion. Update the coordinator guide. | 1, 2 | `src/forge/cli.py`, `src/forge/repo.py`, `src/forge/land.py`, `src/forge/worker.py`, `src/forge/codex.py`, `src/forge/native.py`, `src/forge/round_notes.py`, `src/forge/templates/skill.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/SKILL.md`, `docs/guide.md`, `tests/test_round_notes.py`, `tests/test_steer_docs.py`, `tests/stubs/codex-app-server`, `tests/stubs/claude_agent_sdk.py`, `tests/stubs/agy` | Add `test_1_starting_repair_gets_the_note_in_its_first_brief` and `test_2_running_builder_gets_the_note_in_the_same_round` in `tests/test_round_notes.py`. Exercise both note commands. Cover late delivery to the runner's Codex, Claude and Antigravity builders and to a native subagent. In the same file, add `test_3_note_refuses_when_no_round_can_accept_it`. Run both note commands during a land check wait, against a live build lock without round-note information, during a round's finalization while it still holds its lock, and when a targeted round ends before the write. Check status 1, the specific message and next action, no receipt, no checkout changes, and no new builder request. Verify a later round gets no copy of the refused note. Update `tests/test_steer_docs.py`. Run `tests/test_steer_note.py`, `tests/test_steer_question.py`, `tests/test_land_guides_one_round.py` and `tests/test_tools_native_work.py` to check existing behavior. | | Yes | |

New moving parts: none

## Notes

- The reported failure is in the gap between the runner choosing a repair and the builder receiving its brief. `forge work` can enter checkout preparation during release selection, and `forge land` holds its own lock even while it waits for checks. Use the live build owner and check its round identity when accepting and delivering notes. Apply the refusals in Done-when details before checkout preparation.
- Keep pending notes with the existing local round ownership across linked checkouts on the runner's machine. Synchronize accepting notes with publishing the first brief and closing the round so a note goes to one of those delivery points. Use the existing provider follow-up for an in-flight request and the existing same-subagent handback for native work. Keep the original round's commit, proof, and question handling in force. Leave the existing release selection in place when a note starts a round. Notes do not change approved Scope.
- New repos get the behavior and guidance at initialization or adoption. Existing repos get the behavior on upgrade and the coordinator guidance on `forge sync`. There is no record migration.

### Choices made while answering notes

- Use the same land lock for both note commands when they would start work. This keeps either command from starting a build while `forge land` closes the item or waits for checks.
- Use the first round the command sees as its target. A note that arrives during finalization or loses its target before the write returns status 1. This keeps the guidance out of a later round. A fresh command can still answer a stopped worker once the item is idle.
- Return status 1 with a specific reason when a build from an older release or a land run without a build round cannot receive the note. Tell the coordinator to wait for that run to end before checking `forge next`. For a round that no longer accepts notes, send the coordinator straight to `forge next` so they can see the current step.
