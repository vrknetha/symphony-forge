---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-02T09:51:55.227658+00:00
seconds: 82.977
read_hash: 152cb580a09f69ddf6a19002c24c1d73742ba13b
round: 2
passed: yes
doc_seen: 152cb580a09f69ddf6a19002c24c1d73742ba13b
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 83257e2988da43e1170c9bbd073365eacbd4bc70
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

1. Blocking: `forge work <item> --note` while `forge land` is closing or waiting for checks contradicts Notes and launches a concurrent builder round.
   Raise: Plan gap
   Case: normal use - coordinator runs `forge work <item> --note` while the runner's `forge land` is closing or waiting for CI checks
   `src/forge/land.py:124-129` holds `.git/forge/land-<item>.lock` throughout `close.close(step)` (`src/forge/land.py:225`) while no build lock (`threads/.../<item>.lock`) is held, and `src/forge/worker.py:151-168` (`prepare`) and `src/forge/worker.py:181-471` (`_work`) never check `land-<item>.lock`. Following Done-when details 1 ("Keep the existing behavior when there is no active round") lets `forge work <item> --note` enter `prepare()`, merge `origin/<default>`, commit `{item} is working`, and start a concurrent builder inside the worktree `forge land` is actively closing, directly contradicting Notes ("A land command waiting for checks ... cannot receive active notes. Give the coordinator the next action in those cases"). Pin that both `forge work <item> --note` and `forge land <item> --note` refuse with a clear next action when `land-<item>.lock` is held without an active build round.
   Gain 4, Work 1, Harm 3
   Disposition: keep Both note commands refuse before checkout preparation when a land run owns the item without an active build. The existing land lock also guards a new start.

2. Blocking: Unproven: item 2: The stopped/finished targeted-round rule contradicts the no-active-round fallback, and none of the plan's refusal paths are pinned or covered by `Tests`.
   Raise: Plan gap
   Case: normal use - coordinator sends `--note` while a round is closing, while a build from an older Forge release holds the lock, or while `forge land` waits for checks
   Neither `forge work <item> --note` (`src/forge/worker.py:987-995`) nor `forge land <item> --note` (`src/forge/land.py:1114-1131`) takes a round ID, so Forge cannot tell that a note sent after a round releases its lock targeted the finished round rather than starting a new round under Done-when details 1. Pin what defines a targeted round that has already stopped or finished before Forge can accept a note (a round still holding `.lock` in its closing/finalizing phase such as `src/forge/worker.py:450-464` or `src/forge/native.py:419-424`, or a live round whose identity ends/changes before the guarded queue write) and specify its exit status and next action. Also pin the refusal messages, next actions, and proving tests in `NOTE`'s `Tests` cell for all three refusal paths named in Done-when details 2 and Notes (`forge land` waiting for checks, an older-release build lock lacking round-note metadata in `src/forge/codex.py:1052`, and a closing/stopped targeted round); the currently listed tests would pass even if those refusals were missing or fell through to generic lock refusals.
   Gain 4, Work 2, Harm 2
   Disposition: keep A command keeps the first round it sees as its target. The plan defines the three refusals and requires command tests for the messages, next actions, and absence of a new round.

3. Advisory: Validate empty `--note` and refuse `--tool` combined with `--note` before routing to an active round.
   Raise: Plan gap
   Empty-note validation currently runs inside `worker._work` (`src/forge/worker.py:184-185`), after `repo.check_pin` (`src/forge/cli.py:153-156`) and `worker.prepare` (`src/forge/repo.py:950-952`), and existing tests (`tests/test_steer_note.py:11-14`, `tests/test_land_guides_one_round.py:75-78`) only cover blank notes with no active round. Both `forge work` (`src/forge/worker.py:990-992`) and `forge land` (`src/forge/land.py:1118-1120`) also accept `--tool` with `--note`; routing to an active round before `worker._work` must still refuse blank notes and refuse `--tool` rather than printing a queued receipt while silently ignoring a requested builder switch.
   Adds work: refuse `--tool` combined with `--note` on an active round; F 1 x H 2 = 2; 2 x C = 2
   Gain 2, Work 1, Harm 1

4. Advisory: `User-facing` is `Yes` in the `NOTE` task row despite `Design: none`.
   Raise: Plan gap
   `User-facing: Yes` turns on `user_facing` in `src/forge/worker.py:645-646`, `src/forge/worker.py:690-694`, and `src/forge/worker.py:831-836` (injecting frontend, `DESIGN.md`, `impeccable`, and `Live run:` instructions into this CLI/backend task's brief) and routes to `role = "frontend"` and `[models.design]` under `workers = "split"` or `"claude"` (`src/forge/repo.py:777-780`, `src/forge/worker.py:208`, `src/forge/worker.py:219`). Set `User-facing` to `no`.
   Gain 2, Work 1, Harm 1

5. Advisory: `src/forge/codex.py` and `src/forge/repo.py` sit at the 1,200-line ceiling enforced by `test_5_forge_stays_small`.
   Raise: Plan gap
   `src/forge/codex.py` is already 1,200 lines (zero headroom) and `src/forge/repo.py` is 1,194 lines (six lines of headroom), while `tests/test_rules.py:62-67` fails any module over 1,200 lines. Note in the task or Notes that new lock/queue logic belongs in `src/forge/round_notes.py` so edits to `codex.py` and `repo.py` stay within the 1,200-line limit.
   Gain 2, Work 1, Harm 1

## Round 2

6. Advisory: Release a pre-claimed `land-<item>.lock` before `repo.check_pin` spawns a child Forge process (and hand it off inside the same process for `land.land`).
   Raise: Plan gap
   Done-when details 1 now claims `land-<item>.lock` before release selection (`src/forge/cli.py:153-156`, `src/forge/repo.py:950-960`) when a single-item `--note` command falls through to the start path. If the parent still holds that lock when `repo.check_pin` spawns a child via `land.checkout_pin` (`src/forge/repo.py:957-960`, `src/forge/land.py:72-86` — hit whenever `forge land` runs from another checkout in `forge-source`) or `repo.run_release` (`src/forge/repo.py:999-1006`), the child process will fail to claim `land-<item>.lock` and refuse itself (the same reason `repo.resume_pin` calls `land._release_lock()` at `src/forge/repo.py:1022-1024`), and `land.land()` (`src/forge/land.py:124-129`) would also refuse a second open handle in the same process unless it reuses the claimed lock. Ensure the pre-claimed lock is released before any child-process handoff in `check_pin` and reused by `land.land()` in-process.
   Gain 3, Work 1, Harm 2
