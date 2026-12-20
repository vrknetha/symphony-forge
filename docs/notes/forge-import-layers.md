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

After the upward-import and cycle-clearing merges (`LAYER-UPWARD` through `CYCLE-ZERO`
and `CYCLE-BOOTSTRAP`), the check scans all 350 runtime Python files (208 canonical
nodes: 198 in the four layer packages `state`, `git`, `adapters`, and `workflows`, plus
10 root, bootstrap, and mixed compatibility files; and 142 simple forwarding shims),
excluding `src/forge/templates`. It checks cycles across the complete canonical runtime
graph (collapsing simple forwards while preserving canonical ownership for layer checks)
and exits 0:

- **Canonical mutual import pairs:** 0
- **Upward layer violations:** 0
- **Cycle groups:** 0
- **Unexpected root implementations:** 0
- **Missing symbol references:** 0

## Static symbol and attribute check

`python3 scripts/check_forge_imports.py --check` also verifies static symbol and attribute
references across all runtime Python files under `src/forge/` (excluding `templates/` and
`__pycache__/`), using only the Python standard library (`ast`):

- **Imports:** Every `import forge.<mod>` and `from forge.<mod> import <name>` (including relative
  imports inside `src/forge/`) fails if `<mod>` does not exist, and must resolve `<name>` against
  `<mod>`'s runtime definitions, value-bearing assignments/annotated assignments, re-exports, child
  submodules, simple-forward targets (`sys.modules[__name__] = target`), or extracted dynamic
  exports. Bare annotations (`NAME: Type`) and `if TYPE_CHECKING:` blocks are excluded from runtime
  exports.
- **Module attribute reads:** Every `<alias>.<attr>` load (including exception handler types,
  function parameter/return annotations, lambda defaults, and qualified chains through re-exported
  modules such as `reexports.resources.ATTR`) where the receiver resolves to a `forge.*` module
  must resolve `<attr>` against that module's exports. Rebinding and shadowing are tracked in
  evaluation order, so `resources = resources.load_missing()` still checks the right-hand side
  before shadowing later reads.
- **Dynamic attribute hooks:**
  - A module-level `def __getattr__(name)` that branches only on literal string comparisons
    (`name == "..."`, `name in (...)`, or a module-level literal string set/tuple/list/frozenset,
    including `elif` chains) and raises `AttributeError` otherwise exports those literal names
    explicitly while still checking all other attribute reads.
  - A module that assigns a `ModuleType` subclass to `sys.modules[__name__].__class__` stays
    fully checked when the subclass does not override `__getattr__` (for example,
    `src/forge/workflows/machine.py` overrides only `__setattr__`). When its `__getattr__`
    delegates to `getattr(_canonical, name)` (for example, `src/forge/github.py`), exports are
    the union of the wrapper's own exports and `_canonical`'s exports.
  - A module-level `def __getattr__(name)` that delegates to `getattr(_canonical, name)` (with
    or without literal branches, as in `src/forge/runner_claim.py`, `src/forge/work_queue.py`,
    `src/forge/runner_events.py`, and `src/forge/slack_platform.py`) resolves against the union
    of its own exports, any literal branch names, and `_canonical`'s exports.
  - Only a genuinely non-literal dynamic `__getattr__` fallback exempts unknown attribute reads
    on that module. Currently zero runtime modules in `src/forge/` require an exemption.
- **Reporting:** Each missing reference is printed with `rel.as_posix():line`, the source module,
  and the missing symbol or attribute name. The summary prints `Missing symbol references: <N>`
  and the checker exits non-zero when `N > 0`.

`tests/test_forge_import_layers.py` runs the check against both fixture graphs and the real
`src/forge` tree through `.forge/always-tests.txt`.
