---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-12T16:58:10.957921+00:00
seconds: 43.879
read_hash: c6b82997fb98d2c5f4a0b727ec6caabe19cbe96d
round: 2
passed: yes
doc_seen: c6b82997fb98d2c5f4a0b727ec6caabe19cbe96d
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 4e5702452556f8cbb54f400d4f83503352a7eade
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

1. Blocking: CI's Scope cannot run the full test command with configured groups on a `forge-batch/` push.
   Raise: Plan gap
   In `plans/FORGE-MERGEBATCH-1.md:35,51`, `CI` must run the existing full test command with configured setup and groups (skipping docs and record shortcuts) on a `push` to `forge-batch/`, but its Scope only includes `src/forge/merge_batch.py`, `src/forge/prcheck.py`, and `.github/workflows/forge.yml`. Neither existing test entry point works for that event: `src/forge/fullrun.py:138-148` (`forge test --full`) refuses any `push` event or non-default ref because `event_checkout` only accepts `schedule` or `workflow_dispatch` on `refs/heads/{default}`, while `src/forge/fasttest.py:385-393,415-429` (`forge test --change`) only selects `cfg["test"]` and sets `always=True` when `GITHUB_EVENT_NAME == "pull_request"` and `FORGE_PR_SHARED_INPUTS == "true"` (otherwise it runs `fast_test` with `always=False` when `FORGE_GROUPS` is set). Running raw `cfg["test"]` in YAML also drops `repo.grouped()` (`src/forge/git/settings.py:52-58`), which Forge's own `forge.toml:7` relies on for `pytest-split` flags and client repos rely on for `{group}`/`{groups}` expansion. In addition, `src/forge/prcheck.py:109-119,126-127,660` omits `full-suite` when `full_suite_workflow` is set, skips `git remote set-head origin --auto` on `push`, and falls back to `groups` (from `fast_test`) instead of `shared_groups`/`full_groups` when `docs-check` is skipped. Pin which entry point executes batch pushes and add its owning module to `CI`'s Scope (noting `src/forge/fasttest.py` is 1,179 lines and `src/forge/prcheck.py` is 1,133 lines against the 1,200-line limit in `tests/test_rules.py:75-80`, whereas `src/forge/fullrun.py` is 233 lines and `CI` already waits on `FORGE-COMPANIONS-1/CHECKS`).
   Case: normal use - CI pushes a combined commit to `forge-batch/` and the generated workflow tries to run the repo's full test command across configured groups
   Gain 4, Work 2, Harm 3
   Disposition: keep The existing tests job can run forge test --full with full groups and a verified batch checkout. CI now includes fullrun.py.

2. Blocking: No existing multi-OS CI workflow runs the runner or catch-up tests on macOS and Windows.
   Raise: Plan gap
   Done-when 4 and `RUNNER`'s Tests cell (`plans/FORGE-MERGEBATCH-1.md:21,43,52`) require running the runner and catch-up cases on macOS, Linux, and Windows "using the existing platform checks". In this repo, `.github/workflows/forge.yml:23,63,132,154,221` runs only on `ubuntu-24.04`, and the only multi-OS workflow (`.github/workflows/forge-next.yml:6-14,51-91`) triggers on `pull_request` only for `src/forge/mod/**`, `src/forge/runner_view.py`, and three specific test files, and executes only two hardcoded Windows tests (`forge-next.yml:69-75`) plus `tests/test_desktop_pane_finds_installed_forge.py` (`forge-next.yml:91`) rather than `-m platform` across the suite. Neither `tests/test_merge_skips_ci_without_overlap.py:22-26` nor `tests/test_train_land_all.py:72-91` even carries `@pytest.mark.platform`, and `.github/workflows/forge-next.yml` is not in any task's Scope. Pin how macOS and Windows verification runs (or add the required workflow path/command changes to Scope).
   Case: normal use - a builder implementing REUSE or RUNNER tries to verify Done-when 4 on macOS and Windows through Forge's existing CI checks
   Gain 4, Work 2, Harm 2
   Disposition: keep The existing three-system job needs explicit paths and test selectors. RUNNER now owns both edits.

3. Blocking: Batch eligibility omits the fetched default-branch workflow and `tests`-check guards, stalling upgrading repos and custom-CI repos.
   Raise: Functional
   In `plans/FORGE-MERGEBATCH-1.md:33,37,43`, `RUNNER` batches ready items "For a repo with Forge CI" and fails closed on a missing workflow result without falling back to individual merges. Two normal-use repo states have `test_place == "ci"` while `origin/<default>:.github/workflows/forge.yml` will never run a `forge-batch/` test job: (1) an existing repo mid-upgrade, where `src/forge/upgrade.py:101` wakes the newly installed runner with `previous_pin` (`src/forge/runner.py:177-186,441,735-738`) before the upgrade PR merges the updated `forge.yml` onto `origin/<default>`, and (2) a client repo with `test_place = "ci"` whose `checks` omits `"tests"`, where `src/forge/prcheck.py:643,811-820` emits only `review-trigger` with no test job. Because the combined commit is built from `origin/<default>` and ready heads, pushing `forge-batch/` in either repo starts no test run and stalls ready PRs indefinitely. Pin batch eligibility to require `test_place == "ci"`, `"tests"` in `checks`, and the batch trigger present in `origin/<default>:.github/workflows/forge.yml` (keeping repos without it on the single-item path until sync/upgrade lands), and cover that fallback in `RUNNER`'s tests.
   Case: normal use - an existing repo upgrades Forge while two ready pull requests wait (with `previous_pin` active before the upgrade merges), or a CI repo uses custom required checks without Forge's `tests` job
   Gain 4, Work 2, Harm 3
   Disposition: keep Checking the fetched trigger and configured tests before reservation preserves individual progress during upgrades and with custom CI.

4. Blocking: Failed-batch parking contradicts single-member recovery under existing per-item `stops.parked` signatures.
   Raise: Plan gap
   In `plans/FORGE-MERGEBATCH-1.md:37,39`, a failed combined check must keep members stopped or waiting through the next scan without falling through to individual merges, and then accept "a corrected set". In `src/forge/stops.py:57-73,140-146`, existing runner stops park each item independently via `_sig(top, item, tree)` over that item's own `[head, state_text, question]`, and `src/forge/runner.py:875-879,899` excludes any parked item from the next scan while `runner.py:568-571` clears in-memory `quiet` on every `wake()`. When two individually green PRs fail together (e.g. a button rename and an old-name test) and the developer fixes only one PR: parking both with `stops.ended` leaves the unchanged partner parked on the next scan while the updated PR becomes a singleton and merges alone ("Single items keep their normal path"); conversely, using only in-memory `quiet` re-launches the same failing `forge-batch/` run after any `forge next` wake or runner exit/restart (`runner.py:570,948-953`). Pin how a failed batch signature `(default_sha, ordered (item, head) pairs)` persists across wakes/restarts and re-arms the whole pair for a combined re-check as soon as any member head or target changes.
   Case: normal use - two ready pull requests fail their combined check, the developer updates only one of them to resolve the incompatibility, and the runner runs its next scan
   Gain 4, Work 2, Harm 3
   Disposition: keep The existing runner state can hold the whole failed set across restarts and retry it together when one head or the target changes.

5. Advisory: Trap: `test_4_one_test_per_rule` forbids direct `forge.merge_batch` imports in `tests/test_merge_batch.py`: item 2.
   Raise: Plan gap
   `plans/FORGE-MERGEBATCH-1.md:51,59` asks `CI` to pin `merge_batch.py`'s callable interface in `tests/test_merge_batch.py` before `RUNNER` wires it into the runner, while adding no CLI command (`:43`). `tests/test_rules.py:28-35,53` rejects any `tests/test_*.py` file that imports any `forge.*` module other than `from forge.score import ...`, so `tests/test_merge_batch.py` must invoke `merge_batch` through a subprocess (`sys.executable -c ...`, as in `tests/test_onechat_registry.py:57`) rather than a direct import.
   Gain 2, Work 1, Harm 1

## Round 2

No findings.
