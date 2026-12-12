# A coordinator's note reaches a running worker at once

2 parts · Risks: none one-way · New moving parts: one command (`forge note`) and one local channel for a running Codex turn

## What changes for you

- You can send a note to a Codex agent while its turn is still running: `forge note <item> "<text>"`. The agent reads the note inside the same turn and the same conversation. It does not wait for the turn to end and no new round starts. This works for a builder, a fixer, a plan reader and a `forge ask` question. A code review cannot take a note, because it runs through a separate review tool. For a question, the item is the word `ask`, and the note goes to the question that runs in this checkout. Forge tells you that the agent received the note, or why it did not. (Source: the owner's request, 12 Dec 2026, and the confirmed spec `docs/specs/live-notes.md`)
- `forge work <item> --note "<text>"` on a build round that is running now sends the note into the running Codex turn too. Today it waits in a queue until the turn ends. (Source: the confirmed spec `docs/specs/live-notes.md`, the owner's choice of 14 Oct 2026)
- Claude and Gemini agents and code reviews cannot take a note inside a running turn. For these, and for a Codex turn that is only waiting to try again after a capacity error, `forge note` explains why it refused and leaves the note with you. It shows `forge work <item> --note "<text>"` for a builder or fixer and `forge ask "<text>"` for a question. For a review or a plan read that cannot take a note, `forge next` shows the next step. (Source: the owner's request, 12 Dec 2026)
- A note with empty text, a note to an item Forge does not know, and a note to an item that is not running are each refused with the next step. A note never changes what the item may change. (Source: the owner's request, 12 Dec 2026)
- What each repo gets: a new repo gets `forge note` and the guide text from `forge init`. An existing repo gets the same after it upgrades and runs `forge sync`. Nothing changes in `forge.toml`. A turn that started before the upgrade cannot take a note, and Forge says so. (Source: the owner's request, 12 Dec 2026)

Design: none (the command runs in the terminal)

## Why

When a long turn goes the wrong way, or the coordinator only wants to say "no hurry, take your time", Forge has no way to reach it. The coordinator must wait for the turn to end. On 12 Dec 2026 a long read-only `forge ask` turn on a Codex model could not be told that the question was not urgent. Builder rounds today queue a note until the turn ends (a median of 14 minutes per round), and a question to a model has no note at all. Codex can take new input inside a running turn, so Forge should use it.

## Done when

1. **While a Codex builder, fixer, plan reader or `forge ask` turn runs, `forge note` puts the coordinator's note into that same turn, and Forge says the agent received it.**
2. **`forge work <item> --note` on a running Codex build round sends the note into the running turn instead of queuing it.**
3. **`forge note` explains the next step for empty notes, unknown or idle items, and turns that cannot receive a note, and leaves the text with you.**
4. **New repos get the command and its guide text at init, and existing repos get them on upgrade and sync.**

## Risks

Risks: none one-way. The part reverts with its pull request.

Accepted limits:
- Code reviews run through the pinned Autoreview tool and `codex exec`, which has no way to take input in a running turn, so they get the plain refusal (the owner chose this on 12 Dec 2026).
- A note can reach only a Codex turn that runs on this computer. A round on another machine or in a sandbox takes notes as it does today (FORGE-SANDBOX-2 owns that).
- A Codex agent may read the note late in its turn, or ignore it. Forge shows that Codex took the note, not that the agent acted on it.
- Claude (Agent SDK 0.2.187) takes new input only as the next turn, so Forge does not claim a live note for it. If a later Claude release can, a new story adds it.
- `forge stop` stays as it is. The spec's clean-interrupt item is not part of this story.

## For the builders

### Done-when details

1. `forge note <item> "<text>"` uses the channel from item 2. Add its `COMMANDS` entry to `src/forge/live_note.py`, wire `"note": "live_note"` into `src/forge/cli.py` and its Advanced help group, and update `HELP_GOLDEN` in `tests/test_split_commands.py`. Run the existing help and command-loading tests.
   - Find open runs in Forge's event log using its existing process-liveness check. Identify the kind and family before looking for a channel by run ID. Match named items by exact name across linked checkouts. Use `ask` as the only selector for ask runs and match it to the resolved checkout path. Record that path as metadata on the existing ask run-start event in `src/forge/event_log.py`, including Claude and Gemini asks, which have no channel. If multiple runs match, refuse and tell the coordinator to wait until one remains. If an older ask lacks checkout information and no local ask matches, say Forge cannot identify an ask from before the upgrade in this checkout.
   - Test `test_1_a_note_reaches_a_running_codex_turn` through a build, a fix, a plan read and an ask with the shared Codex stub. Assert one steer with the active turn ID and exact text, one work-log entry, and normal completion of the original command. Use two linked checkouts in the ask case and prove that the other checkout's turn receives nothing.
2. `forge work <item> --note` first tries the channel for the active Codex build or fix and prints success after Codex accepts the steer. Keep the existing queue when no live channel is available or the driver confirms that it could not send the note. If the driver disappears before confirming delivery, tell the coordinator that delivery is unconfirmed and leave the text with them to avoid sending it twice.
   - Use the pinned SDK's `Turn.steer` through the existing driver stdin in `src/forge/codex_turn.py`. The stdin watcher can steer only the active turn. Clear that target when a turn ends and during a capacity retry wait. Return the accepted turn ID or a plain failure. In `src/forge/codex.py`, serialize the request, recorded acknowledgements, notes and stdin close under the same lock. On output EOF, release any sender waiting on a driver reply before joining the listener. Log each confirmed note once with its text, time and turn ID.
   - Use a private, authenticated local endpoint per run in `src/forge/live_note.py`. Use a unique socket in a directory created with mode 0700 on Unix and a unique named pipe on Windows. Create the endpoint record in Forge's local state with access restricted to the current user, using mode 0600 on Unix. Use `send_bytes` and `recv_bytes` with JSON. On exit or error, wake the blocking listener and remove the endpoint and record. Select the open build or fix event before looking up its channel by run ID and ignore records for dead processes. Keep this path free of polling.
   - Update the Codex case in `tests/test_round_notes.py::test_2_running_builder_gets_the_note_in_the_same_round`. Teach the shared app-server stub to handle `turn/steer` while its first turn is held open, then let the test release that turn. Assert one steer, one turn start in the round, and no replay in the next round. Keep the existing queue proof for other providers. Use the same stub to check that the build and note processes exit if the driver closes while a sender waits for confirmation.
3. `forge note` refusals leave the text with the coordinator. For Claude or Gemini, explain that the tool cannot take the note inside its turn. For a code review, say its review tool cannot take a note. For a Codex retry wait, explain that the turn is between attempts. For an open Codex run without a channel, say that it has no live note channel and that runs started before the upgrade cannot receive one. Use the next step for the run kind: `forge work <item> --note "<text>"` for a builder or fixer, `forge ask "<text>"` for an ask, and `forge next` to see the next step for a review or plan read.
   - Refuse blank text with “The note text is empty” and show `forge note <item> "<text>"`. Use `repo.ITEM` only to reject malformed syntax. A well-formed unknown name such as `nonsense` and an idle item with an old thread record both get the no-running-turn reason and `forge next`.
   - Share setup in `test_3_forge_note_refuses_with_the_next_step`. Use existing provider fixtures for a first-round Gemini build and Claude and Gemini asks. Exercise a code review, a capacity retry wait, an open older Codex run, two asks in one checkout, blank text, malformed syntax, an unknown item and an idle item. Check status, reason and next step. Use the existing build fixture to prove a refused note never appears in a later brief.
4. Put the command and fallback guidance in `src/forge/templates/skill.md` and the command row in `README.md`. In `src/forge/templates/brief.md`, tell workers that notes may arrive within a turn and stay within the item's Scope. Use `forge sync` to regenerate the command listing and both checked-in skill copies. The command is the 27th, within the existing ceiling. Cite the story alongside the ceiling in `tests/test_rules.py`.
   - In `test_4_new_and_existing_repos_get_forge_note`, reuse the existing init and installed-release sync fixtures to check the guide text and `forge note --help`. The channel adds no upgrade conversion. Keep the single earlier-to-installed upgrade test as it is.

For both parts, run `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`. Keep the driver changes small and leave `worker.py` within its existing line limit.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| CHANNEL | Send a work note into a running Codex turn | A running Codex build or fix receives a note from the existing work command in the same turn | 2 | `src/forge/live_note.py`, `src/forge/codex_turn.py`, `src/forge/codex.py`, `src/forge/round_notes.py`, `tests/stubs/codex-app-server`, `tests/test_round_notes.py` | Extend `tests/test_round_notes.py::test_2_running_builder_gets_the_note_in_the_same_round`. | | no | |
| CMD | Send a note with the standalone command | The documented command reaches the intended running turn or explains the next step | 1, 3, 4 | `src/forge/live_note.py`, `src/forge/cli.py`, `src/forge/event_log.py`, `src/forge/templates/skill.md`, `src/forge/templates/brief.md`, `README.md`, `docs/commands.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_live_note.py`, `tests/test_split_commands.py`, `tests/test_rules.py` | `tests/test_live_note.py::test_1_a_note_reaches_a_running_codex_turn`, `tests/test_live_note.py::test_3_forge_note_refuses_with_the_next_step`. | CHANNEL | no | |

New moving parts: one command (`forge note`, CMD) and one local channel (a socket or named pipe that exists only while a Codex turn runs, CHANNEL), both needed by Done-when items 1 and 2

## Notes

- CHANNEL has four hand-edited production files and an estimated 50–100 new hand-written test lines, including the stub change. Extend the existing Codex work-note case and share its setup with the driver-exit check.
- CMD has six hand-edited production files and an estimated 180–230 new hand-written test lines. Reuse the provider, command-help and repo setup fixtures. Share the refusal runner and assertions across cases. The two parts touch nine distinct production files because both edit `live_note.py`. Generated guide copies and the command listing are outside those counts.
- Checked in the code. Codex: the pinned SDK exposes `Turn.steer`, and the driver already reads Forge's stdin on a thread. Claude: `claude_turn.py` runs one `query()` from one JSON request and closes stdin, and the Claude Agent SDK queues streaming input as the next turn, so no live note is possible and none is promised. Gemini (Antigravity) runs through its own session protocol with no steering call in Forge's code. Code reviews run through Autoreview and `codex exec` (`src/forge/review_process.py`, `src/forge/review_retry.py`), not through `codex.run`. Native session subagents have no channel to Forge.
- Frequency, harm and cost scale: F 2 (the coordinator steers a running turn weekly), H 2 (a wrong turn runs to its end and burns minutes and tokens), C 2 (about 150 lines and one local channel). 4 against 4 holds.

### Choices made while answering notes

- Decided: code reviews take no live note and get the plain refusal (owner, 12 Dec 2026).
- Keep `forge note` as a single command for all supported item kinds. It gives coordinators one command to remember and fits the existing command limit.
- Use open events to identify running targets. They cover first-round Gemini runs and Claude asks before those runs write a conversation record. Match asks by checkout, and refuse ambiguous targets or older asks whose checkout is unknown, so Forge never has to guess which turn gets the text.
- Keep the existing `forge work --note` queue for runs that cannot accept the live send. For `forge note`, leave refusals with the coordinator, including during a Codex capacity wait. The owner asked for an explicit next step. `forge work --note` can carry the text to a build, `forge ask` can continue the conversation, and `forge next` shows the next step for a review or plan read.
- Refuse blank text with a usable `forge note` example. Use a shared no-running-turn message for a valid unknown name and an idle item because neither has a live target.
- Use one private, authenticated endpoint per run with JSON messages. A blocking listener keeps delivery free of polling. Unique endpoints avoid collisions after a crash. Release waiting senders when the driver exits, and leave unconfirmed text with the coordinator to avoid a duplicate send.
- Keep clean stop, live notes to native subagents, and sandbox delivery outside this story. They have separate tool boundaries, and the sandbox relay has its own story.
- Keep two parts. The first proves delivery from the existing work command and owns the stub change. The second adds the shared command entry point, its refusals and guidance. Use the existing work-note test for the first part and shared fixtures for the second so each distinct behaviour has proof without a second copy of the harness.
