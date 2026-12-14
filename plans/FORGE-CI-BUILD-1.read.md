---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-14T02:15:33.079825+00:00
seconds: 57.953
read_hash: 89907089cdd1f30221c34fed9fa2b9a1d5027e4a
round: 2
passed: yes
doc_seen: 89907089cdd1f30221c34fed9fa2b9a1d5027e4a
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: fd7acc7a62e27b9bd23a4b3c6e18ed3b23007ca2
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a27254-9a20-79c3-a3e6-70fb86532aef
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

1. Blocking: Task CI cannot be executed by a Forge worker as written because its hosted Actions workflow contradicts the worker brief and omits the test repo, fork account, and no-savings exit path
   Disposition: defer A separate hosted trial needs an owner decision. The worker uses completed runs and closes with a timing report alone when savings or hosted proof are missing.
   Raise: Plan gap
   Case: normal use - starting task CI gives a Forge worker a brief that forbids pushing or waiting on CI while the plan requires pushing candidate workflows to GitHub, configuring an isolated test repository and fork pull requests, and waiting for paired hosted Actions runs before deciding what to commit.
   `plans/FORGE-CI-BUILD-1.md:29-46` puts hosted baseline collection (including a fork code run), repeated paired hosted runs for two separate candidates and full-suite runs, an isolated test repository with `forge-review.yml` on its default branch, and hosted same-repo and fork PR checks into one worker task (`CI`). `src/forge/templates/brief.md:50, 66-72` forbids workers from editing outside the checkout, pushing, or waiting for CI evidence (`never push`; `commit and stop instead of asking the coordinator to push or run CI`). In addition, the plan does not name the isolated repository (or who creates/cleans it up), does not name the second GitHub account or organization needed to open a fork pull request (a personal account cannot fork its own repository, and first-time fork PRs require manual workflow approval), does not state what item 1 does if Actions history has no existing fork code run, and does not define how `forge close` or the story finishes if line 36's no-savings path leaves the workflow unchanged.
   Gain 4, Work 2, Harm 2

2. Blocking: Trap: Fetch less omits forge-source release-tag and archive consumers that silently widen PR tests or fail tests/test_score_upgrade.py: item 2
   Disposition: cut Checkout reductions are out of scope. Full history and tags remain available to release-map selection, release tracing, and upgrade tests.
   Raise: Plan gap
   Case: normal use - reducing fetch depth or omitting tags in forge-source test jobs causes grouped pull request runs to silently fall back to the full test suite and fails `tests/test_score_upgrade.py` whenever it runs.
   `plans/FORGE-CI-BUILD-1.md:34` lists only docs selection, close-record reuse, proof lookup, and the test picker as Git history consumers, and `plans/FORGE-CI-BUILD-1.md:46` checks none of the tag consumers below:
   - `src/forge/function_selection.py:110-122` verifies `refs/tags/{tag}^{commit}` and `git merge-base --is-ancestor <cut> <base>` (and reads `<cut>:<name>`); missing tags or shallow history do not fail the job, so they silently widen every grouped PR run to the entire suite (`the release test map does not match release <tag> on this branch`).
   - `src/forge/fullrun.py:26-27` checks `git show-ref --verify --quiet refs/tags/v{__version__}` in `release_trace`.
   - `tests/test_score_upgrade.py:24, 31-33` runs `git -C <ROOT> archive v1.2.10 src .codex/skills .claude/skills` directly against the CI checkout, which fails if tag `v1.2.10` or its objects are absent.
   Gain 4, Work 1, Harm 3

3. Blocking: Unproven: item 2: missing-wheel refusal message and merge_group install guard when docs-check is skipped
   Disposition: keep Both behaviours are required. The generated-workflow proof now covers the missing-wheel refusal and the source install when docs-check is skipped on merge_group.
   Raise: Test
   Case: normal use - a generated forge-source workflow whose `tests` job omits the `github.event_name == 'pull_request'` guard around wheel download or omits the rerun-all-jobs message passes every test in the `Tests` cell while breaking `merge_group` runs and failing without the promised message when a wheel is unavailable.
   `plans/FORGE-CI-BUILD-1.md:33` requires failing a group with a message to rerun all jobs when a needed wheel cannot be retrieved, and `plans/FORGE-CI-BUILD-1.md:40` requires keeping `merge_group` jobs on their current setup path. In `src/forge/prcheck.py:62-63, 87-89, 629-630`, `docs-check` runs only on `pull_request`, while `tests` also runs on `merge_group` with `docs-check` skipped and its outputs empty. In `plans/FORGE-CI-BUILD-1.md:46`, `tests/test_ci_build_workflow.py` only runs a successful source test group through the changed setup, the listed existing tests do not check `forge-source` install steps or missing-wheel errors, and hosted reruns exclude `merge_group` and test only successful wheel delivery.
   Gain 4, Work 1, Harm 2

4. Advisory: After link to FORGE-TESTSETUP-1/TOOLS blocks task CI for a test-path overlap that Forge exempts
   Raise: Plan gap
   `plans/FORGE-CI-BUILD-1.md:46, 55` lists `FORGE-TESTSETUP-1/TOOLS` in `After` because of overlapping test scope (`tests/test_ci_build_workflow.py` vs `FORGE-TESTSETUP-1/TOOLS`'s `tests/test_*.py`). `src/forge/task.py:733-735` explicitly exempts paths containing `tests` from Scope overlap (`_overlap` returns `False`), none of `FORGE-TESTSETUP-1/TOOLS`'s non-test files overlap `CI`'s Scope, and `FORGE-TESTSETUP-1` leaves hosted CI unchanged when `FORGE_TEST_TOOLS_DIR` is unset. Listing it in `After` causes `can_start` (`src/forge/task.py:598-606`) to block `FORGE-CI-BUILD-1/CI` behind an unrelated story.
   Gain 3, Work 1, Harm 1

## Round 2

5. Advisory: Unproven: item 3: a successful review job can leave the required status pending
   Raise: Test
   `plans/FORGE-CI-BUILD-1.md:35,41` requires the report to distinguish the posted review status but checks results only against Actions jobs and attempts. `.github/workflows/forge-review.yml:108-121` posts `pending` for a missing review and exits successfully. `tests/test_pull_request_review_pending.py:60-73` confirms this distinction. A report recording success for that attempt could pass the proposed check. Verify the posted status on the pull request head against the matching job URL, and record it as unknown when unmatched.
   Gain 3, Work 1, Harm 2
