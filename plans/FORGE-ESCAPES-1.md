# Connect confirmed regressions to their originating changes

2 parts · Risks: none · New moving parts: none

## What changes for you

- When starting an active fix (`forge fix start`) or updating an active fix on its work branch (`forge fix amend`), you can link a confirmed regression to the merged change that introduced the problem using `--regression-of` (accepting a merged story part, fix name, pull request number, or commit on the repository's default branch) and an optional `--escape-kind` (`fix-forward`, `revert`, or `release-failure`; defaults to `fix-forward`). Forge verifies that the originating change exists in the default branch's merged history and refuses unrecognized references loudly. (Source: owner's decision to take up the Neon and Astra review plan, 15 Dec)
- The board's machine export (`forge board --json` and `forge board --out`) adds an `escapes` summary showing confirmed escaped regressions per 1,000 merged changes across the full default-branch history—keeping reverts, fix-forwards, and failed release promotions separate—alongside a separate unattributed count and a list of confirmed escape links so teams can turn real misses into regression tests and review checks. (Source: owner's decision to take up the Neon and Astra review plan, 15 Dec)
- New repositories receive the updated fix options, coordinator and builder guides, and `escapes` board view at setup and adoption; existing repositories receive them on upgrade while keeping earlier fix records without regression links readable. (Source: Forge upgrade rule)

## Why

Today Forge measures cycle time, owner touches, and the share of recent changes fixing Forge itself, plus recurring review hotspots—but none of those links a broken default branch, failed release, or production incident back to the approved change that caused it. Tracking confirmed reverts, fix-forwards, and release failures separately per 1,000 merged changes gives hard evidence on what actually escapes code review before relaxing review or merge gates.

## Done when

1. **Starting or amending an active fix can link a confirmed regression to its verified originating merged change on the repository's default branch and its escape kind, refusing unverifiable references or invalid combinations without clearing unrelated waits.**
2. **The board's machine view reports all-history confirmed reverts, fix-forwards, and failed release promotions separately per 1,000 merged changes identically online and offline across both exports, keeps unattributed failures separate without double-counting, and lists the confirmed escape links.**
3. **New repositories receive the command options, guide updates, and board summary at setup, and existing repositories receive them on upgrade while keeping earlier fix records readable.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Add a helper module `src/forge/escapes.py` and wire it into `forge fix start` and `forge fix amend` in `src/forge/task.py`:
   - CLI options:
     - `forge fix start`: add optional `--regression-of <ORIGIN>` and `--escape-kind <fix-forward|revert|release-failure>`.
     - `forge fix amend`: add optional `--regression-of <ORIGIN>` and `--escape-kind <fix-forward|revert|release-failure>` (requiring the existing `--because` flag; applies only to active fixes on their work branch). When neither `--done` nor `--append` is passed (a regression-metadata-only amendment), leave `done_when`, any pending `stop` (such as a size-limit wait), and any worker question completely untouched—do NOT clear unrelated stops or record the metadata edit as an answer to a pending owner question (`task.py:905–930`, `owner_choices.py:109–130`).
   - Validation and resolution (all verified against the freshly fetched remote default branch discovered via `repo.default_branch(top)` / `repo.start_base(top)`, never hardcoding `main` and never trusting free-form strings):
     - Passing `--escape-kind` without `--regression-of` (and with no existing `regression` record on `fix amend`) refuses loudly with a clear next action.
     - When `--regression-of` is given without `--escape-kind`, default `kind` to `"fix-forward"` (or keep the existing `kind` on `fix amend` if one is already saved).
     - Resolve `<ORIGIN>` against the discovered remote default branch's merged history in deterministic order:
       1. Merged Forge story part (`KEY/TASK`) or fix slug whose `.factory/stories/<KEY>/tasks/<TASK>.json` or `.factory/fixes/<slug>.json` exists on `origin/<default>`, resolving its landing commit on `origin/<default>` (and PR number if present in its record or commit message).
       2. Pull request number (`#123` or `123`): first resolve the merged PR's `mergeCommit.oid` from GitHub (same boundary as `close.py:998–1002`) and verify that commit is an ancestor of `origin/<default>`—handling Forge's numberless squash merges—falling back to matching `(#123)` or `Merge pull request #123` on `origin/<default>` when offline.
       3. Commit SHA (full or unambiguous short hex) that is an ancestor of `origin/<default>`.
     - Refuse if `<ORIGIN>` matches nothing on `origin/<default>`, is ambiguous, or points to the fix itself.
   - Persist `state["regression"] = {"origin": <normalized input>, "kind": <kind>, "commit": <40-char sha>, "item": <item or None>, "pr": <int or None>}` in `.factory/fixes/<slug>.json`. On `fix amend`, preserve any previous `regression` value in an amendment history list alongside the `--because` reason.
   - Update `src/forge/templates/skill.md` (keeping total size strictly under 61,500 bytes), `src/forge/templates/run-reference.md`, and `src/forge/templates/brief.md` (and synced `.claude/` and `.codex/` copies via `forge sync`) so coordinators and builders know when and how to record `--regression-of` and `--escape-kind` on confirmed regressions.
   - Update `tests/test_split_commands.py` for the updated `forge fix start` and `forge fix amend` help text, and run `tests/test_split_commands_rest.py` plus `tests/test_short_guide.py` (verifying both installed guides and a generated worker brief include the regression options).
   - Keep `src/forge/task.py` at or under 1,200 lines by placing resolution, validation, and formatting helpers in `src/forge/escapes.py`.
   - Proved by subprocess tests in `tests/test_escapes.py` exercising: `forge fix start` and `forge fix amend` with a merged Forge item key, a numberless Forge squash-merged PR number (resolved via verified GitHub `mergeCommit.oid`), and a commit SHA; an adopted repository whose default branch is `master`; default `fix-forward` vs explicit `revert` and `release-failure`; a metadata-only `fix amend` while waiting on a size-limit stop (proving the stop, worker question, and `done_when` stay intact); and every refusal message (missing origin, non-default-branch commit, `--escape-kind` without `--regression-of`, self-reference).

2. Implement `escapes.collect(top, history)` in `src/forge/escapes.py` and expose top-level `"escapes"` from `board.machine_board` (covering both `forge board --json` and `forge board --out`) without growing `src/forge/board.py` past 1,200 lines:
   - Read all landed `.factory/fixes/*.json` records from the default branch's full landing history (matching `board_facts.py:36–48` for added fix records so a later full revert of a linked fix does not erase the earlier regression from all-history metrics), never from the 7-day-trimmed `items` list in `board.py:200–205`, so `--json` and `--out` report identical all-history escape counts, rates, and entries even for fixes merged more than 7 days ago or subsequently reverted.
   - Pin `merged_changes` unconditionally to the count of first-parent commits on the default branch after the root commit (`max(0, first_parent_count - 1)`) for every export—never switching to GitHub's partial PR window—so online and offline exports over the same repository history produce identical counts and rates.
   - Collect confirmed escapes from two verified sources on the default branch:
     1. Landed `.factory/fixes/*.json` records on `landed` (read at their landing commit or latest revision on `landed` so a later full revert still retains the original linked regression) containing a valid `regression` object (`kind` in `("fix-forward", "revert", "release-failure")` and verified `commit` that is an ancestor of `landed`), recording the fix's first-parent landing commit on `landed`.
     2. Landed first-parent commits on `landed` that are themselves Git revert commits—specifically, whose commit **subject line** starts with `Revert "` AND whose commit message body contains `This reverts commit <sha>` (accepting both single-parent `This reverts commit <sha>.` and merge-commit `This reverts commit <sha>, reversing changes made to ...`) referencing a verified ancestor commit on `landed`—classified as `revert`. Never treat `This reverts commit ...` lines embedded inside a non-revert squash commit's body as either a confirmed or unattributed revert. Deduplicate against source 1 whenever a linked fix record already lands on that same first-parent commit or attributes the same `(fix_commit, origin_commit)` pair so a Forge-managed revert fix is never double-counted.
   - Collect `unattributed` strictly separately (never added into confirmed `reverts`, `fix_forwards`, or `release_failures`), giving verified attribution strict precedence over the wording heuristic and deduplicating by distinct landing commit so two unverified signals on the same landing commit count once:
     - Distinct first-parent landing commits on `landed` that have no verified attribution AND either (a) have a subject line starting with `Revert "` whose reverted commit cannot be verified on `landed`, or (b) landed an unlinked `.factory/fixes/*.json` record whose `why` explicitly matches a word-boundary `revert` or `regression` signal.
   - Output shape of `"escapes"`:
     - `merged_changes`: `int`
     - `counts`: `{"reverts": int, "fix_forwards": int, "release_failures": int, "total_confirmed": int, "unattributed": int}`
     - `per_1000`: `{"reverts": float | None, "fix_forwards": float | None, "release_failures": float | None, "total_confirmed": float | None}` (rounded to 2 decimals; `None` when `merged_changes == 0`)
     - `entries`: list sorted newest-first of confirmed escapes `{"kind": str, "origin_commit": str, "origin_item": str | None, "origin_pr": int | None, "fix_item": str | None, "fix_commit": str, "fix_pr": int | None, "at": str | None}`.
   - Proved by subprocess tests in `tests/test_escapes.py` running `forge board --json` and `forge board --out` (both online and offline) on a repo containing: merged non-regression changes, a confirmed `fix-forward` fix merged more than 7 days ago (verifying identical counts, rates, and entries across `--json`, `--out`, online, and offline), a confirmed `release-failure` fix linked by PR number, a plain Git `Revert "..."` commit, a verified Git merge-commit revert (`This reverts commit <sha>, reversing changes made to ...`), a subsequently reverted linked fix (proving both confirmed events remain visible), a Forge-linked `revert` fix (no double-counting), an unlinked revert-worded fix whose landing IS a verified Git revert (verifying `unattributed == 0` and `reverts` counts it once), a non-revert squash commit whose body contains an embedded `This reverts commit <sha>.` line from branch work (contributing 0 to both confirmed and unattributed), an unverifiable Git revert on the same landing commit as an unlinked revert-worded fix (counted once in `unattributed`), and an unlinked regression-worded fix whose landing is not a Git revert (counted only in `unattributed`).

3. New repos receive the updated `forge fix start` / `forge fix amend` options, coordinator/builder guides, and `escapes` board output at `forge init` / adoption.
   - Existing repos upgraded from the previous release receive the updated guides on `forge sync` / upgrade, continue reading all earlier `.factory/fixes/*.json` records without a `regression` field cleanly, and immediately report `escapes` in `forge board --json`.
   - Extend `tests/test_upgrade_to_installed_release.py` in task `METRICS` to verify upgraded repos keep reading earlier fix records without `regression`, receive the updated guide instructions, and report a post-upgrade linked regression in `forge board --json`.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| LINK | Link confirmed regressions on fixes | Add `src/forge/escapes.py` (origin resolution on the discovered default branch, validation, and `collect` stub), wire `--regression-of` and `--escape-kind` on `forge fix start` and `forge fix amend` (preserving unrelated stops on metadata-only amends), update `skill.md`, `run-reference.md`, `brief.md` (and synced host copies), and update command-help and guide tests. | 1, 3 | `src/forge/escapes.py`, `src/forge/task.py`, `src/forge/templates/skill.md`, `src/forge/templates/run-reference.md`, `src/forge/templates/brief.md`, `.claude/skills/forge/SKILL.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/SKILL.md`, `.codex/skills/forge/run-reference.md`, `tests/test_escapes.py`, `tests/test_split_commands.py`, `tests/test_short_guide.py` | `tests/test_escapes.py`, `tests/test_split_commands_rest.py`, `tests/test_short_guide.py` | none | no | |
| METRICS | Report escaped regressions on the board | Implement `escapes.collect` (all-history first-parent denominator, separate reverts, fix-forwards, release failures per 1,000 merged changes, verified precedence over unattributed wording, and deduplicated escape links), wire `board.py` (`<= 1,200` lines), and add board and installed-release upgrade tests. | 2, 3 | `src/forge/escapes.py`, `src/forge/board.py`, `tests/test_escapes.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_escapes.py`, `tests/test_upgrade_to_installed_release.py` | LINK | no | |

New moving parts: none

## Notes

- `src/forge/board.py` is currently at 1,200 lines (0 lines of headroom) and `src/forge/templates/skill.md` is at 61,140 bytes (360 bytes below the 61,500-byte ceiling). Keep all escape collection logic in `src/forge/escapes.py` (passing existing board inputs cleanly so `board.py` stays at or under 1,200 lines), put only a single compact mention of `--regression-of` / `--escape-kind` in `skill.md`, and place full usage detail in `run-reference.md` and `brief.md`.
- Do not add a database, external incident service, or new background job; consume only Git history, `.factory/fixes/*.json`, and existing board inputs.
- Historical post-merge attribution backfill for already-merged fixes is out of scope of this story; `forge fix amend` applies only to active fixes on their work branch.
- Keep confirmed escape metrics strictly separate from unattributed fixes so rates per 1,000 merged changes stay exact and auditable.
