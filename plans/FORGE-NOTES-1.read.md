---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-12T08:12:16.931061+00:00
seconds: 38.762
read_hash: e8e0fad0767fc5cf4a23be93591693e8d5018661
round: 3
passed: yes
doc_seen: e8e0fad0767fc5cf4a23be93591693e8d5018661
spec_seen: b7f95a05820820cc96737975d43e42f04fafd376
notes_seen: 3e16d0008781eef740059a777258604ae3f9d6f4
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice:
loop_reason:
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

1. Blocking: Codex reviewers cannot receive live notes through `codex.py` because reviews run through Autoreview and `codex exec`
  Raise: Plan gap
  Done-when 1 promises live notes for a running Codex reviewer, and Builder details 1 and 3 assume reviewers run through `src/forge/codex.py:578` (`run()`) and `src/forge/codex_turn.py`. In the codebase, reviews never call `codex.run`: `src/forge/review_retry.py:114-172` and `src/forge/review_process.py:46-80` invoke the pinned third-party Autoreview CLI, which launches `codex exec` via `LAUNCHER` (`src/forge/review_process.py:55-64`), has no Codex app-server `turn/steer` channel, and writes no `threads/` item record. `docs/specs/live-notes.md` also placed live notes to reviews out of scope, and `test_1_a_note_reaches_a_running_codex_turn` only tests `forge ask` and `forge work`, so it would pass while reviewers fail.
  Case: normal use - running `forge note <item> "<text>"` while a Codex code review is in progress
  - Open question: Should running Codex code reviews be handled like Claude/Gemini runs (refused plainly with `Next: forge next` because Autoreview runs `codex exec`) instead of taking live notes?
    Touches: Done-when 1 and Done-when 3 (reviewer turns)
    Why we ask: Supporting `turn/steer` for reviewers requires replacing how Autoreview invokes Codex, whereas refusing reviewers plainly with `Next: forge next` fits the existing `codex.py` channel and `repo.record_run` events (`src/forge/review_retry.py:220`).
    Default: Move Codex reviewers out of Done-when 1 and into Done-when 3's plain refusal (`Next: forge next`).
    Why this default: It matches the confirmed spec (`docs/specs/live-notes.md`) and avoids rewriting the pinned Autoreview boundary.
    If the default stands: `forge note` steers Codex builders, fixers, cold readers and `forge ask`, and refuses running reviewers plainly with `Next: forge next`.
    Due: 2026-12-19
  Gain 5, Work 2, Harm 3
  Disposition: cut Limit live delivery to turns that use the Codex app server. Code reviews keep the refusal the owner chose.

2. Blocking: Detecting running items from `threads/` records misses Gemini builds/reads/asks, Claude asks, idle vs pre-upgrade turns, and per-checkout `forge ask`
  Raise: Plan gap
  `src/forge/state/run_files.py:20-30` stores records in four folders (`threads/task/`, `threads/fix/`, `threads/read/`, `threads/ask/`) where fix and spec slugs can share a name, and those `.json` files persist after a turn ends, so reading a record without checking liveness cannot distinguish an idle item (whose `note_channel` was removed) from a pre-upgrade running Codex turn. First-round Antigravity (Gemini) builds (`src/forge/worker.py:1114-1131`), Gemini reads (`src/forge/antigravity.py:510-511`), and Gemini/Claude `forge ask` turns (`src/forge/ask.py:113-115`) write their `threads/` record only after the turn finishes, and Claude `ask` writes under `threads/read/ask-<8hex>.json` (`src/forge/story.py:1083`), not `threads/ask/`; open runs with `family`, `kind`, `item`, and process identity are instead tracked in `repo.record_run` (`src/forge/event_log.py:41-52`, `src/forge/state/event_log.py:192-209`). In addition, `src/forge/ask.py:74-80` takes a per-checkout lock only when `family == "antigravity"` (not for Codex or Claude, contradicting Builder details 1's claim that the machine lock refuses two asks in one checkout), and `.git/forge/` is shared across worktrees (`src/forge/repo.py:456-461`), so registering one repo-wide `ask` name collides across linked checkouts instead of keying by checkout as `src/forge/ask.py:58-59` does with `antigravity._key(top)`. Because `test_1` omits `forge read` and `test_3` omits Gemini and `forge ask`, the planned tests would pass while these paths fail.
  Case: normal use - running `forge note` during a first-round Gemini build, a Claude or Gemini ask, a Codex cold read, an idle item with a prior record, or concurrent `forge ask` turns in two worktrees
  Gain 5, Work 2, Harm 3
  Disposition: cut Limit lookup to open runs with a single matching target. An ask must belong to this checkout.

3. Blocking: `src/forge/cli.py` is missing from Scope, `HELP_GOLDEN` breaks, and `tests/test_round_notes.py` deadlocks on Codex
  Raise: Plan gap
  `src/forge/cli.py:26-42` does not auto-discover commands from `COMMANDS`; `"note": "live_note"` must be added to `ROUTES` (and placed in `EVERYDAY` or `Advanced`), which changes `forge --help` and fails `HELP_GOLDEN['']` in `tests/test_split_commands.py:27-68` (exercised by `tests/test_split_commands_rest.py:54` and `tests/test_commands_load_only_their_owner.py:124`). Neither `src/forge/cli.py` nor `tests/test_split_commands.py` is in Scope or Builder details. In addition, `tests/test_round_notes.py:146-196` runs `forge work ITEM --note NOTE` while `tests/stubs/codex-app-server:53-58` is paused inside `finish_turn` waiting for `STUB_CODEX_WAIT_FOR` on its only thread without reading `sys.stdin`: steering that running Codex turn via Done-when 2 deadlocks for 60 seconds until the stub times out, and lines 47 and 193-196 assert `"Note queued for <ITEM>.\n"` and two `turn/start` calls, which contradict Done-when 2 yet are omitted from Builder details 2.
  Case: normal use - implementing `NOTE` and running `tests/test_round_notes.py` and `tests/test_split_commands_rest.py`
  Gain 4, Work 1, Harm 2
  Disposition: cut Drop the assumptions that the CLI loads the command automatically and that the Codex test still needs a queued second turn.

4. Blocking: Item 4's validation accepts `"nonsense"` under `repo.ITEM` and prints a broken `forge work --note` command for empty `forge note` text
  Raise: Plan gap
  Builder details 4 validates the item with `repo.ITEM` and tests `forge note nonsense "x"` as a non-matching item, but `src/forge/state/item_records.py:28` defines `ITEM` with `(?P<fix>[a-z0-9][a-z0-9-]*)`, which matches `"nonsense"` as a valid fix slug; `repo.ITEM` alone rejects only malformed syntax, not unknown items. Builder details 4 also reuses `worker.REFUSALS["empty_note"]` (`src/forge/worker.py:97`: `("The --note text is empty.", 'forge work {item} --note "<text>"')`), which for `forge note ask ""` or `forge note FORGE-NOTES-1 ""` cites `--note` and prints an invalid `forge work` command instead of `forge note {item} "<text>"`.
  Case: normal use - running `forge note nonsense "x"` or `forge note ask ""`
  Gain 4, Work 1, Harm 2
  Disposition: cut Use item syntax only to reject malformed names. Use the open run to decide whether a valid name can receive a note, and keep empty-text guidance on `forge note`.

5. Blocking: `multiprocessing.connection` channel uses pickle `recv()` over a predictable temp-folder socket and risks `accept()` shutdown hangs on Linux and Windows
  Raise: Security
  Builder details 1 opens `multiprocessing.connection.Listener` at a deterministic hashed path in the shared machine temp folder, writes `{address, key}` to the item record via `write_record` (`src/forge/state/run_files.py:44-55`, default permissions), and exchanges dicts over the connection. `Connection.recv()` deserializes with `pickle.loads()`, so any local user who can read the record key can execute arbitrary code in the running Forge process; use JSON over `recv_bytes()`/`send_bytes()` with a `0700` socket directory and a unique per-run socket name. A deterministic socket path also fails with `EADDRINUSE` after a crash or `forge stop`, and closing `Listener` from the main thread without waking the blocked `accept()` thread (and synchronizing `driver.stdin` writes/close in `src/forge/codex.py:666-670,836-837` and unblocking in-flight waiters on EOF) hangs turn exit on Linux and Windows (`.github/workflows/forge-next.yml:56`).
  Case: normal use - opening and closing the local live-note channel on every Codex turn across macOS, Linux and Windows
  Gain 4, Work 1, Harm 4
  Disposition: cut Limit the channel to private per-run endpoints and JSON bytes. End the channel and release waiting senders when the driver exits.

6. Advisory: `Split: NOTE → CHANNEL + CMD` because `NOTE` covers five Done-when items
  Raise: Plan gap
  `NOTE` covers Done-when items 1, 2, 3, 4 and 5 (above the three-item ceiling) and bundles two separately demonstrable outcomes that do not both edit `src/forge/codex.py` or `src/forge/codex_turn.py`: `CHANNEL` (Done-when 2 plus the Codex channel core in `src/forge/codex_turn.py`, `src/forge/codex.py`, `src/forge/live_note.py`, `src/forge/round_notes.py`, `src/forge/templates/brief.md`, `tests/stubs/codex-app-server`, `tests/test_round_notes.py`, `tests/test_live_note.py`) and `CMD` (`After: CHANNEL`, adding `forge note`, its refusals, `src/forge/cli.py` + `HELP_GOLDEN` wiring, and `src/forge/templates/skill.md` + `forge sync` outputs).
  Gain 3, Work 2, Harm 1

## Round 2

7. Advisory: `live_note.find` cannot filter open runs to those with a channel file, and non-Codex `ask` runs record no `checkout` in `run start`
  Raise: Plan gap
  Builder details 1 (`plans/FORGE-NOTES-1.md:44`) says `live_note.find(top, item)` reads open `run start` events "and keeps those whose run has a channel file for this checkout", which would discard the no-channel runs (Claude, Gemini, code reviews, and pre-upgrade Codex turns) that Builder details 4 (`plans/FORGE-NOTES-1.md:48`) requires `forge note` to recognize and refuse by kind. In addition, `repo.record_run` (`src/forge/event_log.py:41-52`, called by `src/forge/story.py:1041` and `src/forge/antigravity.py:489`) does not write a `checkout` field on `run start` events, so matching a non-Codex `ask` to the current checkout requires either not filtering no-channel runs by channel file or checking `checkout_root` from `machine.entries()` (`src/forge/machine.py:267`).
  Gain 2, Work 1, Harm 1

8. Advisory: `CHANNEL` changes `forge work --note` for running Codex builds without updating `src/forge/templates/brief.md` until `CMD`
  Raise: Gate
  `CHANNEL` (`plans/FORGE-NOTES-1.md:55`) enables live mid-turn note delivery for running Codex builds via `forge work <item> --note`, while the matching update to `src/forge/templates/brief.md` (telling builders a note can arrive mid-turn inside Scope) sits in `CMD` (`plans/FORGE-NOTES-1.md:56`). `AGENTS.md` marks it P1 when changed commands or steps for coordinators or builders lack a matching update in `src/forge/templates/skill.md` or `src/forge/templates/brief.md`, so moving the `brief.md` edit into `CHANNEL` avoids a review stop on `CHANNEL`'s pull request.
  Gain 3, Work 1, Harm 1

## Round 3

9. Advisory: `CMD`'s `Tests` cell omits `test_4_new_and_existing_repos_get_forge_note` for Done-when 4
  Raise: Plan gap
  `CMD` covers Done-when items `1, 3, 4` and Builder details 4 (`plans/FORGE-NOTES-1.md:52`) specifies `test_4_new_and_existing_repos_get_forge_note`, but `CMD`'s `Tests` column (`plans/FORGE-NOTES-1.md:61`) lists only `test_1_a_note_reaches_a_running_codex_turn` and `test_3_forge_note_refuses_with_the_next_step`, dropping `test_4_new_and_existing_repos_get_forge_note` when Done-when 5 was renumbered to 4.
  Gain 2, Work 1, Harm 1
