---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-09T06:54:35.366301+00:00
seconds: 64.709
read_hash: af2a6bb245c2d018a6661cefc55a15b5d64e3641
round: 2
passed: yes
doc_seen: af2a6bb245c2d018a6661cefc55a15b5d64e3641
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 5cde5b9ed4df5d0eb6c17d2612fa143a51d42fd6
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

1. Blocking: Plan gap: CI screenshot waiting contradicts Forge’s starter test scripts and blocks clients whose pull request CI does not run browser tests
   Disposition: defer Enabling browser tests in starter PR CI and collecting from custom checks expand the test flow. The plan limits delivery to the existing managed test job and lets review proceed when it passes without screenshots.
   Raise: Plan gap
   Case: normal use - closing a screen change on a new or upgraded Forge starter client (React or Python), or on an adopted CI web client without Playwright in its pull request test command.
   `src/forge/init.py:240-251` sets `test_place = "ci"` and `fast_test = "node scripts/test.mjs {base} ..."` for both starters, which `.github/workflows/forge.yml` runs through `forge test --change` (`src/forge/prcheck.py:625-626`).
   Both `src/forge/templates/starter/scripts/test.mjs:103,140-144` and `src/forge/templates/starter-python/scripts/test.mjs:53,79` explicitly skip `playwright install` and `test:browser` whenever `base` is passed, and `src/forge/templates/conventions/testing.md:32-33,97-99`, `src/forge/templates/brief.md:569-575`, `src/forge/templates/adopt-reference.md:55-65,84-86`, and `src/forge/templates/slow-ci-reference.md:66-68` explicitly require keeping browser tests out of `fast_test`.
   Meanwhile `plans/FORGE-CIONLY-1.md:36,38,49,57` leaves both starter scripts, `adopt-reference.md`, and `slow-ci-reference.md` out of Scope ("Keep local and sample clients, app code, default test selection... on their existing paths"), suppresses laptop screenshot pickup in CI mode, and makes missing CI screenshots after a passing run a hard refusal telling the maintainer to rerun all jobs.
   That leaves every screen change permanently blocked on new starters, upgraded starters (since `forge upgrade` does not rewrite app `scripts/test.mjs`), and adopted CI web apps without Playwright tests (which `src/forge/templates/review.md:364-365` explicitly allows). The plan must resolve the contradiction by pinning when pull request CI runs `checkScreen` (including starter scripts and guide alignment) and how upgraded starters or non-Playwright CI web clients behave without a dead-end refusal.
   Gain 5, Work 3, Harm 3

2. Blocking: Plan gap: SCREENS does not pin which commit is "base" when matching CI screenshot artifacts, causing false refusals whenever main moves
   Disposition: cut The lookup accepts only the head and base reported together by GitHub for the selected PR, and no longer refuses when matching images are unavailable.
   Raise: Plan gap
   Case: normal use - closing a screen change when the default branch has moved since branch start, while close pushes and opens the draft pull request, or before a close retry.
   `plans/FORGE-CIONLY-1.md:36,38` requires artifacts to be identified by pull request number, head, and base, and requires `close` to read artifacts for the same repository, pull request, head, and base (or an accepted same-code ancestor for the same base), without pinning which commit `base` is on the `close` side.
   In `src/forge/close.py:307-308,761-763`, `_merge_default` skips merging `origin/<default>` whenever the trial merge is clean and GitHub does not report `BEHIND`, so `baseline` (`merge-base`) is older than GitHub's `github.event.pull_request.base.sha`; meanwhile `close.py:307`'s locally fetched `origin/<default>` drifts from GitHub's event base whenever another pull request merges before push/PR creation or before retrying an already-started run (`src/forge/close.py:950-951` does not currently read `baseRefOid`).
   Matching against `merge-base` fails whenever `main` moved since branch start, and matching against local `origin/<default>` falsely refuses valid screenshots as missing on retry or after a concurrent merge. Pin `base` to the pull request's base commit from GitHub (or the workflow run's matching `pull_requests[].base.sha` for the current PR base) and cover a moved-base case in `tests/test_ci_review_screens.py`.
   Gain 4, Work 2, Harm 3

3. Blocking: Plan gap: pre-review CI wait does not reconcile checks.py’s all-checks gate, multi-check client repos, or land’s failure recovery
   Disposition: cut The early wait and recovery cover only the managed tests check and its own group jobs. Red tests use the existing land recovery, and all other checks stay at the final gate.
   Raise: Plan gap
   Case: normal use - closing a screen change on a repair round (round 2 after a blocked review), on an adopted CI client with multiple required checks, or through `forge land` when the required test check fails.
   `plans/FORGE-CIONLY-1.md:38,49,56` leaves `src/forge/checks.py` out of `SCREENS` Scope while telling builders to reuse the existing check readers and leave `forge-pr-check` to the final gate. In `src/forge/checks.py:663-685`, `_pending` evaluates every check/status in `seen`, not only `names`: on round 1 `forge-pr-check` reports `pending` (`src/forge/prcheck.py:923-926`), and on round 2 after a blocked review `forge-pr-check` posts `failure` (`src/forge/prcheck.py:930-933`), causing `checks.wait` to spin or refuse immediately before the review runs.
   Adopted CI clients always append `tests` and `forge-pr-check` alongside existing checks (`src/forge/init.py:461-465`), producing lists such as `["e2e", "tests", "forge-pr-check"]` with no `forge.toml` key naming which check supplies screenshots; the plan says singular "the test check that supplies the images and confirm it is required by the client's settings" without pinning whether `close` waits for all required checks except `forge-pr-check` or how a workflow run (including multi-group `test group N of M` jobs under required check `tests`) is verified against `cfg["checks"]`.
   In `src/forge/land.py:277-293`, `forge land` only triggers check retries and worker fix rounds when `error.entry is checks.REFUSALS["red"]`; raising a separate refusal entry when the pre-review test run fails stops `forge land` for the owner instead of sending the failure back to the builder.
   Gain 4, Work 2, Harm 3

4. Blocking: Plan gap: RULES omits Done-when 4 even though both parts must stay out of v1.2.59
   Disposition: keep - must prove RULES: Before close, verify that origin has the published v1.2.59 tag and that its cut commit excludes RULES.
   Raise: Plan gap
   Case: normal use - `FORGE-SOURCES-1/GUIDE` merges before `v1.2.59` is cut and the background runner builds and merges `RULES` under `merge = "agent"`.
   `plans/FORGE-CIONLY-1.md:22,42` requires keeping both parts out of the `v1.2.59` cut ("Before either part lands, confirm the v1.2.59 cut commit is fixed"), the newest release tag is `v1.2.58`, and `forge.toml:6` sets `merge = "agent"`.
   In the Tasks table (`plans/FORGE-CIONLY-1.md:48-49`), `RULES` has `Covers: 1, 2`, waits only on `FORGE-SOURCES-1/GUIDE`, and has no `release-order check` in `Tests`; only `SCREENS` covers item `4`. Once `FORGE-SOURCES-1/GUIDE` merges, nothing in `RULES` stops the runner from merging `RULES` into `main` before `v1.2.59` is cut. Cover item 4 on `RULES` as well (or explicitly hold starting and merging both parts until the `v1.2.59` cut commit is fixed).
   Gain 4, Work 1, Harm 3

5. Blocking: Split: SCREENS → SCREENS-UPLOAD + SCREENS-REVIEW
   Disposition: keep Retain the screenshot deliverable in two smaller parts. Upload proves the shared artifact format before review uses it.
   Raise: Plan gap
   Case: normal use - implementing all of `SCREENS` in a single task exceeds the ~400 changed-line bound and mixes workflow delivery, `close.py` refactoring at the 1,200-line ceiling, and GitHub artifact consumption.
   `plans/FORGE-CIONLY-1.md:49,56` assigns one task six production modules (`src/forge/prcheck.py` at 1,021 lines, `src/forge/close.py` at the 1,200-line ceiling, `src/forge/review.py` at 1,164 lines, `src/forge/ui_checks.py`, and a new `src/forge/review_screens.py` carrying extracted review prep, pre-review CI wait, run/attempt/artifact resolution, parent proof reuse, and PNG validation), three templates, a new end-to-end test file, and a hosted GitHub pull request proof—well over 400 non-test, non-doc lines.
   Split into `SCREENS-UPLOAD` (client workflow upload step in `src/forge/prcheck.py`, pinned artifact naming contract, `brief.md`/`conventions/testing.md`/`close-reference.md`, starter test alignment, and hosted PR proof) and `SCREENS-REVIEW` (`After: SCREENS-UPLOAD`; `src/forge/ui_checks.py`, `src/forge/review_screens.py`, `src/forge/close.py`, `src/forge/review.py`, and `tests/test_ci_review_screens.py`).
   Gain 4, Work 1, Harm 2

6. Advisory: Plan gap: SCREENS shares src/forge/review.py with approved FORGE-PRTEST-1/MAIN-REPAIR without waiting for it
   Raise: Plan gap
   Approved story `origin/story/FORGE-PRTEST-1:plans/FORGE-PRTEST-1.md` lists `src/forge/review.py` in `MAIN-REPAIR`'s Scope (`After: SHARED-INPUTS`), while `plans/FORGE-CIONLY-1.md:49` lists `src/forge/review.py` in `SCREENS`'s Scope with `After: FORGE-PRTEST-1/SHARED-INPUTS, FORGE-SOURCES-1/GUIDE`.
   Once `FORGE-PRTEST-1/SHARED-INPUTS` merges, both `MAIN-REPAIR` and `SCREENS` become eligible simultaneously and collide on `src/forge/review.py` in `src/forge/task.py:610-612`; waiting on `FORGE-PRTEST-1/MAIN-REPAIR` (which already waits on `SHARED-INPUTS`) avoids the overlap cleanly.
   Gain 3, Work 1, Harm 1

## Round 2

7. Advisory: Test: SCREENS-UPLOAD changes src/forge/prcheck.py without an automated pytest test in its Tests cell
   Raise: Test
   In `plans/FORGE-CIONLY-1.md:51`, `SCREENS-UPLOAD` edits `src/forge/prcheck.py` to render the client screenshot upload step and its guards, but lists only `Hosted screen proof, release-order check` in `Tests` (while `tests/test_review_record_reuses_parent_tests.py::test_2_tests_workflow_reuses_only_a_review_record_on_a_tested_parent` is listed only on `SCREENS-REVIEW`).
   `src/forge/templates/brief.md:300-303,682` restricts `check:` proof entries to settings, docs, tests, or post-merge proof, so code review on `SCREENS-UPLOAD` may block on the missing automated workflow-generation test; adding a pytest check to `SCREENS-UPLOAD`'s `Tests` cell (test paths do not cause Scope overlaps per `src/forge/task.py:733-735`) verifies the generated artifact name, `pull_request` event guard, reuse guard, and `forge-source` exclusion directly on that PR.
   Gain 3, Work 1, Harm 2
