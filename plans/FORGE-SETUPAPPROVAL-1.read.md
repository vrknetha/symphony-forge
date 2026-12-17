---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-07T20:59:08.311094+00:00
seconds: 59.893
read_hash: 36d416470cd07d6bfda7c7fa8e4185fe3fff9e99
round: 2
passed: yes
doc_seen: 36d416470cd07d6bfda7c7fa8e4185fe3fff9e99
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: a8d9f07661b86f012eb78f0bbc540e7c28207bd8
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

1. Blocking: `TOOLS` omits `src/forge/story.py` and `src/forge/review.py`, whose `reviews == "antigravity"` checks bypass Antigravity read isolation, filter checks and filtered-copy design context when `tools = "antigravity"` is set without `reviews`
   Disposition: keep - must prove TOOLS: Exercise read isolation, filtered-file refusal, review design context and sign-off routing with direct Antigravity selection, which must carry the existing protections without a separate reviewer setting.
   Raise: Security
   When `tools = "antigravity"` is set without an explicit `reviews` key, `src/forge/roles.py:109` (`review_family`) and `src/forge/roles.py:143-144` (`read_family`) resolve to `"antigravity"`. However, `src/forge/story.py:171` (`if config.get("reviews") != "antigravity":`), `src/forge/story.py:207` and `src/forge/story.py:381` check only `config.get("reviews")`, so `forge read` skips `antigravity.clean_git` (leaving untrusted checkout Git hooks and filters active) and `antigravity.require_unfiltered` (allowing filtered plans/notes to commit). Likewise, `src/forge/review.py:432` checks `cfg.get("reviews") == "antigravity"` instead of the selected review engine, falling back to `worker.design_context` instead of `antigravity.review_design_context`, and `src/forge/review.py:810` checks only `cfg.get("reviews") == "antigravity"` for sign-off reviews. Neither `src/forge/story.py` nor `src/forge/review.py` is in `TOOLS`'s Scope.
   Case: normal use - a repo set up with `forge init --tools antigravity` (or opting in with `tools = "antigravity"` and no `reviews` key) runs `forge read` or `forge close`.
   Gain 4, Work 2, Harm 4

2. Blocking: `repo.route()` refuses `tools = "antigravity"` outside an agent chat, and item 2's precedence rule contradicts `repo.worker_family()`
   Disposition: keep - must prove TOOLS: Run work from a standalone terminal with `tools = "antigravity"` and show that it selects Antigravity over a saved `workers = "claude"`, so the direct setting works in an existing repo.
   Raise: Plan gap
   In `src/forge/repo.py:849-856`, `route()` refuses with `REFUSALS["no_session"]` (`src/forge/repo.py:41-43`, requiring a Claude Code or Codex session) whenever `cfg["tools"] != "both" and here is None`, even though line 856 never runs Antigravity natively and always uses `"kit"`. Leaving "existing Antigravity routing" unchanged breaks terminal `forge work` runs (including `tests/test_antigravity_build.py`'s no-session invocation) once `tools = "antigravity"` replaces `tools = "both"`. In addition, Done-when details 2 states that `tools = "antigravity"` "supplies the worker and review families by default, with existing precedence for explicit worker and reviewer settings", which contradicts `src/forge/repo.py:573, 811-816`: `DEFAULTS["workers"]` is `"codex"`, every repo from `src/forge/init.py:191` already writes `workers = "claude"`, and `worker_family()` makes `tools != "both"` override `workers` (except `workers = "antigravity"` overrides `tools`), while `src/forge/repo.py:804` (`if cfg["tools"] != "both" and family != "antigravity"`) mislabels `tools = "antigravity"` as `workers = antigravity`. Pin whether `tools = "antigravity"` overrides an existing `workers = "claude"` line in an upgraded repo (matching `tools = "claude"`/`"codex"`) and update `route()` so `tools = "antigravity"` works without an open Claude/Codex chat.
   Case: normal use - an upgraded repo with `workers = "claude"` opts in with `tools = "antigravity"`, or a user runs `forge work` from a terminal in a `tools = "antigravity"` repo.
   Gain 4, Work 1, Harm 3

3. Blocking: `t-init-1.png` contradicts Done-when details 3 and `src/forge/init.py` on the prompted questions, confirmation promise, and partial-flag or already-adopted repo handling
   Disposition: cut the mock's scope to the order of the existing prompts and limit interactive setup to eligible repos with no flags. Use the existing adoption inputs and local-commit handoff.
   Raise: Plan gap
   Done-when details 3 directs builders to follow `docs/design/FORGE-SETUPAPPROVAL-1/t-init-1.png`, and Notes reconcile only `forge/adopt` to `fix/adopt-forge`. Three unresolved contradictions remain against `src/forge/init.py`: `t-init-1.png` asks `Does this app have screens people use? [y/n]`, which maps to no `forge.toml` key (`src/forge/repo.py:567-571`) or adoption flag (`src/forge/init.py:19-33`), while omitting Actions, required checks, interface paths, merger and never-touch (`src/forge/init.py:441-451, 480-482`); `t-init-1.png`'s final confirmation says `and opens a pull request with these settings` and labels `Main branch` as `from GitHub`, whereas `src/forge/init.py:497-505` makes one local unpushed commit and hands off to `forge close adopt-forge` and details 3 says the default branch comes from Git; and `src/forge/init.py:441-476` checks missing flags before clean-checkout (`not_current`, line 454), existing `fix/adopt-forge` (`adopting`, line 456) and existing/foreign `forge.toml` (`taken`, line 473), while details 3 specifies prompts only "with no setup flags" without pinning what happens for `forge init --tools antigravity` (partial flags from item 2) on an existing repo, whether `Merge` (`by a person`) is editable during adoption, or whether dirty/already-adopted repos refuse before prompting and reading GitHub.
   Case: normal use - an owner runs `forge init` or `forge init --tools antigravity` interactively on an existing repo.
   Gain 4, Work 1, Harm 2

4. Blocking: Trap: background callers of `nextstep._approval()` overwrite the handoff fingerprint: item 1
   Disposition: keep - must prove APPROVE: Preserve the changed-plan notice after board and runner reports, and show a current-plan confirmation with no saved handoff. Only the explicit offer represents what the owner was shown.
   Raise: Plan gap
   `plans/FORGE-SETUPAPPROVAL-1.md` specifies recording the local handoff fingerprint when `forge next` offers terminal approval so `forge story approve <KEY>` detects changes since handoff. In the codebase, `src/forge/nextstep.py:786-813` (`_approval()`) is reached via `_story()` (`src/forge/nextstep.py:667`) not only from `next_step()` (`src/forge/nextstep.py:183`) but also from `planrun._step()` (`src/forge/planrun.py:99`, run automatically by the background runner), `board.machine_board()` (`src/forge/board.py:409`, run on every board refresh), `startable()` (`src/forge/nextstep.py:197`) and `handoff_hook()` (`src/forge/nextstep.py:220`). Writing the fingerprint inside `_approval()` lets the background runner or `forge board` overwrite it with an edited plan's digest before the owner runs `forge story approve <KEY>`, suppressing the changed-plan notice (`t-approve-2.png`) and invalidating `src/forge/board.py:331-333`'s `.git/forge/` mtime cache on every poll. Pin that only `nextstep.next_step()` records the handoff fingerprint, and state what `forge story approve <KEY>` shows when run directly before any `forge next` handoff was recorded.
   Case: normal use - a plan is edited after `forge next` offered approval while the background runner or `forge board` is running, and the owner then runs `forge story approve <KEY>`.
   Gain 4, Work 1, Harm 3

5. Advisory: `TOOLS` waits on `APPROVE` only because both list `docs/guide.md` in Scope
   Raise: Plan gap
   `APPROVE` and `TOOLS` share no code files, and `TOOLS`'s tests do not depend on `forge story approve`. Four of their five shared non-test paths (`src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `docs/commands.md`) are already in `COORDINATOR_GUIDES` (`src/forge/task.py:18-21`), which `task._overlap()` (`src/forge/task.py:737-738`) allows parallel tasks to share without an `After` link; only `docs/guide.md` overlaps. Move the `docs/guide.md` updates to one task (or a small final docs wiring task) and remove `After: APPROVE` from `TOOLS` so `APPROVE` and `TOOLS` can build in parallel.
   Gain 3, Work 1, Harm 1

## Round 2

No findings.
