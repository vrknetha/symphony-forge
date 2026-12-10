---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-10T08:08:30.530978+00:00
seconds: 426.837
read_hash: 8e774ba6f406c5ab613ba56a5accf9af4a797e16
round: 2
passed: yes
doc_seen: 8e774ba6f406c5ab613ba56a5accf9af4a797e16
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 7aeeba892271bdfc7799323a4bcfa5646868cc86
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

1. Blocking: `RECOVERY` and `RESUME` contradict each other on which commands use recovery, leave the shared recovery interface and Scope misaligned, and overlook `src/forge/repo.py`'s 1,200-line ceiling.
   Raise: Plan gap
   Case: normal use - Running `forge land` or `forge close` on an older branch after an upgrade merges (or from a stale local default checkout) hits `src/forge/cli.py:119-133` (source-checkout forwarding) and `src/forge/cli.py:153-156` -> `src/forge/repo.py:940-1007` (`check_pin`) before reaching `land.py` or `close.py`.
   Done-when detail 2 (owned by `RECOVERY`, which owns `src/forge/repo.py` and `src/forge/cli.py`) says to keep ordinary pin checks for commands other than `work` and `fix drop`, while Done-when detail 1 (owned by `RESUME`, whose Scope omits `src/forge/repo.py` and `src/forge/cli.py`) requires `land` and `close` to choose the shared recovery path before handing off to the old checkout even when the local default checkout still pins the old version. At `src/forge/repo.py:986-1006`, once `origin/<default>` upgrades to `__version__`, `_older(landed)` is false, so `check_pin` hands `land` and `close` to the old release via `uv`, and at `src/forge/repo.py:995-997` refuses `work` from a stale default checkout with `pin_elsewhere` once `worker.prepare()` merges `origin/<default>` into the worktree (or hands off to the old release after `src/forge/worker.py:164` aborts a conflicting merge).
   Neither task pins the shared recovery contract that `RECOVERY` creates and `RESUME` consumes: the shared module/function name, the exact command set (`work`, `fix drop`, `land`, `close`), whether `check_pin` fetches `origin/<default>` when stale before comparing pins, and the environment variable carried through Git hooks and `src/forge/githooks.py:92-95` / `src/forge/sync.py:81-85`. In addition, `src/forge/repo.py` is already 1,194 lines (6 lines below the 1,200-line limit in `tests/test_rules.py:62-67`), so `RECOVERY` needs a dedicated helper module (or pinned extraction) in Scope just as it does with `src/forge/fix_drop.py` for `src/forge/task.py`.
   Gain 4, Work 2, Harm 3
   Disposition: keep One selector covers recovery before either pin or source dispatch, with the fetch rule, hook handoff and task ownership in the plan, because an older checkout can otherwise intercept the command.

2. Blocking: `RESUME` omits `src/forge/templates/skill.md` and its synced host copies from Scope, leaving the coordinator guide contradicting Done-when 1.
   Raise: Gate
   Case: normal use - Coordinators reading `src/forge/templates/skill.md` after `RESUME` merges are still told that `close` stops on an older branch pin and requires manual `forge work` and `forge close`, with no mention of automatic post-upgrade resume.
   `src/forge/templates/skill.md:1182-1183` currently instructs coordinators: "If close stops because the branch pins an older release than the default branch, run `forge work <item>` to merge the default branch. Then run `forge close <item>` again.", and `src/forge/templates/skill.md:174-200` lists the runner's automatic behaviors without post-upgrade refresh/resume. `RESUME` lists only `src/forge/templates/brief.md` in Scope, while only `RECOVERY` (covering items 2 and 3) lists `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, and `.codex/skills/forge/SKILL.md`. This violates the repo review rule requiring a matching update in `src/forge/templates/skill.md` for changed coordinator steps; `src/forge/task.py:18-21,737-738` already allows both parts to share `COORDINATOR_GUIDES` without Scope overlap (keeping the `merge \`origin/<default>\` into` guidance checked by `tests/test_old_branches_explain_their_forge_pin.py:32,86` for non-recovery commands).
   Gain 4, Work 1, Harm 2
   Disposition: keep RESUME ships the coordinator guide and both synced copies because it changes what coordinators do after an upgrade.

3. Blocking: Reconsidering a parked old-version stop without clearing `told[item]` swallows merge-conflict notices and retries conflicting branches in a loop.
   Raise: Plan gap
   Case: normal use - An open branch previously parked on the old close version refusal hits a merge conflict after an upgrade merges (the primary risk in `## Risks`).
   `src/forge/stops.py:56-72` computes an item's stop signature from `[HEAD, state_text, question]`, and `src/forge/stops.py:402-415` (`ended`) returns early at line 407 whenever `data["told"].get(item) == sig` without writing a new `[stop ...]` entry to `runner.log` or notifying the owner. On a merge conflict, `src/forge/close.py:228-238,823-825` aborts the merge without changing `HEAD`, `.factory` state, or `codex.record(...).get("question")`, so `_sig()` is identical. If `RESUME` reconsiders a parked item only by bypassing `stops.parked()` at `src/forge/runner.py:708,815` without first clearing `data["told"][item]` (while keeping `data["stopped"]` intact), `stops.ended()` will drop the conflict notice and leave the old version-refusal entry as the latest stop in `runner.log`, causing subsequent passes to reconsider and retry the conflicting merge repeatedly.
   Gain 4, Work 1, Harm 2
   Disposition: keep Clear only the obsolete notice when taking eligible work so a conflict at the same head is reported and stays parked. The test checks that a later scan leaves it parked.

4. Blocking: Unproven: item 1: `forge upgrade` waking the installed runner after opening its pull request, including the `FORGE_NO_RUNNER` suppression and existing-repo upgrade transition.
   Raise: Test
   Case: normal use - A user runs `forge upgrade` to install a new release; the runner started at `src/forge/upgrade.py:304` goes idle while `_update_tools`, `sync`, and `close` run, and `close` opens the upgrade pull request.
   At `src/forge/upgrade.py:307`, `needs_install` sets `os.environ["FORGE_NO_RUNNER"] = "1"` before `sync` (`:312`) and `close` (`:336`). Because `"FORGE_NO_RUNNER"` is in `src/forge/runner.py:19` (`_SKIP_ENV`), both `runner.wake()` (`runner.py:127`) inside `close` and any post-`close` call to `runner.resume_after_install()` (`runner.py:166`, which also returns early when `active()` is true without touching `runner.wake`) become no-ops unless `upgrade.py` preserves the caller's original `FORGE_NO_RUNNER` state and explicitly wakes/nudges the installed runner. In addition, existing repos upgrading from `v1.2.56` to this release execute `v1.2.56`'s `upgrade.py` (which has no post-`close` wake and sets `FORGE_NO_RUNNER=1`), so the newly installed `runner.py` woken at `upgrade.py:304` will exit idle before the PR opens unless it stays pending while an upgrade fix worktree for `__version__` holds its `land-<name>.lock` (instead of unconditionally skipping it at `src/forge/runner.py:189-192` and skipping repos whose local `forge.toml` still pins the old version at `src/forge/runner.py:688-690`). Done-when detail 1's test starts with a pending upgrade already open, so it passes even if `upgrade.py`'s post-PR wake and idle-during-install handling are missing or broken.
   Gain 4, Work 2, Harm 3
   Disposition: keep Prove the earlier upgrade through install, sync, pull request and upstream merge, and test the updated command’s wake with caller suppression, because starting with an open pull request misses the install gap.

## Round 2

5. Advisory: Split: RECOVERY → two parts (shared recovery dispatch for Done-when 2, and staged drop retry for Done-when 3).
   Raise: Plan gap
   `plans/FORGE-UPGRESUME-1.md:57` bundles two independent demonstrable outcomes into `RECOVERY` across 12 production files (`src/forge/recovery.py`, `src/forge/cli.py`, `src/forge/repo.py`, `src/forge/land.py`, `src/forge/worker.py`, `src/forge/githooks.py`, `src/forge/sync.py`, `src/forge/task.py`, `src/forge/fix_drop.py`, and the three coordinator guide files) and 2 test files. Done-when 2 (shared release selection and hook/source dispatch in `recovery.py`, `cli.py`, `repo.py`, `land.py`, `worker.py`, `githooks.py`, `sync.py`, and `tests/test_old_branches_explain_their_forge_pin.py`) and Done-when 3 (staged drop retry in `task.py`, `fix_drop.py`, and `tests/test_fix_drop.py`) touch disjoint production files and tests; splitting them keeps each part to one outcome, lets the drop-retry part run in parallel, and leaves `RESUME` waiting only on the recovery-dispatch part.
   Gain 3, Work 1, Harm 1

6. Advisory: Clarify how the open task stays unbuilt during `sync` in the `v1.2.56` upgrade test without changing `previous_pin` behavior.
   Raise: Plan gap
   `plans/FORGE-UPGRESUME-1.md:39` starts with an open task ready for its next build, runs `v1.2.56`'s `forge upgrade` with `sync` held at the existing seam, and expects the task to take the upgrade and run its next step only after the upgrade merges. In `v1.2.56` (`src/forge/runner.py:164-171`), `resume_after_install` wakes the installed runner with `FORGE_RUNNER_PREVIOUS_PIN=1.2.56`, and `src/forge/runner.py:702-704` scans any repo whose local pin matches `previous_pin` — behavior `tests/test_upgrade_pauses_the_runner.py:75-76` explicitly requires so ready work runs during `sync`. If the test repo starts on `v1.2.56` with an unblocked task, the installed runner will spawn `land` on that task under `v1.2.56` while `sync` is held, before the upgrade merges; starting the fixture repo on an older pin than `v1.2.56` (so the local pin differs from `previous_pin`) or otherwise keeping the task from finishing under `v1.2.56` avoids conflicting with `test_upgrade_pauses_the_runner.py`.
   Gain 3, Work 1, Harm 2
