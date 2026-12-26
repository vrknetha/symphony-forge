# SymphonyForge Architecture

This document explains how SymphonyForge is structured, why its core design choices exist, and where the codebase has known structural debt we are actively paying down.

## Package layout and dependency layers

The core package lives under `src/forge/`, alongside three optional companion packages under `companions/` (`starters`, `ui`, and `aws`).

Internal imports follow a strict four-layer DAG checked automatically by `scripts/check_forge_imports.py` (including imports inside functions — zero cycles):

```text
state  -->  git  -->  adapters  -->  workflows
                                         ^
                                        cli
```

- **`src/forge/state/`** — Pure state parsing, lockfiles, run/item record formats, Slack formatting/platform helpers, and data models with no Git or external-process side effects.
- **`src/forge/git/`** — Git transport, worktree/ref/blob queries, settings parsing (`forge.toml`), and Git-backed record storage.
- **`src/forge/adapters/`** — Boundaries to external tools and OS facilities: Claude Agent SDK (`claude_turn.py`), Codex app-server SDK (`codex_turn.py`), Antigravity ACP (`antigravity.py`), Autoreview (`autoreview.py`, `review_process.py`), OS filesystem/process watchers (`runner_events.py`), SSH boxes, and AWS runner helpers.
- **`src/forge/workflows/`** — End-to-end Forge commands and orchestration: planning, work rounds, code review, close, land/merge batching, background runner, recovery, local board, CTO insights, and Slack coordination.
- **`src/forge/cli.py`** — Command dispatcher. To keep CLI startup fast (milliseconds rather than importing every workflow), `cli.py` reads command declarations lazily and imports only the module owning the requested subcommand.
- **`src/forge/board_app/`** and **`src/forge/templates/`** — Static assets for the loopback status board and templates synced into user repositories by `forge init` / `forge sync`.

## Key design choices and tradeoffs

### 1. Git is the database

Forge stores active workflow state in `.factory/` and `plans/`, durable history in Git commits and pull requests, and coordination/recovery metadata in Git refs and tags — with **no external database or hosted control plane**.

- **Why:** Any developer or CI job with Git access sees the exact state of every story, fix, approval, and review. Crash recovery works from the repository alone, and every state transition is auditable and reversible with `git revert`.
- **Tradeoff:** Long-lived active repositories accumulate `.factory/` records, `plans/` files, and ownership tags (`forge-start/*`, `forge-plan/*`). Forge relies on git object compression and explicit cleanup paths rather than a separate state service.

### 2. Isolated worktrees and cooperative agents

Each approved story part or fix runs in its own Git branch and linked worktree (`../<repo>-<item>`), so multiple builders can work in parallel without stepping on each other or on the main checkout.

- **Why:** Developers keep a clean main checkout while background workers edit, test, and commit independently.
- **Trust model:** Agents are treated as cooperative developers guarded by human plan approval, automated code review, CI tests, and human merge (`merge = "human"` by default). Worker subprocesses receive an allowlisted shell environment so host cloud/publish/Slack tokens are not inherited. See [SECURITY.md](SECURITY.md) for full details and caveats.

### 3. Local review execution with base-branch CI verification

`forge close` runs the AI code review locally (or on a configured build host) and stores the structured verdict and proof summary on the branch. GitHub Actions (`forge-review.yml`) runs code from the **default branch** to check that the PR's review record matches the diff, tests, and rules.

- **Why:** Reviews can use the developer's already-authenticated Claude/Codex/Antigravity tools without putting provider API keys in GitHub Actions secrets, while base-branch CI prevents a pull request from weakening its own verification script.
- **Tradeoff:** Local review files in `.factory/` are hash-checked rather than cryptographically signed by CI. On public repositories, required `tests` and maintainer review remain essential.

### 4. Background runner, crash recovery, and leases

The background runner (`src/forge/workflows/runner.py`) is an event-driven process (not a permanent system daemon — it exits automatically when no active work, polls, or retries remain):

- **Event watching:** `runner_events.py` watches OS wake files, lockfiles, child processes, and repository config files.
- **Crash-safe state:** Local records write via temp file + atomic rename. OS file locks automatically release if a process dies.
- **Distributed recovery:** `runner_claim.py` uses expiring leases stored in Git refs so two machines do not pick up the same orphaned item simultaneously.
- **Safe worktree cleanup:** `worktree_recovery.py` verifies and saves dirty local work under `.git/forge/recovery/` before removing a merged worktree, retrying locked checkouts (especially on Windows) with bounded backoff.

### 5. Wrapping vendor CLIs with exact pins

Forge pins exact versions of the Claude Agent SDK, Codex app-server SDK, and minimum Antigravity CLI versions, installing SDKs into isolated private directories under user data (`~/.local/share/forge/`).

- **Why:** Agent CLIs and SDK protocols evolve rapidly. Pinning keeps behavior consistent across developers and prevents surprise upstream changes from breaking unattended runs.
- **Tradeoff:** Upgrading to new provider SDKs requires an explicit Forge release and boundary test updates.

## Known architectural debt

We keep this list candid so contributors know where improvements are welcome:

1. **`workflows/` is too flat:** Most of the codebase currently lives directly inside `src/forge/workflows/`. Grouping related modules into subpackages (`runner/`, `review/`, `board/`, `slack/`) will make navigation much clearer.
2. **Oversized orchestration functions:** While files are capped at 1,200 lines, a few core loops (`runner._loop`, `slack_transport.listen`, `close._close`, `board_item_time.machine_board`) grew to 600–1,000 lines and should be refactored into explicit state objects with named steps.
3. **Legacy root compatibility shims:** Top-level forwarding modules in `src/forge/` still serve internal imports from earlier package layouts; migrating internal imports directly to layered paths will let those shims retire.
4. **Queue naming and Slack separation:** The three queue modules (`work_queue.py`, `workqueue.py`, `file_queue.py`) need clearer domain names, and the Slack integration is a strong candidate to move into a companion package under `companions/`.
