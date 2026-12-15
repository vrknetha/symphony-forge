# Connect confirmed regressions to their originating changes

2 parts · Risks: none · New moving parts: none

## What changes for you

- When starting or updating a fix for a confirmed regression, you can link it to the merged change that introduced the problem using `--regression-of` (accepting a merged story part, fix name, pull request number, or commit on the default branch) and an optional `--escape-kind` (`fix-forward`, `revert`, or `release-failure`; defaults to `fix-forward`) on `forge fix start` and `forge fix amend`. Forge verifies that the originating change exists in the repository's merged history and refuses unrecognized references loudly. (Source: owner's decision to take up the Neon and Astra review plan, 15 Dec)
- The board's machine export (`forge board --json` and `forge board --out`) adds an `escapes` summary showing confirmed escaped regressions per 1,000 merged changes—keeping reverts, fix-forwards, and failed release promotions separate—alongside a separate unattributed count and a list of confirmed escape links so teams can turn real misses into regression tests and review checks. (Source: owner's decision to take up the Neon and Astra review plan, 15 Dec)
- New repositories receive the updated fix options, coordinator and builder guides, and `escapes` board view at setup and adoption; existing repositories receive them on upgrade while keeping earlier fix records without regression links readable. (Source: Forge upgrade rule)

## Why

Today Forge measures cycle time, owner touches, and the share of recent changes fixing Forge itself, plus recurring review hotspots—but none of those links a broken default branch, failed release, or production incident back to the approved change that caused it. Tracking confirmed reverts, fix-forwards, and release failures separately per 1,000 merged changes gives hard evidence on what actually escapes code review before relaxing review or merge gates.

## Done when

1. **Starting or amending a fix can link a confirmed regression to its verified originating merged change and escape kind, refusing unverifiable references or invalid combinations.**
2. **The board's machine view reports confirmed reverts, fix-forwards, and failed release promotions separately per 1,000 merged changes, keeps unattributed failures separate, and lists the confirmed escape links.**
3. **New repositories receive the command options, guide updates, and board summary at setup, and existing repositories receive them on upgrade while keeping earlier fix records readable.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Add a pure-helper module `src/forge/escapes.py` and wire it into `forge fix start` and `forge fix amend` in `src/forge/task.py`:
   - CLI options:
     - `forge fix start`: add optional `--regression-of <ORIGIN>` and `--escape-kind <fix-forward|revert|release-failure>`.
     - `forge fix amend`: add optional `--regression-of <ORIGIN>` and `--escape-kind <fix-forward|revert|release-failure>` (requiring the existing `--because` flag; allow amending regression metadata alone without requiring `--done` or `--append`).
   - Validation and resolution (all verified against the freshly fetched default branch `main`, never trusting free-form strings):
     - Passing `--escape-kind` without `--regression-of` (and with no existing `regression` record on `fix amend`) refuses loudly with a clear next action.
     - When `--regression-of` is given without `--escape-kind`, default `kind` to `"fix-forward"` (or keep the existing `kind` on `fix amend` if one is already saved).
     - Resolve `<ORIGIN>` against the default branch's merged history in deterministic order:
       1. Merged Forge story part (`KEY/TASK`) or fix slug whose `.factory/stories/<KEY>/tasks/<TASK>.json` or `.factory/fixes/<slug>.json` exists on `origin/<default>`, resolving its landing commit on `origin/<default>` (and PR number if present in its record or commit message).
       2. Pull request number (`#123` or `123`) matched against merged commits on `origin/<default>` (e.g. `(#123)` / `Merge pull request #123` in default-branch commit messages) or merged PR records already known to Git/GitHub.
       3. Commit SHA (full or unambiguous short hex) that is an ancestor of `origin/<default>`.
     - Refuse if `<ORIGIN>` matches nothing on `origin/<default>`, is ambiguous, or points to the fix itself.
   - Persist `state["regression"] = {"origin": <normalized input>, "kind": <kind>, "commit": <40-char sha>, "item": <item or None>, "pr": <int or None>}` in `.factory/fixes/<slug>.json`. On `fix amend`, preserve any previous `regression` value in an amendment history list alongside the `--because` reason.
   - Update `src/forge/templates/skill.md` (keeping total size strictly under 61,500 bytes), `src/forge/templates/run-reference.md`, and `src/forge/templates/brief.md` (and synced `.claude/` and `.codex/` copies via `forge sync`) so coordinators and builders know when and how to record `--regression-of` and `--escape-kind` on confirmed regressions.
   - Keep `src/forge/task.py` at or under 1,200 lines by placing resolution, validation, and formatting helpers in `src/forge/escapes.py`.
   - Proved by subprocess tests in `tests/test_escapes.py` exercising `forge fix start` and `forge fix amend` with a merged Forge item key, PR number, and commit SHA, default `fix-forward` vs explicit `revert` and `release-failure`, and every refusal message (missing origin, non-default-branch commit, `--escape-kind` without `--regression-of`, self-reference).

2. Implement `escapes.collect(top, history, prs)` in `src/forge/escapes.py` and expose top-level `"escapes"` from `board.machine_board` (covering both `forge board --json` and `forge board --out`) without growing `src/forge/board.py` past 1,200 lines:
   - Count `merged_changes` as the total number of distinct merged changes landed on the default branch in the repository's history (first-parent commits on `origin/<default>` after the initial setup/root commit, or merged PRs when available, using one deterministic definition documented in `escapes.py` so the denominator is stable across machines even offline without `gh`).
   - Collect confirmed escapes from two verified sources on `origin/<default>`:
     1. Landed `.factory/fixes/*.json` records on `origin/<default>` containing a valid `regression` object (`kind` in `("fix-forward", "revert", "release-failure")` and verified `commit` on `origin/<default>`).
     2. Git revert commits on `origin/<default>` whose commit message contains `This reverts commit <sha>.` referencing a verified commit on `origin/<default>`, classified as `revert`—deduplicated against source 1 when a fix record already attributes that same revert commit or pair `(fixing_commit, origin_commit)` so a Forge-managed revert fix is never double-counted.
   - Collect `unattributed` separately (never added into confirmed `reverts`, `fix_forwards`, or `release_failures`):
     - Git revert commits on `origin/<default>` whose referenced commit is missing/unverifiable on `origin/<default>`, plus landed `.factory/fixes/*.json` records that carry no `regression` link but whose `why` explicitly signals a revert/regression fix (e.g., `revert` or `regression` word-boundary match) so teams can spot unlinked escapes and backfill them with `fix amend` or keep them separated cleanly.
   - Output shape of `"escapes"`:
     - `merged_changes`: `int`
     - `counts`: `{"reverts": int, "fix_forwards": int, "release_failures": int, "total_confirmed": int, "unattributed": int}`
     - `per_1000`: `{"reverts": float | None, "fix_forwards": float | None, "release_failures": float | None, "total_confirmed": float | None}` (rounded to 2 decimals; `None` when `merged_changes == 0`)
     - `entries`: list sorted newest-first of confirmed escapes `{"kind": str, "origin_commit": str, "origin_item": str | None, "origin_pr": int | None, "fix_item": str | None, "fix_commit": str, "fix_pr": int | None, "at": str | None}`.
   - Proved by subprocess tests in `tests/test_escapes.py` running `forge board --json` and `forge board --out` on a repo with: merged non-regression changes, a confirmed `fix-forward` fix linked to an earlier merged part, a confirmed `release-failure` fix linked by PR number, a plain Git `Revert` commit, a Forge-linked `revert` fix (proving no double-counting), and an unlinked regression-worded fix (proving separation into `unattributed`).

3. New repos receive the updated `forge fix start` / `forge fix amend` options, coordinator/builder guides, and `escapes` board output at `forge init` / adoption.
   - Existing repos upgraded from the previous release receive the updated guides on `forge sync` / upgrade, continue reading all earlier `.factory/fixes/*.json` records without a `regression` field cleanly, and immediately report `escapes` in `forge board --json`.
   - Extend `tests/test_upgrade_to_installed_release.py` in task `METRICS` to verify upgraded repos keep reading earlier fix records without `regression` and report a post-upgrade linked regression in `forge board --json`.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| LINK | Link confirmed regressions on fixes | Add `src/forge/escapes.py` (origin resolution, validation, and `collect` stub), wire `--regression-of` and `--escape-kind` on `forge fix start` and `forge fix amend` in `task.py`, update `skill.md`, `run-reference.md`, `brief.md` (and synced host copies), and add CLI/refusal tests. | 1, 3 | `src/forge/escapes.py`, `src/forge/task.py`, `src/forge/templates/skill.md`, `src/forge/templates/run-reference.md`, `src/forge/templates/brief.md`, `.claude/skills/forge/SKILL.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/SKILL.md`, `.codex/skills/forge/run-reference.md`, `tests/test_escapes.py` | `tests/test_escapes.py` | none | no | |
| METRICS | Report escaped regressions on the board | Implement `escapes.collect` (separate reverts, fix-forwards, release failures per 1,000 merged changes, unattributed separation, and deduplicated escape links), wire `board.py` (`<= 1,200` lines), and add board and installed-release upgrade tests. | 2, 3 | `src/forge/escapes.py`, `src/forge/board.py`, `tests/test_escapes.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_escapes.py`, `tests/test_upgrade_to_installed_release.py` | LINK | no | |

New moving parts: none

## Notes

- `src/forge/board.py` is currently at 1,200 lines (0 lines of headroom) and `src/forge/templates/skill.md` is at 61,140 bytes (360 bytes below the 61,500-byte ceiling). Keep all escape collection logic in `src/forge/escapes.py` (passing existing board inputs cleanly so `board.py` stays at or under 1,200 lines), put only a single compact mention of `--regression-of` / `--escape-kind` in `skill.md`, and place full usage detail in `run-reference.md` and `brief.md`.
- Do not add a database, external incident service, or new background job; consume only Git history, `.factory/fixes/*.json`, and existing board inputs.
- Keep confirmed escape metrics strictly separate from unattributed fixes so rates per 1,000 merged changes stay exact and auditable.
