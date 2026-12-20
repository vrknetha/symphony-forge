# Simplify Forge’s duplicated code

2 parts · Risks: none · New moving parts: none

## What changes for you

- Forge maintainers have fewer copies of the same logic to update. (Source: the owner's request following Neon's 6 December audit)

## Why

Forge repeats some logic, such as finding assistant templates and checking that a text edit matches exactly once. Maintainers have to update each copy by hand. Some similar-looking code handles inputs differently, so sharing it can change how Forge works.

## Done when

1. **Start by sharing the assistant test helpers for template lookup and single-match edits, and verify that the existing Python and TypeScript assistant tests pass.**
2. **Check every remaining finding against its callers and Git history before editing, and skip findings the evidence does not support.**
3. **Verify that each accepted cleanup preserves existing behaviour, including what new and upgraded client repos receive.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Share template lookup and the exact-one text replacement in `tests/assistant_copy.py`. Keep the existing TypeScript and Python copy functions and their stack-specific files, migrations and edits. Preserve `.codex` precedence, `.claude` fallback when the `.codex` path is absent, and the missing-directory error. Keep UTF-8 and make no write for zero or multiple matches. Run the existing assistant tests in the Tests column on fresh clients for both stacks with `FORGE_STARTER_LIVE=1`. Use the Starter smoke workflow on the task revision or run the named tests directly with its live setup. Confirm the copied apps ran their API and database cases. A pass with live mode off only proves the copy checks.
2. Use the audit list in Notes. Before editing, use `rg` and `git log` to find each implementation and caller on the task base and check what the default branch has already changed. Confirm each proposed change against the inputs, output and failure behaviour its callers rely on. Skip findings that no longer apply, that combine different behaviour, or whose safe version adds more code than it removes. In the commit, record each finding's disposition and the deciding caller or history evidence alongside the `Proof list:`. Keep changes within the listed paths.
3. For `ASSIST`, verify the diff stays in test support and leaves the packaged templates and setup and upgrade code untouched. New client repos keep the same optional assistant setup. Existing client repos keep their app code and the same Forge-managed files after upgrade. The live tests stage the optional templates and exercise the copied apps. For `HELPERS`, share only the release-order calculation and the common SDK environment setup and install steps described in Notes. Use the command tests in the Tests column to verify that a fresh client's sync still writes the same known-issue guidance to both hosts, doctor still repairs the pinned SDKs in separate environments, and upgrade still picks the same version and reports the same release changes. Use the installed-release test to verify that upgrade still refreshes both hosts' generated files. Keep release input handling, SDK messages and existing setup and upgrade choices.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| ASSIST | Share the assistant test helpers | Both copied apps use the same template lookup and exact-one edit, and the existing assistant tests pass on both stacks. | 1, 3 | `tests/assistant_copy.py`, `tests/assistant_copy_python.py` | `tests/test_assistant_chats.py`, `tests/test_assistant_store.py`, `tests/test_assistant_storepy.py`, `tests/test_assistant_history.py`, `tests/test_assistant_historypy.py` | — | No | |
| HELPERS | Check the remaining findings and share matching helpers | Each remaining finding has an evidence-based decision. Upgrade and release notes share version ordering, and both SDK installers share their environment and install steps. | 2, 3 | `src/forge/release_notes.py`, `src/forge/upgrade.py`, `src/forge/claude_sdk.py`, `src/forge/codex.py`, `src/forge/sdk_env.py` | `tests/test_release_notes.py::test_4_the_guide_lists_open_issues_and_drops_fixed_ones`, `tests/test_release_notes.py::test_2_upgrade_lists_the_changes_of_every_release_between`, `tests/test_upgrade_command.py::test_1_one_command_upgrades_forge_and_opens_its_pull_request`, `tests/test_tools_missing.py::test_8_missing_tools_stop_plainly_and_doctor_repairs_them`, `tests/test_doctor_fix.py::test_2_doctor_puts_back_the_git_hooks_and_the_codex_sdk`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs` | ASSIST | No | |

New moving parts: none

## Notes

`ASSIST` goes first as requested. The entries below cover all 12 findings from Neon's 6 December audit. Recheck each plan-time decision against the task base before editing.

| Audit finding | Decision and evidence |
|---|---|
| Assistant copy helpers | Share lookup and exact-one replacement. `tests/assistant_copy.py` and `tests/assistant_copy_python.py` do these identically. The TypeScript and Python copy functions wire different files and migrations. See `9590822d9` and `b5ca23a25`. |
| Atomic writes in `box_rounds.py`, `close.py`, `native.py`, `board_server.py` and `board_facts.py` | Skip the shared writer. The box writer preserves file mode, close propagates write failures, native tolerates them, and the board writers use temporary names and locking suited to their own files. `box_rounds.py` is present on the checked default-branch ref and was included in the comparison. |
| Version tuples in `antigravity.py`, `cli.py`, `doctor.py`, `release_notes.py`, `repo.py` and `upgrade.py` | Share the ordering used by `release_notes._key` and `upgrade._numbers`, with the implementation in `release_notes.py`. Keep three numbers and a release-after-prerelease flag, the optional `v` and existing suffix handling. Keep the unreadable-version error for release notes and the empty tuple for upgrade, including its caller in `approval.py`. The other parsers check tool output, minimum versions or repo pins under different rules. See `63e27355f` and `105989ca1`. |
| `**` glob matching in `githooks.py`, `owner_choices.py`, `prcheck.py` and `records.py` | Skip a common matcher. Hook promotion and sign-off both try removing every `**/`, owner choices strips only the leading prefix, and the PR check uses `fnmatch` with a leading-slash retry. The hook and sign-off share one short expression. Extracting it on its own would couple two separate policy checks. |
| Board ISO timestamp parser | Skip replacing `board._when` with `time_records.when`. The board interprets naive timestamps and converts results to UTC. The records reader requires a timezone and retains the offset. |
| `graphlib.TopologicalSorter` for `plan_scope.no_cycle` | Skip. The current walk reports a specific task row and ordered dependency loop and ignores other-story edges. A standard sort alone changes the diagnostic, and keeping a second walk to preserve it would add code. See `bdae21d3a`. |
| `argparse` for a pair parser in `prcheck.py` | Skip. The Forge entry point already takes an `argparse.Namespace`. The only `sys.argv` reads in that module are two fixed arguments in the generated full-suite status script. |
| Move the three inline GitHub scripts from `prcheck.py` to `.forge/review-tests.py` | Skip. The trusted review finds its checkout target before checking out code, and the repair dispatch and full-suite status steps run without a checkout. Moving them to the generated file would change when code is available and which revision supplies it. See `df3a7b345` and `28024c1e1`. |
| Explicit module tuple for `sync.files()` | Skip. Discovery lets each module declare what it ships, and the full path also checks Python syntax. A static list would remove automatic discovery or require keeping both systems. See `2f87e1d83` and `03bc06217`. |
| SDK environment help in `claude_sdk.py` and `codex.py` | Share data-root selection, platform interpreter lookup and the install sequence in `sdk_env.py`. Keep provider wrappers, pinned packages, separate paths, probe and cache behaviour, progress and failure text, and write each ready marker only after both `uv` steps succeed. See `14f944a4e`. The separate module cleanup story owns the Codex lock refactor. Follow Forge's file ownership gate if it already has an open task on `codex.py`. |
| Direct imports for the provider registry in `box.py` | Skip. The registry has two working paths, SSH for boxes and AWS for runners. Its lookup also supports provider-specific validation and lazy loading. |
| Shared `el` helper in the board app | Skip. The helpers in `assign.js`, `item.js`, `now.js` and `markdown.js` differ on missing and false values, nested children or event handlers. One helper would change what the board renders or add per-caller modes. |
