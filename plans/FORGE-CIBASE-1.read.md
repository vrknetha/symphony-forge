---
reader: antigravity (gemini-4-neon)
read_at: 2026-11-29T10:13:38.929834+00:00
seconds: 113.975
read_hash: 1c32c40e9ecbd37fca4fa4b224d59f76fbd45dea
round: 2
passed: no
doc_seen: 0025dd05c36106573dd5040e2696cbb25a80f281
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 1630d208c85eb30e8718eeffc7cad5b671828923
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice: accept
loop_reason: Owner, 29 Nov 2026: accept; notes 8 and 9 are must-fix lines for the builder
---
# Cold read notes

Written by `forge read`. Under every blocking finding, write one disposition line, amend the
doc, then run `forge read <doc>` again until a round has no blocking notes. Notes marked
`Advisory:` are recorded without requiring a disposition or another round:

- `Disposition: cut` when the doc was edited to remove it;
- `Disposition: defer` when the item moved to the spec's Out of scope;
- `Disposition: keep <one-line reason>` otherwise.

A finding inside What counts is cut or deferred. Keep one only when it falls outside that boundary
or is factually wrong or not worth the change, and give as the reason the Leave out line, the
missing Raise line, the cited fact that disproves it, why it is not worth the change, or the
human's `Decided:` line.

Only a genuine trade-off goes to the human, as a question with options.

## Round 1

1. Blocking: Real GitHub Actions logs and multi-group CI runs will never match the plan's failed-test parser
   Raise: Plan gap
   Case: normal use - any real GitHub Actions pull request run, including multi-group repos like Forge itself (the evidence case in `Why`), fails a default-branch test.
   In `src/forge/prcheck.py:86-139`, multi-group workflows fail both `test group N of M` and the aggregate `tests` (`tests-passed`) job whose shell check prints no `Failed tests:` block; `src/forge/land.py:369-372` and `src/forge/land.py:455-458` explicitly skip `name == "tests"` when a failed `test group \d+ of \d+` job is present, whereas the plan says to return `False` if any failing check has no IDs.
   In `src/forge/worker.py:587-600`, `_failing` returns raw `gh run view --job <id> --log-failed` (or `gh api .../actions/jobs/<id>/logs`) lines, which on GitHub Actions carry `<job>\t<step>\t<ISO timestamp> ` or `<ISO timestamp> ` prefixes (and optional ANSI codes/`\r`, stripped at `src/forge/land.py:390-391`), so `^- (\S+::\S+)$` matches nothing on real CI while passing on the unprefixed stub log in `test_1`.
   Matching only `^- (\S+::\S+)$` also drops parametrized IDs containing spaces (such as `tests/test_setup.py:242-270`) and silently ignores non-`::` entries in `Failed tests:` such as pytest collection errors (`src/forge/fasttest.py:638-641`) instead of failing closed when another line appears between `Failed tests:` and `Full test log:`.
   Gain 5, Work 2, Harm 3
   Disposition: keep - fixed in the plan: the plan reads ids from `worker._failing` across all failed groups, strips the Actions prefix, takes whole `- <id>` lines, fails closed on any other line, and `test_1` uses a real-format multi-group log fixture

2. Blocking: Resume neither fetches `origin/<default>` nor forces a default-branch merge, so waiting branches stay stuck or hit reused red CI
   Raise: Plan gap
   Case: normal use - a waiting branch resumes after the shared fix merges in any repo without GitHub's strict up-to-date branch protection, or when resumed with `forge land <item>`.
   In `src/forge/land.py:81-137`, `src/forge/task.py:284-291`, and `src/forge/task.py:987-991`, standalone `forge land <item>` on a fix with a local worktree never fetches `origin/<default>` before `close.check_stop`, so checking `task._merged(f"origin/{default}", fix, top)` reads a stale remote ref and keeps waiting after the fix merges.
   In `src/forge/close.py:770-772`, `close._merge_default` returns without merging whenever `trial.returncode == 0` and `(pr or {}).get("mergeStateStatus") != "BEHIND"`. Repos without strict up-to-date protection (see `src/forge/land.py:832-854`) and the stub in `tests/test_land.py:56` do not set `BEHIND`, so neither `close.close` nor a plain `close._merge_default` call merges `origin/<default>` (unlike `src/forge/merge.py:138-139`, which passes `{**pr, "mergeStateStatus": "BEHIND"}`).
   Without merging `origin/<default>`, Done-when 3 is unmet and `src/forge/templates/review-tests.py:218-255` treats the `.factory/`-only commit clearing `main_red_fix` as unchanged code and reuses the earlier `failure` conclusion (`src/forge/prcheck.py:117-118`). `test_3` also needs to assert that the merged default-branch fix commit is an ancestor of the resumed branch head.
   Gain 5, Work 2, Harm 3
   Disposition: keep - fixed in the plan: the resume gate fetches the default branch, merges it with the BEHIND flag as `merge.py` does, and `test_3` asserts the fix commit is an ancestor and a fresh CI run

3. Blocking: `forge fix start` without `--kind` refuses on every new client repo before sign-off (and fails `test_1`)
   Raise: Plan gap
   Case: normal use - a new repo created by `forge init` hits a default-branch test failure before client sign-off.
   `src/forge/init.py:246` creates new client repos with `stage = "prototype"`, so `repo.is_prototype(top)` (`src/forge/repo.py:722-734`) is `True` until an accepted `client-signoff` decision lands (including `test_1`'s fixture, since `tests/test_close.py:206-221` only commits `0000-prototype-build.md`).
   In `src/forge/task.py:843-846`, `fix_start` refuses with `A prototype fix needs --kind ui, backend or mechanical.` whenever `--kind` is omitted on a prototype repo. Pin `--kind backend` (or `--kind mechanical`; note `src/forge/task.py:1185-1186` warns when `mechanical` changes `.py` files) in the `fix start` command.
   Gain 4, Work 1, Harm 2
   Disposition: keep - fixed in the plan: the main fix starts with `--kind backend`

4. Blocking: The background runner exits without starting or landing the shared main fix
   Raise: Plan gap
   Case: normal use - the background runner lands open branches in parallel when the default branch is red (the evidence case in `Why`).
   `src/forge/runner.py:287` spawns `forge land <item>` with `FORGE_RUNNER="1"`. Running `fix start` via `runner._child_cmd` inheriting `FORGE_RUNNER="1"` causes `runner.wake()` (`src/forge/cli.py:180-182`, `src/forge/runner.py:17, 159`) to return immediately without touching `runner.wake`.
   When the waiting `forge land <item>` children exit `0` without merging, `src/forge/runner.py:451-453` adds them to `quiet` without adding `top` to `pass_needed`, so `src/forge/runner.py:638-643` exits `0` once all waiting branches finish and never discovers or lands the newly started shared fix. Either strip `FORGE_RUNNER` from the child `fix start` env (keeping `FORGE_NO_RUNNER` for tests) so `runner.wake` triggers a pass, or add `src/forge/runner.py` to Scope to schedule a pass when a child waits on a main fix.
   Gain 4, Work 1, Harm 3
   Disposition: keep - fixed in the plan: the child `fix start` runs without `FORGE_RUNNER`, the runner gets a small change (poll like a human-merge wait) to stay on while items wait, and `runner.py` is in Scope

5. Blocking: Dropping a wrong-hold shared fix permanently blocks every waiting branch
   Raise: Plan gap
   Case: normal use - a person drops a false-hold fix as `Risks` describes, then runs `forge land` on a waiting branch.
   `Risks` relies on dropping an extra fix to recover from a wrong hold, and `src/forge/task.py:1099-1122` marks a dropped fix `status = "dropped"` without merging it.
   Done-when details item 3 checks only `task._merged(f"origin/{default}", fix, top)` in `_land_one`; when that stays `False` forever after `forge fix drop`, every waiting branch returns `0` indefinitely and cannot resume without hand-editing its `.factory` JSON. The resume gate needs to clear `main_red_fix` and continue when the referenced fix is dropped (matching `src/forge/task.py:1003`).
   Gain 4, Work 1, Harm 2
   Disposition: keep - fixed in the plan: a dropped or stopped fix releases the branch with one notice (`main_red_fix = released`), tested in `test_4_...`

6. Blocking: `fasttest.narrow_command` does not identify pytest path words, breaking Forge's own `forge.toml` and `forge init`'s default Python command
   Raise: Plan gap
   Case: normal use - running failed pytest IDs on the default branch in Forge's own repo (`forge.toml:6`) or a `forge init` Python repo (`src/forge/init.py:72`).
   In `src/forge/fasttest.py:118-151`, `narrow_command` only locates `pytest`/`pytest.exe` tokens and drops tokens in a caller-supplied `excluded` list; it does not identify pytest path arguments vs option values. On `forge.toml:6` (`uv run --frozen --python 3.11 pytest tests -q -n auto -o faulthandler_timeout=120 ...`), `auto` and `faulthandler_timeout=120` are option values, not paths; on `src/forge/init.py:72` (`uv run pytest`), there are no path words at all to replace.
   Pin how the default-branch command is constructed from `repo.config(tree)["test"]`: fail closed on compound shell commands (`&&`, `;`, `|`), strip only existing path arguments after `pytest` (skipping flag values as `src/forge/templates/review-tests.py:137-151` does), append the shell-quoted IDs (`shlex.join` / `subprocess.list2cmdline`, since `src/forge/fasttest.py:759` uses `shell=True` and IDs like `test_1[new-client]` contain glob brackets or spaces), and clean up the throwaway worktree with `git worktree remove --force` (as `src/forge/close.py:798, 865` do, since `uv run`/`pytest` leaves untracked `.venv`/`.pytest_cache` files).
   Gain 4, Work 2, Harm 2
   Disposition: keep - fixed in the plan: the command is the repo's own test command plus quoted ids; compound commands or a missing `pytest` fail closed; the worktree is removed with `--force`

7. Advisory: `forge land --all` misreports a held branch as running a builder round
   Raise: Functional
   In `src/forge/land.py:741-747`, any child `forge land <item>` that exits `0` without merging and without `is ready; a human merges` defaults to `why = "its builder has the round"`, prints `<item> stopped: its builder has the round, so its pull request is not merged yet.`, puts the item under `Needs you`, and exits `1`. Recognising `<item> waits for <fix>` there reports the real waiting reason instead of contradicting Done-when 1.
   Gain 3, Work 1, Harm 1
   Disposition: keep - done in the plan: land --all reports the held state

## Round 2

8. Blocking: Setting `main_red_fix = "released"` permanently wedges the branch on the next `forge land`
   Raise: Plan gap
   Case: normal use - after a dropped or stopped shared fix releases a branch, any subsequent `forge land <item>` (including every native Claude/Codex session after `forge handback` at `src/forge/land.py:209-210`, or any retry after a failed fix round) re-enters the `_land_one` gate.
   In `plans/FORGE-CIBASE-1.md:53`, releasing a branch sets `state["main_red_fix"] = "released"` and tells `mainred.hold` to return `False` for `"released"`, but the `_land_one` gate right after `close.check_stop` (`src/forge/land.py:131`) checks only whether `state.get("main_red_fix")` is merged, dropped, or stopped and otherwise prints the waiting line and returns `0`. Because `"released"` is a non-empty string that is never merged, dropped, or stopped, the next `forge land <item>` prints `<item> waits for released` and exits `0` forever. Skip the `_land_one` waiting gate when `state.get("main_red_fix") == "released"`.
   Gain 5, Work 1, Harm 3
   Disposition: keep - Owner, 29 Nov 2026: accept; notes 8 and 9 are must-fix lines for the builder

9. Blocking: Disputed keep 1: `land._product_failure`'s prefix regex misses bare `<ISO time> ` lines from `worker._failing`'s job-logs API fallback
   Raise: Plan gap
   Case: normal use - in a multi-group CI workflow (such as Forge's own 6-group CI in `Why`), one `test group` fails while sibling groups are still running.
   In `src/forge/checks.py:331, 666-667`, `checks.wait` fails as soon as one group is red while other jobs in the workflow are still running, so `gh run view --job <id> --log-failed` exits non-zero and `worker._failing` (`src/forge/worker.py:587-593`) falls back to `gh api repos/{owner}/{repo}/actions/jobs/{id}/logs`, whose lines start with `<ISO time> ` without `<job>\t<step>\t`. Because `src/forge/land.py:391` requires two tab-separated columns (`(?:[^\t\n]*\t){2}`) before the timestamp, cleaning tails the way `land._product_failure` does (`plans/FORGE-CIBASE-1.md:45`) leaves the timestamp on every `- <id>` line and returns `False` on the main multi-group fail-fast path. Make the `(?:[^\t\n]*\t){2}` prefix optional before the ISO timestamp and cover a bare `<ISO time> ` line in `test_1`.
   Gain 5, Work 1, Harm 3
   Disposition: keep - Owner, 29 Nov 2026: accept; notes 8 and 9 are must-fix lines for the builder
