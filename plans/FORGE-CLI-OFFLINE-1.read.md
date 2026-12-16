---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-06T17:58:59.103428+00:00
seconds: 37.376
read_hash: a01c2c36a7d9fb56972175c71b51471b6c50d4b0
round: 2
passed: yes
doc_seen: a01c2c36a7d9fb56972175c71b51471b6c50d4b0
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 0a54ebb39a38b87d7002464112474cdbf94c3b7e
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

1. Blocking: Unproven: item 2: `running` and `paused` runner states (specifically idle `"paused": []`) and the `--offline --wait` usage refusal have no test coverage in T1.
   Raise: Test
   Done-when 2 details require showing whether the runner is `running`, `paused` or `stopped` via `runner.active()` and giving a usage error when `--offline` and `--wait` are combined, but T1's proof list only exercises a stopped runner ("verify offline status starts no runner").
   In `src/forge/runner.py:627-643`, pausing an idle runner writes `"paused": []` (an empty list, falsy in Python) to `runner.json` and removes the `"paused"` key when unpaused (`src/forge/upgrade.py:107-110` checks `paused == []`, and `src/forge/runner.py:635,642` checks `"paused" in runner_info`).
   An implementation that checks `if active.get("paused"):` misreports an idle paused runner as `running` (or hardcoding `stopped` and omitting the `--offline --wait` refusal message also passes every test T1 names). Pin `"paused" in runner.active()` in Details 2 and require T1's offline test to prove `running`, `paused` (with `"paused": []`), `stopped`, and the `--offline --wait` refusal.
   Case: normal use - running `forge next --offline` while the background runner is active or paused for `forge upgrade`, or combining `--offline` with `--wait`.
   Gain 4, Work 1, Harm 2
   Disposition: keep - must prove T1: Check running, idle paused with `"paused": []`, and stopped through the command because all three are valid states. Check that `--offline --wait` exits nonzero and names both flags because the options request different behavior.

2. Blocking: Plan gap: T1 instructs adding `FORGE-CLI-OFFLINE-1` tests to `tests/test_runner_wait_for_stop.py`, which collides with `STORY = "FORGE-RUNNER-2"` under `test_4_one_test_per_rule`.
   Raise: Plan gap
   `tests/test_runner_wait_for_stop.py:23` sets `STORY = "FORGE-RUNNER-2"`, whose criterion numbers 1-6 are already taken across `tests/test_runner_keeps_work_moving.py:21,26,116` (`test_1_*`, `test_2_*`), `tests/test_runner_answers_builder_questions.py:23,132,257` (`test_3_*`, `test_4_*`), and `tests/test_runner_wait_for_stop.py:66,117` (`test_5_*`, `test_6_*`).
   Adding `test_2_*` or `test_4_*` for this story's Done-when items in `tests/test_runner_wait_for_stop.py` (per `src/forge/templates/brief.md:341`) fails the required `tests/test_rules.py:26-53` (`test_4_one_test_per_rule`) uniqueness check on `(story, criterion)`.
   Move T1's new offline-status and new-client guide tests into a dedicated file in T1's Scope/Tests with `STORY = "FORGE-CLI-OFFLINE-1"` (for example `tests/test_next_offline.py`), and keep `tests/test_runner_wait_for_stop.py` as the existing `--wait` regression run.
   Case: normal use - T1's builder adds criterion-numbered tests to `tests/test_runner_wait_for_stop.py` and is blocked by the required `test_4_one_test_per_rule` check.
   Gain 4, Work 1, Harm 1
   Disposition: keep - must prove T1: Put the item 2 and 4 checks in `tests/test_next_offline.py` under `STORY = "FORGE-CLI-OFFLINE-1"` and pass the rule-number check because the existing `--wait` file belongs to another story.

3. Advisory: Trap: tests that fail only under machine load: item 2.
   Raise: Plan gap
   Details 2 asks to time the normal launcher under one second with a saved stop and with no open stops; if implemented as a hard wall-clock `assert elapsed < 1.0` inside pytest, it will flake under parallel xdist or Windows CI load. Keep the `< 1s` timing as recorded proof while asserting deterministic zero-`gh`/no-wake behavior in pytest.
   Note also that `src/forge/nextstep.py:20-24` eagerly imports 30 Forge modules and sits at 1,200/1,200 lines; dispatching `next --offline` directly in `src/forge/cli.py` (following the `close --show` early-return pattern at `src/forge/cli.py:150-152`) avoids importing `nextstep.py`, keeps `nextstep.py` under the line cap, and skips `machine.remember` and `runner.wake` at `src/forge/cli.py:178-182` automatically.
   Gain 3, Work 1, Harm 2

4. Advisory: Plan gap: T2 does not pin how `test_5_forge_stays_small` and `test_36_client_apps_simple` discover hidden commands without importing `forge` or hardcoding `("hook", "handback")`.
   Raise: Plan gap
   Both `tests/test_rules.py:69-73` and `tests/test_standards.py:99-110` currently extract top-level names from `forge --help` (`re.search(r"\{([^}]+)\}", ...)`), which will no longer include `hook` or `handback`, while `tests/test_rules.py:35-41` forbids importing `forge` in tests.
   Pin that both tests read `ROUTES` from `src/forge/cli.py:25-38` via `ast` (with `test_36_client_apps_simple` still calling `repo.forge(name, "--help")` for each top-level name) rather than hardcoding `("hook", "handback")`, so future hidden routes cannot bypass the 27-command ceiling or `docs/commands.md` check.
   Gain 2, Work 1, Harm 1

## Round 2

No findings.
