---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-10T11:24:04.704796+00:00
seconds: 33.631
read_hash: 1e7c2f417fea3313175df880cf5704bbc78aea8d
round: 2
passed: yes
doc_seen: 1e7c2f417fea3313175df880cf5704bbc78aea8d
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 61cb3ada58e53fb9020eadbfe0371f40874075f2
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

1. Blocking: Done-when details 1(c) omits deleting `refs/tags/forge-start/<branch>` and `refs/tags/forge-plan/<branch>`, so restarting a withdrawn part crashes `forge task start`
   Raise: Plan gap
   `src/forge/task.py:361-365` (`publish_start`) runs `git update-ref refs/tags/forge-start/<branch> HEAD ""` (empty oldvalue fails if the tag already exists) and pushes with `--atomic --force-with-lease=refs/tags/forge-start/<branch>:`, while `src/forge/task.py:238` (`main_ref`) fetches `--tags` from `origin` before `_new_checkout`. When `carry` is set on restart (for example after another part merges the plan to `main` while `story/<KEY>` moved ahead), `src/forge/task.py:325` also runs `git update-ref refs/tags/forge-plan/<branch> <carry> ""`. Because Done-when details 1(c) only deletes the remote and local branches and leaves both tags locally and on `origin`, `forge task start` will fail on Done-when item 3 after already creating the worktree and state commit. Delete both `refs/tags/forge-start/task/<KEY>-<TASK>` and `refs/tags/forge-plan/task/<KEY>-<TASK>` on `origin` and locally (when present) in 1(c).
   Case: normal use - withdrawing any started part and later starting it again with `forge task start`
   Gain 5, Work 1, Harm 3
   Disposition: keep The plan now deletes both start tags on origin and locally with the branch, and test 3 checks that the part starts again.

2. Blocking: Checking origin refs, merge state and divergence in 1(a) before `fetch` in 1(b), and allowing local behind origin without pinning the save base, can silently lose remote commits
   Raise: Data loss
   Done-when details 1 specifies "In order: (a) refuse when the part has no task branch locally or on origin, when its state is on the default branch or a pull request for it is merged..., when the local and origin branches have diverged (same fast-forward test and refusal as `fix_drop`)...; (b) save: fetch, then make one commit from the branch tip plus the files `task.worktree_files(path)` returns". Checking 1(a) before fetching compares stale `origin/*` refs (unlike `fix_drop` at `src/forge/task.py:1036` and `story_drop` at `src/forge/intake.py:310`, which fetch first), so commits pushed from another machine or a recent merge on `origin/<default>` bypass 1(a) and 1(c) deletes the remote branch with unfetched commits. In addition, `fix_drop`'s divergence check (`src/forge/task.py:1079-1081`) allows `local` strictly behind `origin` only because `fix_drop` refuses dirty worktrees (`src/forge/task.py:1046`) and fast-forward merges `remote` (`src/forge/task.py:1091`). `withdraw` allows uncommitted edits without moving the branch: saving from `local` drops remote-only commits before deleting `origin/<branch>` (contradicting Notes), while overlaying dirty worktree files onto `origin/<branch>` overwrites newer remote changes. Move `fetch` before 1(a) and pin the behind-origin rule (refuse when both exist and `origin/<branch>` is not an ancestor of `local`, or save `origin/<branch>` directly only when there is no local branch or the worktree is clean and refuse when dirty and behind).
   Case: normal use - another machine or teammate pushed commits to the part's remote branch, or merged it, before the owner runs `forge task withdraw`
   Gain 5, Work 1, Harm 5
   Disposition: keep The plan now fetches first, refuses unless the origin tip is inside the local branch, and saves from the origin tip when there is no local branch.

3. Blocking: Done-when details 1(c) leaves `.git/forge/threads/task/<KEY>/<TASK>.*` behind, so a restarted part inherits the withdrawn attempt's builder question, chat session or pending remote round
   Raise: Plan gap
   1(c) calls `antigravity.clean_item(top, item, path)` (`src/forge/antigravity.py:93-111`, which only removes Antigravity data folders and `work_log`) and `stops.lift(top, item)` (`src/forge/stops.py:146-164`), leaving `.git/forge/threads/task/<KEY>/<TASK>.json`, `.log`, `.lock` and `.related-tests.txt` (`src/forge/codex.py:817-828`) intact. When the part later starts from scratch, `codex.record` (`src/forge/codex.py:186-224`) still reads that local file even though the new `.factory` state has no `chat`: a stale `question` makes `forge work` refuse immediately (`src/forge/worker.py:261-263, 333-335`) and flags the part in `needs_you` (`src/forge/machine.py:616`); a stale `start` marks round 1 as a fix round (`src/forge/worker.py:266-267`) and resumes the withdrawn Codex/Claude session (`src/forge/worker.py:344-348`); and a stale `box_round` triggers `box_rounds.recover` / `require_recovered` (`src/forge/worker.py:179, 321`). Remove the part's thread files under `codex._item_file(top, item, ..., "Build")` in 1(c).
   Case: normal use - withdrawing a part after a build round (such as one that ended with a builder `Question:` about a missing prerequisite) and starting it again after its `After` entries merge
   Gain 4, Work 1, Harm 3
   Disposition: keep The plan now deletes the part's thread files so a restarted part inherits no old question, session or remote round.

4. Blocking: `cli.py` wakes the background runner right after `forge task withdraw`, immediately restarting a part withdrawn before its `After` entries are added
   Raise: Plan gap
   `src/forge/cli.py:220-221, 246-248` sets `wake_runner = args.words not in ("test", "release")...` and calls `runner.wake(Path.cwd())` on exit 0. Once woken, `src/forge/runner.py:201-240, 715-780` finds unstarted parts of recent approved stories and immediately runs `forge task start` on any part whose `After` entries are empty or merged. Done-when details 3 models withdrawing before adding `After` ("start the part that has no After entry, withdraw it, add an After entry on the part that is still unstarted"), which only avoids restarting in `test_3` because `test_story_hold.py:41` sets `FORGE_NO_RUNNER=1`. Exclude `"task withdraw"` from `wake_runner` in `src/forge/cli.py:220` and note in the guide to add missing `After` entries before withdrawing when a runner may already be running.
   Case: normal use - an owner withdraws a part that started too early and then edits the story plan to add its missing `After` entries with the background runner enabled
   Gain 4, Work 1, Harm 2
   Disposition: keep The plan now leaves the command out of the runner wake and tells owners to add the After entries before withdrawing.

5. Advisory: `test_4_stop_with_nothing_to_stop_leaves_no_notice` checks `forge lanes --json`, which does not read owner stops
   Raise: Test
   `src/forge/machine.py:596-625, 658-666` (`lanes` and `needs_you`) reads only cold-read round limits, builder questions and state `stop` fields; it never reads `runner.json`'s `stopped` list or `stops.open_list`, so the `forge lanes --json` check passes even with the bug unfixed. `forge hook context` (`src/forge/nextstep.py:212`) covers startup notices, and `forge next --offline` (`src/forge/cli.py:186`) is the command that reads `stops.open_list` directly. Replace `forge lanes --json` in `test_4` with `forge next --offline`.
   Gain 2, Work 1, Harm 1

6. Advisory: Replacing the `plan-reference.md:263` line breaks an existing guide assertion in `tests/test_guide_catchup_1_2_40_to_46.py:31-32`
   Raise: Plan gap
   Notes instructs `WITHDRAW` to replace the line at `src/forge/templates/plan-reference.md:263` ("No command retires a started part..."), but `tests/test_guide_catchup_1_2_40_to_46.py:31-32` asserts that exact sentence in the synced guides. List that test update in `WITHDRAW` so the builder updates the stale assertion cleanly.
   Gain 2, Work 1, Harm 1

7. Advisory: Notes' reason for omitting a stacked-dependent guard contradicts default `stack = "on"`
   Raise: Plan gap
   Notes states that guarding parts other started parts depend on is unnecessary because "`After` waits for a merge, so such a part cannot be started through the normal flow." With default `stack = "on"` (`src/forge/repo.py:533`), `task.can_start` / `task.stack_base` (`src/forge/task.py:591-678`) lets a human start an `After`-dependent part on top of a reviewed, unmerged part, recording `stacked_on` (`src/forge/task.py:583`) and targeting its pull request at `task/<KEY>-<TASK>` (`src/forge/close.py:261`); withdrawing the base orphans that pull request and leaves the child carrying the withdrawn commits (the case `fix_drop` refuses at `src/forge/task.py:1063-1077`).
   Adds work: refuse withdrawing a part that another unmerged part has `stacked_on`; F 1 x H 2 = 2; 2 x C = 2
   Gain 2, Work 1, Harm 2

## Round 2

No findings.
