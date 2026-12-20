---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-10T08:08:47.184375+00:00
seconds: 443.742
read_hash: b04ed482b2cfd90178e827e08cb786b4f4280938
round: 2
passed: yes
doc_seen: b04ed482b2cfd90178e827e08cb786b4f4280938
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: a8477d38d631ec87113ef2fb03b4903d314ad10f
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

1. Blocking: Unpinned pending-cleanup interface across `FIND`, `CLEAN`, and `RESUME`, and duplicate `src/forge/doctor.py` ownership.
   Disposition: keep - must prove RESUME: A pending record keeps a leftover folder visible once after Git unregisters it. The runner uses the shared cleanup entry point to retry a failure while the checkout is still registered.
   Raise: Plan gap
   Case: normal use - a merged worktree fails removal (including after Git unregisters it) and must stay listed as one pending queue row in `forge next` and be retried by the runner.
   Done-when detail 3 requires keeping a single pending queue row even when Git unregisters the worktree before its folder is gone, yet `story.worktrees()` (`src/forge/story.py:837-843`) and `story.live_worktree_entries()` (`src/forge/story.py:823-825`) omit unregistered folders, so `FIND`'s `src/forge/recovery.py` can only see them by reading the recovery records under `repo.forge_dir(top) / "recovery"` or calling a shared reader. Neither `FIND` nor Done-when detail 1 pins the recovery record filename/schema, the pending-cleanup reader interface, or the cleanup dispatch entry point that `RESUME` calls, and `CLEAN` has neither `src/forge/recovery.py` nor `src/forge/nextstep.py` in Scope. In addition, `src/forge/doctor.py` appears in both `FIND` and `CLEAN`'s Scope instead of belonging to one task (`CLEAN`), while `FIND` should pin the pending-cleanup record contract in `src/forge/recovery.py`.
   Gain 4, Work 1, Harm 3

2. Blocking: Recovered planning stories have no pickup path in `story.py` or `approval.py`, and `nextstep.py` treats worktree-less stories as approved.
   Disposition: keep - must prove FIND-PICKUP: A named read picks up the existing story branch without resetting it and reaches the ordinary approval gate. Require a checkout for approval so the hook can verify the plan on disk.
   Raise: Plan gap
   Case: normal use - a planning story recovered from a local branch, remote branch, open PR, or `forge-start` record has no local worktree yet when listed by `forge next`.
   Done-when detail 1 keeps queue collection separate from worktree creation and says to reuse "the story checkout helper inside the existing planning lock for plans", but `src/forge/story.py` and `src/forge/approval.py` are absent from `FIND`'s Scope. `story.story_checkout()` (`src/forge/story.py:852-858`) never creates a worktree and refuses with `"There is no story {key} here."`, breaking `forge read <KEY>` (`src/forge/story.py:165, 961-962`); `story.add_worktree()` (`src/forge/story.py:861-866`) passes `-b <branch>` whenever `start != branch`, failing when a local `story/<KEY>` branch already exists; `nextstep._story()` (`src/forge/nextstep.py:663`) evaluates `digest = approval.waiting_digest(key, path) if path else None`, skipping `_approval()` for worktree-less stories; and `approval._record_approval()` (`src/forge/approval.py:192`) only scans `story.stories_here(checkout)`. Add `src/forge/story.py` (and `src/forge/approval.py`, or specify how `forge read` and approval adopt the worktree) to Scope and pin the non-resetting story pickup helper.
   Gain 4, Work 2, Harm 3

3. Blocking: Retry after an unregistered-worktree removal failure contradicts "normal Git worktree removal" and risks corrupting the verified recovery copy.
   Disposition: defer automatic deletion after Git unregisters the worktree because it requires a second removal path. Keep the folder and verified copy visible through the pending record.
   Raise: Data loss
   Case: normal use - `git worktree remove` unregisters a merged dirty worktree before failing to delete a busy or locked folder, and a later run retries cleanup.
   Done-when detail 3 clears verified saved changes before running normal Git worktree removal, keeps the recovery record on failure (including if Git unregisters the worktree before its folder is gone, as noted in `src/forge/merge.py:372-375`), and says to reuse the verified copy on retry "if the source has not changed". Once Git unregisters the worktree, a retry cannot complete via `git worktree remove` (Git refuses an unregistered directory), and because the first attempt already cleared verified files from the folder before `git worktree remove` failed, the folder on disk no longer matches the pre-clear source snapshot—risking an infinite retry failure or overwriting the verified recovery copy with the half-cleared folder. Pin a post-clear state in the recovery record so retries never overwrite a verified copy, verify that only verified/known-output entries remain under the recorded paths, and remove those entries and the empty directory when Git already unregistered the worktree.
   Gain 4, Work 2, Harm 4

4. Blocking: Contradiction on `uv.lock` disposability and `forge doctor` cleanup behavior.
   Disposition: keep - must prove CLEAN: Plain doctor reports a dirty merged checkout in place. Cleanup for confirmed merges saves changed tracked lockfiles because their edits can be user work.
   Raise: Plan gap
   Case: normal use - a merged worktree has a modified tracked `uv.lock` when `forge next`, `forge doctor`, or `forge doctor --fix` runs.
   Done-when detail 3 states that a tracked change or a changed lockfile does not make a path disposable, yet `task.worktree_files()` (`src/forge/task.py:1025`, outside `CLEAN`'s Scope) exempts modified tracked `uv.lock`, `doctor._remove_finished()` (`src/forge/doctor.py:241, 251-255, 313-316`) runs `git checkout -- uv.lock` to discard it under `--fix`, and `doctor.doctor()` (`src/forge/doctor.py:700`) runs `tidy_finished` even without `--fix`. Existing tests in `CLEAN`'s Tests cell (`tests/test_doctor_fix.py:275-294`, `tests/test_tidy_finished_folders.py:75-92`) assert that `forge doctor` (without `--fix`) and `forge next` keep merged worktrees with a modified tracked `uv.lock` while `forge doctor --fix` discards `uv.lock`. Pin whether merged worktrees with a modified `uv.lock` are now saved to recovery and removed automatically (restricting `inspect_lock`/`restore_lock` to closed-without-merge PRs, and updating or bypassing `task.worktree_files`) and whether read-only `forge doctor` still mutates/removes dirty merged worktrees.
   Gain 4, Work 1, Harm 3

5. Blocking: Post-upgrade recovery breaks on the installed-release path and before the local default branch is pulled.
   Disposition: defer recovery before the local default branch has the upgrade because it requires a separate release handoff. Recover earlier work on the first eligible pass under the new local pin.
   Raise: Functional
   Case: normal use - an existing repo on an older pin upgrades to an already-installed Forge release, the upgrade PR merges on `origin/<default>` without pulling the local default branch, and pre-upgrade work must be recovered automatically.
   Done-when detail 4 relies on the runner's existing merge polling and release handoff, but four current paths block it: `upgrade._upgrade()` (`src/forge/upgrade.py:160, 169-171, 304-307`) skips `_install_pause` and `runner.resume_after_install` when `needs_install` is `False` (and `runner.wake()` at `src/forge/runner.py:137-143` cannot pass `_PREVIOUS_PIN` to an already-running runner); `runner._local_started()` (`src/forge/runner.py:189-192`) unconditionally skips `upgrade.made()` fixes forever rather than only while `upgrade` holds `land-{name}.lock` (`src/forge/upgrade.py:165-168`), so in a human-merge repo nothing polls the upgrade PR and the runner exits (`src/forge/runner.py:858-863`) before the human merges it; `runner._loop()` (`src/forge/runner.py:688-690`) only reads local `top / "forge.toml"` instead of `origin/<default>:forge.toml`; and when the runner spawns `forge land <old-item>` (`src/forge/runner.py:319`, `changes_state: True` in `src/forge/land.py:1115`), `repo.check_pin()` (`src/forge/repo.py:986-1006`, already 1,194 lines) only bypasses an older local pin when `_older(landed)` is true, so once `origin/<default>` pins `__version__` it hands `forge land` back to the older release via `uv`. Pin how the runner tracks the upgrade fix after `upgrade` releases its lock without dispatching pre-upgrade work before `origin/<default>` pins `__version__`, and how `repo.check_pin` authorizes `__version__` once `origin/<default>` pins it.
   Gain 5, Work 2, Harm 3

6. Blocking: Missing update to `src/forge/templates/brief.md` for changed `forge merge` cleanup behavior.
   Disposition: keep The worker brief will point to the updated shared guide so workers have the same cleanup and restore instructions as coordinators.
   Raise: Gate
   Case: normal use - workers read the shipped brief, which still states the old merge-preservation rule.
   `src/forge/templates/brief.md:167-168` states that "Merge and drop keep ignored non-cache files and untracked files, except unchanged Forge hook files. The output names the kept folder and up to three paths. Keep those files until the owner decides what to do with them." Done-when 3 changes `forge merge` to save a verified recovery copy and remove the worktree (only `drop` keeps the folder). This repo's Review rules require a matching update in `src/forge/templates/brief.md` as P1, so add `src/forge/templates/brief.md` to `CLEAN`'s Scope.
   Gain 4, Work 1, Harm 2

7. Blocking: Split: FIND → FIND-INVENTORY, FIND-PICKUP.
   Disposition: keep Split the work into discovery and pickup so each part can prove its own command behavior and fit the size guidance.
   Raise: Plan gap
   Case: normal use - `FIND` exceeds the ~400-line task limit and modifies two modules already at the 1,200-line hard ceiling.
   `FIND`'s Scope spans 8 production files (`recovery.py`, `board_facts.py`, `nextstep.py`, `task.py`, `land.py`, `planrun.py`, `doctor.py`, `templates/skill.md`, plus `story.py` needed for plan checkout), combining four-source discovery, deduplication, landed/PR-history filtering, `forge next` rendering, and worktree adoption across `task.py`, `land.py`, and `planrun.py`. Both `src/forge/nextstep.py` (1,200 lines) and `src/forge/task.py` (1,200 lines) are already at the 1,200-line ceiling enforced by `tests/test_rules.py:66`, and the combined change will exceed ~400 code lines. Split `FIND` into `FIND-INVENTORY` (`recovery.py`, `board_facts.py`, `nextstep.py`, `templates/skill.md` — shared inventory, pending-cleanup record contract, and single-row `forge next` output) and `FIND-PICKUP` (`task.py`, `land.py`, `planrun.py`, `story.py` — adopting fixes, parts, and plans from the verified inventory source).
   Gain 4, Work 1, Harm 2

8. Advisory: Trap: Windows executable bits and symlinks: item 3.
   Raise: Plan gap
   Done-when detail 3 requires verifying reconstructed index and working files including paths, bytes, executable bits, and symlinks, and the cleanup test files (`tests/test_cleanup_preserves_local_files.py:21`, `tests/test_tidy_finished_folders.py:17`, `tests/test_doctor_fix.py:23`) carry `pytest.mark.platform` for Windows, macOS, and Linux. On Windows (`os.name == "nt"`), NTFS does not preserve POSIX executable bits on working-tree files and non-elevated runs cannot create OS symlinks (`WinError 1314`), so checking working-tree POSIX exec bits or materializing OS symlinks unconditionally will fail verification and stall cleanup. Clarify that executable bits and symlinks are verified from Git index/object modes on Windows and OS stat/readlink where the platform supports them.
   Gain 3, Work 1, Harm 2

9. Advisory: Repeated GitHub PR-history lookups for permanent `forge-start/*` tags on every `forge next` and 30-second runner pass.
   Raise: Scale
   `task.publish_start()` (`src/forge/task.py:360-367`) and `story.new()` (`src/forge/story.py:155`) create permanent `refs/tags/forge-start/<branch>` tags that are never deleted; promoted fixes (`src/forge/story.py:1113-1121`) delete `.factory/fixes/<name>.json` so it never lands on `origin/<default>`, and closed-without-merge or dropped-and-deleted branches also lack landed `.factory` files. Because `runner._loop()` (`src/forge/runner.py:417, 531-533`) rescans all remembered repos every 30 seconds while any work is active and `nextstep._report()` is also called with `history=None, facts=None` from `nextstep.startable()` (`src/forge/nextstep.py:197`, called at `src/forge/runner.py:754`), `planrun._step()` (`src/forge/planrun.py:99`), and `handoff_hook()` (`src/forge/nextstep.py:220`), checking exact PR history for every unlanded `forge-start` tag without batching (as in `doctor._cleanup_prs` at `src/forge/doctor.py:75-112`) and caching immutable ended-tag proofs (plus checking `from_fix` from landed state locally) will repeat GitHub API calls on every pass in mature repos.
   Gain 3, Work 2, Harm 2

## Round 2

No findings.
