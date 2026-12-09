---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-01T10:59:50.923249+00:00
seconds: 33.714
read_hash: 3370e6ce2fdc885cf9dacf28ba1097b6fca5350f
round: 3
passed: yes
doc_seen: 3370e6ce2fdc885cf9dacf28ba1097b6fca5350f
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 3ec7859efc78ceb38ab760355eea36f57c667cee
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

1. Blocking: `repo.check_pin` reads `repo.config` before delegating to a repo's pinned release, breaking the documented pre-upgrade settings fix for repos with `aws_runners`
   Raise: Functional
   Case: normal use - removing `aws_runners` in a repo pinned to an older release after the new Forge release is on `PATH` (from upgrading another repo on the same machine, or after `forge upgrade` installs the new release at `src/forge/upgrade.py:293` and then fails in the new release's `forge sync` at `src/forge/upgrade.py:312`)
   `plans/FORGE-RUNNERS-1.md` (lines 25 and 53) instructs repos with `aws_runners` to remove that line in a settings fix using their pinned release before upgrading, while line 34 makes the shared `forge.toml` reader refuse any `aws_runners` entry.
   Every state-changing command (`forge fix start`, `work`, `close`, `merge`, `sync`) calls `repo.check_pin` (`src/forge/cli.py:150-153`), which calls `config(top)["version"]` at `src/forge/repo.py:975` before checking `pinned != __version__` and delegating through `uv` at `src/forge/repo.py:1003-1010`.
   With the new Forge on `PATH`, `check_pin` invokes the new `config(top)` and refuses `aws_runners` instead of handing off to the pinned release, locking the repo out of the required settings fix until Forge is manually downgraded.
   `src/forge/repo.py:1076` already defines `_pin(text)` (used at `src/forge/repo.py:974,981,984,1017`) to read `version` without validating all keys. Have `SWITCH` read `_pin` in `check_pin` before falling back to `config(top)` (when `_pin` is empty or matches `__version__`), and cover an older-pinned repo with `aws_runners` in `tests/test_runner_provider.py::test_2_retired_runner_names_give_replacements`.
   Gain 4, Work 2, Harm 3
   Disposition: keep SWITCH reuses the pinned-release handoff so the existing settings fix can start even after the new release is installed. SWITCH must also prove this with an unfinished upgrade worktree.

2. Blocking: `SWITCH` does not pin the `repo.py`-to-`box.py` validation seam or error-wrapping contract that `SUPPORT` needs without `src/forge/repo.py` in its Scope
   Raise: Plan gap
   Case: normal use - building `SWITCH` and `SUPPORT` in sequence within their declared Scopes and verifying the exact `Provider "<name>" does not support <use>.` refusal sentence
   `SWITCH` owns `src/forge/repo.py` and `src/forge/box.py`, whereas `SUPPORT` (`After: SWITCH`) lists only `src/forge/box.py` as its production file (`plans/FORGE-RUNNERS-1.md:46-47`), sharing `src/forge/box.py` solely to refine the provider check `SWITCH` adds there.
   Done-when detail 3 (`plans/FORGE-RUNNERS-1.md:37`) tells `SWITCH` to make the config reader use `box.py`'s registry for provider choices while preserving its usual unknown-name error, without pinning a validation helper in `box.py` that `repo.py` calls. If `SWITCH` reads choices inside `src/forge/repo.py:929-930`, `SUPPORT` cannot emit `Provider "<name>" does not support <use>.` without editing `src/forge/repo.py` outside its Scope.
   Furthermore, `src/forge/repo.py:46,757-759` wraps every string from `_config_problem` in `REFUSALS["bad_config"]` (`"forge.toml is not usable: {problem}."`), which prepends `"forge.toml is not usable: "` and appends a trailing period (producing `..` if the helper returns a sentence ending with `.`). Pin the exact `box.py` helper name and contract in `SWITCH` (whether it returns a period-free problem string for `bad_config`, or raises `repo.Refused` directly with a specified `Next:` line like `added_work_min_gain` at `src/forge/repo.py:754-756`).
   Gain 4, Work 1, Harm 2
   Disposition: keep SWITCH defines the shared check in box.py so SUPPORT can give the exact refusal and next step within its existing files. Unknown names keep the usual settings error.

## Round 2

No findings.

## Round 3

No findings.
