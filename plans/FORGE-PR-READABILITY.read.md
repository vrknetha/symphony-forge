---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-13T10:09:31.080705+00:00
seconds: 31.561
read_hash: ce84aa5e30362d94410e6eed44d994a4689dbb37
round: 2
passed: yes
doc_seen: ce84aa5e30362d94410e6eed44d994a4689dbb37
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: abfb8456711fdbb6a4039ae8137b10936ea23c38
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

1. Blocking: Done-when 3 requires running the new-repo command cases on macOS, Linux, and Windows, which this repo's Linux-only pull-request CI cannot execute.
   Raise: Plan gap
   Case: normal use - a builder implementing `BODY` tries to satisfy Done-when 3 (`plans/FORGE-PR-READABILITY.md:20`) and Done-when detail 3 (`plans/FORGE-PR-READABILITY.md:34`) through this repo's CI checks (`forge.toml:9-10` sets `test_place = "ci"` and `checks = ["tests", "forge-pr-check"]`).
   Every job in `.github/workflows/forge.yml:23,63,132,154,221` runs only on `ubuntu-24.04`. The only multi-OS workflow (`.github/workflows/forge-next.yml:6-14,51-91`) triggers on `pull_request` only for `src/forge/mod/**`, `src/forge/runner_view.py`, `.claude-plugin/marketplace.json`, `.github/workflows/forge-next.yml`, and three runner/pane tests, and its Windows step (`.github/workflows/forge-next.yml:68-75`) runs only two hardcoded runner tests plus the desktop pane test. `.github/workflows/forge-next.yml` is not in `BODY`'s Scope (`plans/FORGE-PR-READABILITY.md:40`). Either add `.github/workflows/forge-next.yml` to `BODY`'s Scope to execute the named PR-body tests on the `[ubuntu-24.04, macos-latest, windows-latest]` matrix, or narrow Done-when 3's builder proof to Linux/current-host execution with UTF-8 `--body-file` coverage and move cross-OS execution to a separate release/host check.
   Gain 4, Work 1, Harm 2
Disposition: cut Limit pull request proof to Linux and the current host with UTF-8 body files. The existing checks cannot run these cases on all three systems.

2. Blocking: Unproven: item 1: native handback report capture in `src/forge/native.py` has no test in `BODY`.
   Raise: Test
   Case: normal use - interactive Claude Code, Codex, and Antigravity sessions return builder reports through `forge handback` (`src/forge/native.py:519-594`), not `src/forge/worker.py`'s SDK loop.
   `plans/FORGE-PR-READABILITY.md:18,30,40,50` puts `src/forge/native.py` in Scope and specifies reusing native handback to retain change wording before close, yet none of the eight test files in `BODY`'s Scope or Tests cell (`plans/FORGE-PR-READABILITY.md:40`) invokes `forge handback`: `tests/test_runner_builds_a_started_fix.py:141-177` exercises only the background runner's Claude SDK path (`src/forge/worker.py:454-529,586-590`) and `tests/test_pr_usage_summary.py:45-124` exercises only the Codex SDK path. Because `src/forge/native.py:560-594` is a separate path that can also commit `Restore forge.toml` or `Record the proof list` (`src/forge/native.py:563,582`) and span a commit-nudge reply (`src/forge/native.py:568-576`), a bug in `native.py` that omits the report, drops pre-nudge `replies`, or binds the report to a stale commit would silently lose builder reports on native sessions while all eight planned tests still pass. Add an existing native handback test (such as `tests/test_handback_writes_proof_list.py` or `tests/test_tools_native_work.py`) to `BODY`'s Scope and Tests cell to run `forge handback` through `forge close` and verify that reported changes appear in the pull request.
   Gain 4, Work 1, Harm 2
Disposition: keep Native sessions supply builder reports too. Extend the existing handback case through close to prove the original wording survives the commit reminder and proof commit.

3. Advisory: Unproven: item 1: stacked-part base exclusion in `What changed` has no stacked test in `BODY`.
   Raise: Test
   `plans/FORGE-PR-READABILITY.md:30` requires `What changed` to describe actual edits against the branch base, excluding inherited work and Forge bookkeeping. In `src/forge/close.py:256-265,472,958`, a stacked task (`stacked_on`) uses `review_ref = f"forge-stack/{item.replace('/', '-')}"` rather than `origin/{default}`, and `_publish` does not currently receive `review_ref` or `baseline`. None of the eight test files in `BODY`'s Tests cell (`plans/FORGE-PR-READABILITY.md:40`) sets up a stacked task, so diffing against `origin/{default}` instead of `review_ref` would leak the parent part's commits and files into a stacked PR's `What changed` section while all eight planned tests pass. Extending `tests/test_stack_close.py::test_3_stacked_close_uses_only_its_changes_and_waits_for_its_base` (`tests/test_stack_close.py:72-100`) would prove that stacked PRs exclude both parent-part and merged default-branch edits.
   Gain 3, Work 1, Harm 2

4. Advisory: Trap: module line limits and brief byte ceiling: item 1.
   Raise: Plan gap
   `tests/test_rules.py:75-80` fails when any module under `src/forge/` exceeds 1,200 lines, and `tests/test_prompt_template_byte_limits.py:7-14` fails when `src/forge/templates/brief.md` exceeds 48,000 bytes. At the current commit, `src/forge/worker.py` is already at 1,200 lines (0 lines left), `src/forge/time_records.py` is at 1,197 lines (3 lines left), `src/forge/close.py` is at 1,178 lines before `FORGE-ITEMTIME-1/CI` lands, and `src/forge/templates/brief.md` is at 47,961 bytes (39 bytes left) before `FORGE-DB-BOUNDARIES-1/DELIVERY` lands. `plans/FORGE-PR-READABILITY.md:52` notes keeping formatting in `pr_block.py` and running the two rule checks, but does not call out `worker.py` and `time_records.py`'s 0–3 line headroom or running `tests/test_prompt_template_byte_limits.py` after editing `src/forge/templates/brief.md:445`.
   Gain 2, Work 1, Harm 1

## Round 2

No findings.
