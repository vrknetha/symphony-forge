---
reader: antigravity (gemini-4-neon)
read_at: 2026-11-30T15:44:15.370197+00:00
seconds: 262.048
read_hash: 5fe1dc6dd5c80120023bd96ed09fb5895e398d92
round: 2
passed: yes
doc_seen: 5fe1dc6dd5c80120023bd96ed09fb5895e398d92
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: d96e2831a02b9cfbfb5dfa0dfa46f6f6177e639b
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

1. Blocking: `review.test_run` crashes with `bad_item` on branch `release-candidate/<tag>` in both CI and local hotfix full runs.
   Raise: Functional
   Case: normal use - running a hotfix full test run on `release-candidate/<tag>` in either CI (`forge test --full`) or local test mode
   Done-when detail 4 reuses `fullrun.py` on the `release-candidate/<tag>` branch in both CI (`src/forge/prcheck.py:366` runs `forge test --full` -> `src/forge/fasttest.py:346` -> `fullrun.run(repo.root())`) and local test mode ("reuse the full-run executor on the clean candidate worktree").
   `fullrun.run` calls `review.test_run(top, command, sha, always=True)` (`src/forge/fullrun.py:93`). In `src/forge/review.py:467-468`, `pull_request_branch(top)` returns `"release-candidate/<tag>"` and `branch_item` returns `None`, so `item` defaults to `"release-candidate/<tag>"`.
   `review.test_run` then passes `item` to `repo.record_run(top, item, "test")` (`src/forge/review.py:565`) and, in its `finally` block, `repo.record_timing(top, item, "test run", ...)` (`src/forge/review.py:658`). Both call `repo.read_state(item, top)` (`src/forge/repo.py:466, 482`) -> `repo.state_path(item)` (`src/forge/repo.py:1114-1118`), which refuses any string that does not match `repo.ITEM` (`src/forge/repo.py:1111`). Because `"release-candidate/v1.0.1"` contains lowercase letters, `/` and `.`, both raise `REFUSALS["bad_item"]` before tests can start or finish.
   `src/forge/review.py` is not in `HOTFIX`'s Scope. Handle non-item branches on that test-run path (and add `src/forge/review.py` to `HOTFIX`'s Scope if changed there; note `src/forge/repo.py` is already at 1,199 of 1,200 lines).
   Gain 5, Work 2, Harm 3
   Disposition: cut - fixed in the plan: the hotfix candidate branch and its full run are cut from the story (Risks and What changes for you say it is deferred to a later story), so no test run uses a non-item branch.

2. Blocking: `forge-pr-check` in `forge.yml` passes no `GH_TOKEN` to `forge hook pr-check`, so the return-PR provenance check fails on GitHub Actions.
   Raise: Functional
   Case: normal use - opening a hotfix return pull request from `main` into `develop` on GitHub Actions
   Done-when details 4 and 5 require `prcheck.pr_check` (`forge hook pr-check`) to verify hotfix proof recorded as GitHub commit statuses (`forge-release-review` and `forge-full-suite`) on the published production tip.
   In `src/forge/prcheck.py:175-181`, the generated `forge-pr-check` job's `review` step passes only `BASE_SHA`, `HEAD_SHA` and `HEAD_REF` in `env:`; `GH_TOKEN: ${{ github.token }}` is set only on the subsequent `Report review status` step (`src/forge/prcheck.py:185`). Today `forge hook pr-check` is completely offline and makes no `gh` calls.
   Without `GH_TOKEN` on the `review` step (and handling self-hosted runners without `gh`, which `src/forge/prcheck.py:199-205` explicitly supports), every GitHub Actions `forge-pr-check` run on a hotfix return pull request will fail to query GitHub statuses while `test_5` using the local stub `gh` still passes.
   Either update the opted-in workflow's `review` step in `src/forge/prcheck.py:175-181` to pass `GH_TOKEN: ${{ github.token }}` (with a Python fallback when `gh` is absent, and document that workflow change in `What changes for you` bullet 6), or verify the return check solely from local Git refs/tags without querying GitHub from `pr_check`.
   Gain 5, Work 2, Harm 3
   Disposition: cut - fixed in the plan: the return pull request and its `forge-pr-check` rule are cut with the hotfix, so `forge hook pr-check` stays offline and `forge.yml` does not change.

3. Blocking: Four daily-work paths outside `close._pull_request` still treat a pull request merged into `release_branch` as finished work.
   Raise: Plan gap
   Case: normal use - a fix or task pull request merged into `release_branch` while unmerged on the default branch, followed by `forge next`, `forge board`, `forge fix drop`, or automatic finished-work cleanup
   Done-when 1 promises that a pull request merged into the release branch is never taken as finished work, yet Done-when detail 1 changes only `close.py`'s item pull request selection (which covers `src/forge/close.py:201`, `src/forge/land.py:545-546` and `src/forge/runner.py:267`) and `RELEASE`'s Scope omits the other callers.
   `src/forge/doctor.py:81-84, 164` (`_cleanup_prs` -> `tidy_finished`, invoked automatically at `src/forge/cli.py:173`, `src/forge/nextstep.py:157` and `src/forge/runner.py:628`) queries `pullRequests` without `baseRefName`, marks any `MERGED` PR as finished, and deletes its worktree and local branch.
   `src/forge/board_facts.py:66, 510-512` (`FIELDS` and `merged_prs`), `src/forge/nextstep.py:169, 262-265, 322` (`forge next`), `src/forge/board.py:255, 390` (`forge board`), `src/forge/close.py:1142-1144` (`_merged`), and `src/forge/task.py:1050-1052` (`fix_drop`) all treat `MERGED` PRs as finished without checking `baseRefName`.
   Because `test_1` only exercises `close` and `merge`, it passes while those paths remain broken. Exclude `baseRefName == release_branch` across those paths, add the affected modules (`doctor.py`, `board_facts.py`, `nextstep.py`, `task.py`) to `RELEASE`'s Scope, and verify them in `test_1`.
   Gain 5, Work 2, Harm 3
   Disposition: defer - fixed in the plan: `forge close`, `forge land` and the runner skip a pull request merged into the release branch through the one `close._pull_request` change; the board, `forge next`, `doctor` cleanup and `fix drop` are named in Risks as unguarded, and the switching steps retarget open pull requests first.

4. Blocking: `forge merge <tag>`'s check-reader reuse and CI combined-change proof requirement contradict existing code and GitHub's pull-request model.
   Raise: Plan gap
   Case: normal use - running `forge merge <tag>` under `merge = "agent"` on a return pull request, especially after `develop` advances in a CI-test repo
   Done-when detail 5 says to "Reuse the existing check readers without creating an item record" in `merge.py`, without `src/forge/checks.py` in `HOTFIX`'s Scope. `checks.wait` (`src/forge/checks.py:131, 141, 166-167`) calls `repo.read_state(item, home)`, `repo.record_run`, and `repo.record_timing`, all of which crash with `REFUSALS["bad_item"]` (`src/forge/repo.py:1114-1118`) when `item` is a tag like `v1.0.1`; `checks.REFUSALS` (`src/forge/checks.py:27-36`) also print `Next: forge work v1.0.1` / `forge close v1.0.1`. Similarly, `merge.red(top, item=tag)` (`src/forge/merge.py:435-438`) returns `""` whenever `"/" not in item`, so calling `red()` for a release tag must pass `item=""` (or explicitly check tags) and format `checks.REFUSALS["not_green"]` at `src/forge/merge.py:454` cleanly.
   Detail 5 also requires: "If the default base has moved, require proof for the current combined change... Leave the production ref alone while checking the return." In CI test mode, `checks.py`'s readers (`src/forge/checks.py:679-680`) query check runs and statuses keyed only by `head_sha` (which do not record which `develop` base commit was merged when CI ran), and advancing `develop` does not trigger a new `pull_request` workflow run on `main -> develop` without pushing to `main` (which is forbidden) or taking an explicit refresh action. Pin what proves the combined change in CI mode and what recovery step the user or command takes when `develop` moves while leaving `main` untouched.
   Gain 4, Work 2, Harm 3
   Disposition: cut - fixed in the plan: `forge merge <tag>` and the combined-change proof for the return pull request are cut with the hotfix; `merge.py` is no longer in any Scope.

5. Blocking: `review.run` on the hotfix candidate fails if passed a commit SHA as `base` and inherits old `develop` review settlements from `.factory/fixes/<fix>.json`.
   Raise: Plan gap
   Case: normal use - reviewing a hotfix candidate in `forge release <tag> --hotfix <fix>`
   Done-when detail 4 says to reuse the fix's review contract, "reviewing the candidate against its production parent". In `src/forge/review.py:860-862`, `review.run` executes `git fetch -q <top> +refs/remotes/{base}:refs/remotes/{base}`, which fails if `base` is a commit SHA instead of a remote-tracking ref name such as `origin/<release>`.
   Even with `base = f"origin/{release}"`, `git cherry-pick -x C` copies `.factory/fixes/<fix>.json` (holding the original review against `develop`) into the candidate commit. `src/forge/review_history.py:70-74` reads `.factory/fixes/<fix>.json` from `origin/<release>..HEAD` as earlier review rounds of this candidate, so `src/forge/review.py:985-1003` can silently carry over earlier `develop` acceptances or below-bar/follow-up findings as already settled on the hotfix.
   Pin `base = f"origin/{release}"` and ensure the hotfix review ignores the copied `develop` review inside `.factory/fixes/<fix>.json` (adding `src/forge/review.py` to `HOTFIX`'s Scope if `review.run` changes).
   Gain 4, Work 1, Harm 3
   Disposition: cut - fixed in the plan: the hotfix review of a copied fix is cut with the hotfix, so there is no `review.run` call on a candidate and no copied review record.

6. Blocking: Reading `repo.default_config` unconditionally in `githooks.pre_push` breaks pushing `forge migrate`/`forge adopt` branches and adds a network fetch to every daily push.
   Raise: Functional
   Case: normal use - pushing a `migrate` or `adopt` branch before `forge.toml` exists on `origin/<default>`, or pushing any daily `task/`/`fix/`/`story/` branch
   Done-when detail 1 reads `release_branch` through `repo.default_config` (`src/forge/repo.py:696-705`), which fetches `origin/<default>` and refuses with `REFUSALS["no_config"]` when `origin/<default>:forge.toml` is absent.
   Before a `migrate` or `adopt` pull request merges (`src/forge/close.py:200`), `origin/<default>` has no `forge.toml`, so reading `repo.default_config` on every push in `src/forge/githooks.py:195-223` refuses those pushes and adds an extra network `git fetch` to every ordinary branch push.
   In `pre_push`, skip release-branch checks when all pushed refs are Forge work branches (`refs/heads/task/`, `fix/`, `story/`, `forge/`, `refs/tags/forge-`), and treat a missing `origin/<default>:forge.toml` as unset (`""`).
   Gain 4, Work 1, Harm 3
   Disposition: keep - fixed in the plan: detail 3 reads the setting only when a pushed ref is not a Forge work branch, from the already fetched `origin/<default>:forge.toml` with no fetch, and treats a missing file as unset; a test pushes a task branch with no `forge.toml` on the default branch.

## Round 2

No findings.
