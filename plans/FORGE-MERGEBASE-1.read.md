---
reader: claude (claude-sonnet-5-5)
read_at: 2026-12-04T05:43:17.536394+00:00
seconds: 11.878
read_hash: 38dcabf6289dc38ddd2ed0e95649c19110605638
round: 2
passed: yes
doc_seen: 38dcabf6289dc38ddd2ed0e95649c19110605638
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: cf32f0a49ccfdda8cbaf39897ae5268cdbb2f311
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session: 7ab58a3c-ea3a-48a9-9e02-6e1ec17cbb57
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

1. Blocking: The plan does not say how `forge merge` and `forge land` behave on a branch that requires GitHub's merge queue. It does not say whether Forge waits or returns, or what happens when GitHub removes a failing entry from the queue.
   Raise: Plan gap. Case: normal use - a queued pull request fails its checks on the queue commit, as in Done-when 2, while `forge land` is running.
   Today `gh pr merge` returns 0 when it adds a pull request to the queue. The state is then not MERGED, so merge refuses with "pending" (`src/forge/merge.py:253-281`).
   The fix-round logic in land reads failures from the pull request head through `worker._failing(branch)` (`src/forge/land.py:230-253`). It never sees a failure on the `gh-readonly-queue` commit. A removed pull request would neither get a fix round nor show a clear stop.
   Forge has no code that detects a queue (searching `src/forge` for `isInMergeQueue|mergeQueue|merge_queue|autoMerge` finds nothing).
   The plan only says "keep queued work open until GitHub reports it merged" and "a retry must leave an already queued head alone". No Done-when item or test names the removal case or what the agent sees.
   Gain 4, Work 1, Harm 2
   Disposition: keep the existing queue path with a queued return, a GitHub timeline link on removal after failed checks, and cleanup after a confirmed merge. GitHub owns the check wait. Automatic repair stays out of scope.

2. Blocking: The `tests` job on `merge_group` is told to "run the configured app suite" and skip path selection. Read as the full suite, this contradicts decision 0107. Read as related tests, the plan does not say which base they use.
   Raise: Plan gap. Case: normal use - every merge through the queue.
   `docs/decisions/0107-test-place.md:27-29` and `:33` say the pull request runs related tests, the full suite runs nightly, and "everyday merges do not" wait for a full run. The generated `tests` command is `forge test --change` (`src/forge/prcheck.py:388`).
   The selection and reuse steps take `BASE_SHA` from `github.event.pull_request.base.sha` (`src/forge/prcheck.py:83,113`). That value is empty on `merge_group`.
   A builder must ask one question: full suite on every queue commit, or `forge test --change` against `merge_group.base_sha`? Related tests are enough for the Done-when 2 case, because the new test file is part of the change.
   Gain 4, Work 1, Harm 2
   Disposition: keep decision 0107's related-test rule and use the merge group's base commit for selection. The added browser test is in that change, so the ordinary queue check needs no full-suite requirement.

3. Advisory: Split: FRESH → (a) the fresh-check rule for direct merges and removal of the draft train; (b) the merge path for queued pull requests.
   Raise: Plan gap (task too big).
   Removing the train touches a lot of code:
   - `_form_train`, `_train`, `_stale`, `_red` and `_settled` (`src/forge/land.py:857-1082`)
   - the member path (`src/forge/land.py:153-163`) and the hold/held logic in `_queue`
   - the train branches in merge (`src/forge/merge.py:33,116,239-247`)
   - the `train` parameter of `checks.wait` (`src/forge/checks.py:124-128`)

   The queue path is all new code: detect the queue, add the pull request, write the completion markers into the pull request body, handle retries and clean up. Nothing in the code does this today.
   Together that is 17 Scope files, including 7 test files, for one Done-when item. That is well over about 400 changed lines.
   Gain 3, Work 1, Harm 1

4. Advisory: FRESH waits for QUEUE (`After` = QUEUE) only because both tasks edit the shared guide files. Give the guide text to one task, or add a small last wiring task, so the two can build in parallel.
   Raise: Plan gap.
   Both Scope cells list `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md` and `.codex/skills/forge/SKILL.md`. No other file is shared: QUEUE owns the workflow, init and sync, and FRESH owns merge, land and checks. No code that QUEUE makes is needed by FRESH.
   Gain 2, Work 1, Harm 1

5. Advisory: Simpler: drop the per-member queue and review check in `forge-pr-check` on the queue commit, and rely on GitHub's admission gate.
   Raise: Plan gap (shape bigger than the Done-when needs).
   Today `forge-pr-check` runs from the base checkout only because it uses `pull_request_target` (`src/forge/prcheck.py:42-51,152-154`). On `merge_group`, GitHub runs the workflow file from the queue commit, so "trusted base code" cannot protect the job definition. The extra check therefore adds no protection against a pull request that edits `forge.yml`.
   GitHub already requires required checks such as `forge-pr-check` to pass on the pull request head before it joins the queue. It removes the pull request from the queue when its head changes.
   The planned check adds queue-data API code and a new way for the queue to fail: "fail if membership or review cannot be verified". Done-when 1 only needs the check name reported on the queue commit.
   Gain 2, Work 2, Harm 1

6. Advisory: For repos that run tests locally, the plan always publishes the combined change. This adds a `forge-pr-check` wait for each default-branch move but gives no new proof, and it conflicts with the Note to "keep the current checks for repos that ... run app tests locally".
   Raise: Plan gap (contradiction).
   `src/forge/merge.py:179-186` already runs the local tests on the combined tree before every merge after a move. `merge.py:198-200` then merges the head GitHub already checked, with the same merged tree, compared at `merge.py:158-164`.
   When the up-to-date rule is on, `requires_update` already forces the publish (`merge.py:128-130`). The new rule only adds cost in local-test repos that do not have that rule.
   Gain 2, Work 1, Harm 1

## Round 2

No findings.
