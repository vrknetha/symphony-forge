---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-07T20:59:02.766807+00:00
seconds: 54.835
read_hash: e338159b3b27c6ee49409a3e2df874237ad95a9b
round: 2
passed: yes
doc_seen: e338159b3b27c6ee49409a3e2df874237ad95a9b
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 7ab1da2dc9899fcf31c7e57e85188455440b3ab2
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

1. Blocking: `Done when 1` contradicts `Done-when details 1` (and `Risks: none`) when a host fails the live wait-delivery proof.
   Raise: Plan gap
   `plans/FORGE-RUNVIEW-1.md:20` (owner-approved `Done when 1`) requires proving and shipping wait-and-resume instructions for both Codex and Antigravity, and `plans/FORGE-RUNVIEW-1.md:26` states `Risks: none`. Under `## For the builders` (which the owner does not see at approval), `plans/FORGE-RUNVIEW-1.md:32` adds a fallback to record where the proof stopped and leave that host's guide update pending, while `src/forge/templates/skill.md:200` currently says `No host can wake an idle chat.`. Because `src/forge/templates/brief.md:36-38` and `src/forge/templates/skill.md:1835-1836` judge `Not done` strictly against the numbered owner-approved `Done when` text, following detail 1 when either host fails the live check fails `Done when 1` without owner approval (compare `plans/FORGE-AGYCHAT-1.md:24-26,30`, which puts its live-proof fallback in `Done when` and `Risks`).
   Case: normal use - Codex or Antigravity fails the live background-wait delivery proof during `ALERTS`, so the builder cannot both follow detail 1's pending fallback and satisfy owner-approved `Done when 1`.
   Gain 4, Work 1, Harm 3
   Disposition: keep Both hosts still have to pass. The plan removes the partial-proof fallback and names the live delivery risk.

2. Blocking: `VIEW` waits on `ALERTS` (`After: ALERTS`) solely because both list shared coordinator guide files that `plan_scope` already allows in parallel.
   Raise: Plan gap
   `plans/FORGE-RUNVIEW-1.md:48-49` gives `ALERTS` (`src/forge/stops.py`, `src/forge/windows_notice.py`) and `VIEW` (`src/forge/nextstep.py`, `src/forge/cli.py`, `src/forge/machine.py`, `src/forge/runner_view.py`) disjoint runtime Scopes, and `stops.open_list` (`src/forge/stops.py:124-144`) already exists on the default branch. `plans/FORGE-RUNVIEW-1.md:56-57` states that `After: ALERTS` exists only so `ALERTS` edits `src/forge/templates/skill.md` before `VIEW` adds the terminal instructions, even though they own separate paragraphs. `src/forge/task.py:18-21,737-738` already exempts `COORDINATOR_GUIDES` (`src/forge/templates/skill.md`, `docs/commands.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`) from Scope overlap in `src/forge/plan_scope.py:9-29`. Split: remove `After: ALERTS` from `VIEW` so both tasks run in parallel, or move shared guide wording to a small last wiring task.
   Case: normal use - `VIEW` is serialized behind `ALERTS`'s manual Codex, Antigravity, and Windows live checks solely over shared coordinator guide paths.
   Gain 4, Work 1, Harm 1
   Disposition: cut Remove the order requirement because the two parts edit separate guide paragraphs.

3. Blocking: Item 3 leaves the Windows helper test-capture boundary unpinned and omits `tests/test_runner_answers_builder_questions.py`, which asserts no Windows notices through `_install_notifier`.
   Raise: Plan gap
   `plans/FORGE-RUNVIEW-1.md:40-42` specifies a Win32 `IUserNotification` helper in `src/forge/windows_notice.py` and asks `ALERTS` to capture Windows delivery at the helper boundary in `tests/test_runner_stops_one_item_and_tells_the_owner.py`. Today `_install_notifier` (`tests/test_runner_stops_one_item_and_tells_the_owner.py:37-42`) intercepts macOS/Linux delivery by placing an `osascript` or `notify-send` stub on `PATH`, while tests may not import `forge` (`tests/test_rules.py:38-41`) and production code may not add a test-detection branch (`src/forge/templates/brief.md:557`). The plan neither pins what boundary `_install_notifier` stubs on Windows nor how Linux-only PR CI (`.github/workflows/forge.yml:62,222`) exercises the Windows notification path. Moreover, `tests/test_runner_answers_builder_questions.py:21,98-99,148-149` imports `_install_notifier` and asserts `notices == []` when `os.name == "nt"`, so recording Windows owner-stop notices in `_install_notifier` breaks those cases on Windows without updating that file.
   Case: normal use - `ALERTS` updates `_install_notifier` to capture Windows owner-stop notices with no pinned `PATH`/helper boundary and breaks `tests/test_runner_answers_builder_questions.py` on Windows.
   Gain 4, Work 2, Harm 2
   Disposition: keep Pin the helper launch, run its transport checks on Windows, and include the tests that share the notice fixture.

4. Blocking: Item 2 leaves the stop source (`stops.open_list` vs `machine.needs_you`) and key inputs (`--wait --watch`, outside a Forge repo, no prior merges, non-TTY stdin) unpinned.
   Raise: Plan gap
   `plans/FORGE-RUNVIEW-1.md:37` tells `VIEW` to reuse the snapshot behind `forge lanes --json` (which computes `machine.needs_you` at `src/forge/machine.py:543-570,622`) and also read `stops.open_list` (`src/forge/stops.py:124-144`). `stops.open_list` reads only `.git/forge/runner.json`, returns raw item IDs `(item, reason, step)` without plain titles (while `docs/design/FORGE-RUNVIEW-1/SCREENS.md:45-48` shows plain titles), and does not catch per-repo `OSError`/`CalledProcessError`/`Refused` (unlike `src/forge/machine.py:568`). `machine.needs_you` detects non-runner worktree stops, but returns `{"title", "repo_name", "repo_root"}` with no `item` ID, `reason`, or `step`, so the two cannot be merged or deduplicated without a rule. Item 2 also leaves unpinned: refusing `--wait` combined with `--watch` (compare `src/forge/cli.py:140-142` and `src/forge/machine.py:589`); behavior outside a Git/Forge repo (`src/forge/nextstep.py:146` refuses via `repo.root()`, whereas `src/forge/machine.py:583` and `tests/test_pane_data.py:79-82` work outside any repo) and in a repo with no Forge merges yet (`Last merge:`); and non-TTY stdin handling where POSIX `termios` fails and Windows `msvcrt.kbhit()` ignores pipes.
   Case: normal use - a builder implementing `src/forge/runner_view.py` must ask how `stops.open_list` and `machine.needs_you` interact, whether plain titles or item IDs render, what `--watch` does outside a repo or with `--wait`, and how piped stdin behaves.
   Gain 4, Work 2, Harm 2
   Disposition: keep Use the runner's recorded stops for their next steps and state the supported inputs and empty-history display.

5. Blocking: Unproven: item 2: `test_2_terminal_view_follows_runner_activity` does not verify read-only/offline guarantees, failed-refresh recovery, idle/last-merge output, or narrow layout.
   Raise: Test
   `plans/FORGE-RUNVIEW-1.md:35,37` requires `--watch` to skip `_queue()` writeback and `lane left` events (`src/forge/machine.py:846-853`), skip `machine.remember()`, `runner.wake()`, and `doctor.tidy_finished()` (`src/forge/cli.py:171-182`), make no `gh` calls, retain the last good display with its age on snapshot failure and recover on the next good read, render idle/last-merge, and truncate for narrow terminals. `plans/FORGE-RUNVIEW-1.md:39` scopes the only CLI test (`tests/test_runner_terminal_view.py::test_2_terminal_view_follows_runner_activity`) solely to build, test, review, and owner-stop transitions and clearing the stop. A broken implementation that calls `machine.view()` (writing back `agent-runs.json` and appending `lane left`), wakes the runner, registers the repo, calls `gh`, or crashes on a failed refresh would still pass that test.
   Case: normal use - `forge next --watch` leaks queue writeback, runner wakes, or crashes on a transient snapshot read error while `test_2_terminal_view_follows_runner_activity` stays green.
   Gain 4, Work 2, Harm 2
   Disposition: keep Extend CLI proof to cover the read-only and offline guarantees, refresh recovery, idle display and narrow layout.

6. Advisory: Simpler: `New moving parts: one short-lived Windows notification helper (item 3)` → state why the standard library or platform call directly will not do.
   Raise: Moving part
   `plans/FORGE-RUNVIEW-1.md:51` maps the helper to item 3, but gives no reason why a lower rung cannot be used (such as `IUserNotification::Show` blocking the calling process until the balloon expires, which would stall the runner loop in `src/forge/runner.py:398`). Record that reason on the `New moving parts` line or call the platform directly if non-blocking.
   Gain 2, Work 1, Harm 1

7. Advisory: Trap: 1,200-line module limit: item 2 edits `src/forge/nextstep.py`, which is already at 1,200 lines.
   Raise: Plan gap
   `src/forge/nextstep.py:1-1200` has exactly 1,200 lines, and `tests/test_rules.py:62-67` (`test_5_forge_stays_small`) fails on any module over 1,200 lines. `plans/FORGE-RUNVIEW-1.md:35` directs `VIEW` to add `--watch` to `COMMANDS` in `src/forge/nextstep.py:26-32` without flagging the zero-line headroom (compare `plans/FORGE-RUNNER-2.md:53` and `plans/FORGE-AGYCHAT-1.md:39`); keeping the flag inline on line 30 (with routing in `src/forge/cli.py:150`) or moving a helper out is needed to pass `test_5_forge_stays_small`.
   Gain 2, Work 1, Harm 1

## Round 2

No findings.
