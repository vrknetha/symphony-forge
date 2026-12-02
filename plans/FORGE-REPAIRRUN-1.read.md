---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-01T09:42:46.083250+00:00
seconds: 43.483
read_hash: ff07032ccb9fdac282adbedf927dc623e9a7e6c3
round: 2
passed: yes
doc_seen: ff07032ccb9fdac282adbedf927dc623e9a7e6c3
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: b493bfa025017120e5d073867db24cf72090c4ae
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

1. Blocking: `forge land` and `forge land --all` full-run hold contract (exit status, summary bucket, and merge-train path) is unpinned and conflicts with existing code and tests.
   Raise: Plan gap
   Case: normal use - a repo with a failed full run runs `forge land <part>` or `forge land --all` (including with two or more ready parts in an agent-merge CI repo)
   Done-when details 3 says single-item `forge land` and the `forge land --all` summary must "show the wait", while `HOLD`'s Tests cell says to run the existing single-item and `--all` hold cases (`tests/test_nightly_result_controls_merges.py:134-160`). Today `src/forge/land.py:288-304` raises `merge.REFUSALS["red_default"]`, prints `Stopped: <item> needs you.`, and exits non-zero; `src/forge/land.py:813, 819` places non-zero items under `Needs you` (asserted by `tests/test_nightly_result_controls_merges.py:147, 156` and documented in `src/forge/templates/skill.md:372`), whereas exit-0 waits go under `Waiting` (`src/forge/land.py:794-798, 820-822`). In addition, `src/forge/land.py:680-683` (`_form_train`) does not check `merge.red`, and `src/forge/land.py:1031-1047` (`_train`) runs train members through `src/forge/land.py:160-163` (`merge.merge`) and classifies an exit-0 unmerged member under `Needs you` as `"its pull request is not merged on GitHub."` (dropping the hold message) or a non-zero member under `Needs you`. Pin in items 2 and 3 whether `forge land` exits 0 into `Waiting` (updating `test_5`, `src/forge/templates/skill.md:372`, and handling `_form_train`/`_train` during a red full run) or stays non-zero under `Needs you` while `src/forge/runner.py:510` treats `red_default` as a wait instead of calling `stops.ended`.
   Gain 4, Work 2, Harm 2
   Disposition: keep - must prove HOLD-FOLLOWUP: Preserve exit status 1 and the `Needs you` summary, including the merge-train case, so callers still see the refusal. Prove the background runner waits for a passing full run and resumes without an owner command.

2. Advisory: Unproven: item 1: `RUN`'s tests do not explicitly cover a `manual` (`workflow_dispatch`) repair record after a failed recovery run.
   Raise: Test
   In `src/forge/nextstep.py:441-444`, a failed `workflow_dispatch` full run generates `why` and `done_when` with `kind = "manual"` (`The manual <workflow> run fails on <branch>` and `...on the next manual run on <branch>`) instead of `"scheduled"`. When a first repair merges, its dispatched full run fails, and a second repair is started from `forge next` (the recovery scenario in item 2), `RUN`'s current Tests cell ("against merged repair and non-repair fixtures") would pass with only a `scheduled` fixture while a dispatch job that matches only `"scheduled"` silently fails to launch the second full run. Name both `scheduled` and `manual` repair fixtures in `RUN`'s Tests cell.
   Gain 3, Work 1, Harm 2

## Round 2

No findings.
