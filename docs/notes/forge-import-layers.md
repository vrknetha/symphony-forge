# Forge import baseline

| Snapshot | Top-level Python files | Mutual import pairs | Imports inside functions |
| --- | ---: | ---: | ---: |
| Original story checkout | 98 | 90 | 306 |
| Draft snapshot | 106 | 108 | 359 |
| Refreshed default branch | 109 | 114 | 360 |
| Neon architecture handoff | 106 | 108 | 364 |

`git ls-remote --symref origin HEAD` confirmed that the remote default branch
was `main` at the refreshed revision. It contains all four overlapping
FORGE-MODULES-1 merges. The measured draft matches the plan. Neon's count is
five statements higher than the measured draft. The cause is unverified.

From the draft to the refreshed default, the report gained three files, six
mutual pairs and one function-local import. The three new files are
`agent_tools.py`, `companion.py` and `feature_build.py`. The table shows
where the counts changed. The same report command was run at each row's
revision.

| Revision | File change | Pair change | Function-local change |
| --- | ---: | ---: | ---: |
| `5734a3d66054a41da0d3d3587c96f5b4273a61f2` | 0 | 0 | −1 |
| `a4ad7c0a12671c4418386c355c77af9d863e23e4` | 0 | +5 | +3 |
| `9b20827e8e7ffb1253041869b755667a1001b428` | +2 | 0 | +1 |
| `a63e2dbffc5cbe299969cc8c674c2d7aa4faf2a5` | +1 | +1 | −2 |

## Reproduce the measurements

Run from the repository root. The second command for each revision checks the
file count directly against its Git tree.

```sh
for revision in \
  fe808dd006b56300ab14987158b16f9706d9ff4d \
  786b3d4839d77959915454d27f5b12a0522f0999 \
  a63e2dbffc5cbe299969cc8c674c2d7aa4faf2a5
do
  python3 scripts/check_forge_imports.py --report "$revision"
  git ls-tree --name-only "$revision:src/forge" | rg -c '\.py$'
done
```

The report reads the Git snapshot and parses each top-level Python file in
`src/forge`, including `__init__.py`. It counts each import statement inside a
regular or async function once, including imports of external modules. For the
graph it resolves static imports to modules in that inventory, including
relative imports and module names in `from forge import ...`. A mutual pair
has a direct import in each direction and is counted once. In each cycle group,
every module can reach every other module by following imports. Dynamic
imports and nested packages are outside this top-level baseline.

Run the report at each layer boundary and compare the remaining cycle edges.
As modules move into packages, the report will need to cover the new package
paths to track those edges.

## Cycle groups

Names below are relative to `forge`.

### Original story checkout

`fe808dd006b56300ab14987158b16f9706d9ff4d`

- 76 modules — `antigravity`, `app_baseline`, `approval`, `ask`, `autoreview`, `aws`, `backfill`,
  `board`, `board_facts`, `board_server`, `board_trends`, `box`, `checks`, `citime`,
  `claude_sdk`, `cli`, `close`, `close_remote`, `codex`, `contextsize`, `deny`, `design`,
  `doctor`, `event_log`, `fasttest`, `fullrun`, `gaps`, `githooks`, `github`, `ideas`, `init`,
  `intake`, `journey`, `known_issues`, `land`, `machine`, `mainred`, `merge`, `merge_review`,
  `merge_timings`, `migration_warnings`, `native`, `nextstep`, `noise`, `open_decisions`,
  `owner_choices`, `plan_scope`, `planrun`, `pr_block`, `prcheck`, `proof`, `quicktest`,
  `read_notes`, `records`, `release`, `release_notes`, `releases`, `repo`, `review`,
  `review_history`, `review_process`, `review_retry`, `review_skip`, `roles`, `routing`,
  `runner`, `spotted`, `stops`, `story`, `sync`, `task`, `testlint`, `time_records`, `ui_checks`,
  `upgrade`, `worker`.
- 4 modules — `feature_python`, `feature_python_contracts`, `feature_python_tests`,
  `feature_python_tools`.

### Draft snapshot

`786b3d4839d77959915454d27f5b12a0522f0999`

- 87 modules — `antigravity`, `app_baseline`, `approval`, `ask`, `autoreview`, `aws`,
  `aws_install`, `backfill`, `board`, `board_facts`, `board_server`, `board_trends`, `box`,
  `box_rounds`, `box_ssh`, `box_ssh_rounds`, `checks`, `citime`, `claude_sdk`, `cli`, `close`,
  `close_remote`, `codex`, `contextsize`, `deny`, `design`, `design_skills`, `doctor`,
  `event_log`, `fasttest`, `fullrun`, `function_selection`, `gaps`, `git_objects`, `githooks`,
  `github`, `ideas`, `init`, `intake`, `journey`, `known_issues`, `land`, `machine`, `mainred`,
  `merge`, `merge_review`, `merge_timings`, `migration_warnings`, `native`, `nextstep`, `noise`,
  `open_decisions`, `owner_choices`, `owner_touches`, `plan_scope`, `planrun`, `pr_block`,
  `prcheck`, `process_control`, `proof`, `quicktest`, `read_notes`, `records`, `release`,
  `release_notes`, `releases`, `repo`, `review`, `review_history`, `review_process`,
  `review_retry`, `review_skip`, `roles`, `round_notes`, `routing`, `runner`, `sdk_env`,
  `spotted`, `stops`, `story`, `sync`, `task`, `testlint`, `time_records`, `ui_checks`,
  `upgrade`, `worker`.
- 2 modules — `feature_api`, `feature_tests`.
- 3 modules — `feature_python`, `feature_python_contracts`, `feature_python_tests`.

### Refreshed default branch

`a63e2dbffc5cbe299969cc8c674c2d7aa4faf2a5`

- 89 modules — `agent_tools`, `antigravity`, `app_baseline`, `approval`, `ask`, `autoreview`,
  `aws`, `aws_install`, `backfill`, `board`, `board_facts`, `board_server`, `board_trends`,
  `box`, `box_rounds`, `box_ssh`, `box_ssh_rounds`, `checks`, `citime`, `claude_sdk`, `cli`,
  `close`, `close_remote`, `codex`, `companion`, `contextsize`, `deny`, `design`,
  `design_skills`, `doctor`, `event_log`, `fasttest`, `fullrun`, `function_selection`, `gaps`,
  `git_objects`, `githooks`, `github`, `ideas`, `init`, `intake`, `journey`, `known_issues`,
  `land`, `machine`, `mainred`, `merge`, `merge_review`, `merge_timings`, `migration_warnings`,
  `native`, `nextstep`, `noise`, `open_decisions`, `owner_choices`, `owner_touches`,
  `plan_scope`, `planrun`, `pr_block`, `prcheck`, `process_control`, `proof`, `quicktest`,
  `read_notes`, `records`, `release`, `release_notes`, `releases`, `repo`, `review`,
  `review_history`, `review_process`, `review_retry`, `review_skip`, `roles`, `round_notes`,
  `routing`, `runner`, `sdk_env`, `spotted`, `stops`, `story`, `sync`, `task`, `testlint`,
  `time_records`, `ui_checks`, `upgrade`, `worker`.
- 2 modules — `feature_api`, `feature_tests`.
- 3 modules — `feature_python`, `feature_python_contracts`, `feature_python_tests`.

## Combined-tree check

Run from the repository root:

```sh
python3 scripts/check_forge_imports.py --check
```

At `6ad4f8b1ac39e4c6ed1448dd6cd48e17073627bb` the check scans all 325 runtime Python files
(173 in the four layer packages `state`, `git`, `adapters`, and `workflows`, plus 141 simple
forwarding shims, bootstrap files, and wrapper shims), excluding `src/forge/templates`.
It exits 1 because the combined tree still has violations:

- **Canonical mutual import pairs:** 121
- **Cycle groups:** 1 (107 modules across `adapters.live_note`, `git.github`, and `workflows.*`)
  - `forge.adapters.live_note -> forge.workflows.event_log -> forge.workflows.codex -> forge.adapters.live_note`
  - `forge.adapters.live_note -> forge.workflows.time_records -> forge.workflows.event_log -> forge.workflows.codex -> forge.adapters.live_note`
  - `forge.git.github -> forge.workflows.board -> forge.workflows.workqueue -> forge.git.github`
  - `forge.git.github -> forge.workflows.plan_scope -> forge.workflows.run_records -> forge.git.github`
  - `forge.git.github -> forge.workflows.review -> forge.workflows.run_records -> forge.git.github`
- **Upward layer violations:** 12
  - `src/forge/adapters/live_note.py:30` -> `forge.workflows.event_log` (`adapters -> workflows`)
  - `src/forge/adapters/live_note.py:30` -> `forge.workflows.time_records` (`adapters -> workflows`)
  - `src/forge/git/github.py:374` -> `forge.workflows.review` (`git -> workflows`)
  - `src/forge/git/github.py:407` -> `forge.adapters.process_control` (`git -> adapters`, `_alive`)
  - `src/forge/git/github.py:417` -> `forge.adapters.process_control` (`git -> adapters`, `identity`)
  - `src/forge/git/github.py:503` -> `forge.workflows.run_records` (`git -> workflows`, `repo.run` via `forge.repo`)
  - `src/forge/git/github.py:524` -> `forge.workflows.plan_scope` (`git -> workflows`)
  - `src/forge/git/github.py:524` -> `forge.workflows.story` (`git -> workflows`)
  - `src/forge/git/github.py:524` -> `forge.workflows.task` (`git -> workflows`)
  - `src/forge/git/github.py:547` -> `forge.workflows.board` (`git -> workflows`)
  - `src/forge/git/github.py:703` -> `forge.workflows.spotted` (`git -> workflows`)
  - `src/forge/git/github.py:703` -> `forge.workflows.task` (`git -> workflows`)
- **Unexpected root implementations:** 2
  - `src/forge/docskip.py`
  - `src/forge/run_usage.py`

Because these violations remain on the combined tree, `tests/test_forge_import_layers.py`
was not yet added to `.forge/always-tests.txt` with a passing real-tree gate; the owner
needs to decide whether to clear them first or defer enforcement.
