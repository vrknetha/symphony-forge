---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-02T14:58:45.780341+00:00
seconds: 57.45
read_hash: f9bd69da9b759ffc2b4a0a2dc90001fcc8681e83
round: 3
passed: yes
doc_seen: f9bd69da9b759ffc2b4a0a2dc90001fcc8681e83
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: fe23d204a4a4a1e8a3ea55a0bc7539729b94a5f0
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

1. Blocking: READ and REVIEW omit box_rounds.py and box_ssh_rounds.py from Scope, and Autoreview on the Linux host is unaddressed
   Raise: Plan gap
   [REMOTE-2.md](file:///plans/REMOTE-2.md#L64-L65) omits `src/forge/box_rounds.py` and `src/forge/box_ssh_rounds.py` from both `READ` and `REVIEW`, and omits `src/forge/box_ssh.py` and `src/forge/autoreview.py` from `REVIEW`. `PLAN` ([REMOTE-2.md](file:///plans/REMOTE-2.md#L50), `:63`) implements only writable plan/notes turns for `planrun._turn`, not read-only cold reads (`story._sdk_read`, `antigravity.read`, `codex.run(..., "read-only")`) or review execution, and [close.py](file:///src/forge/close.py#L1-L150) (1,198 lines) and [review.py](file:///src/forge/review.py#L1180-L1200) (1,200 lines) have no room under the 1,200-line ceiling ([test_rules.py](file:///tests/test_rules.py#L66)) to absorb remote transport or guest review handling. Moreover, [review.py](file:///src/forge/review.py#L36-L39), `:800-805`, and `:965` execute reviews via the pinned third-party `autoreview` helper (`AUTOREVIEW_PIN`) and read per-engine `spent/*.jsonl` logs ([autoreview.py](file:///src/forge/autoreview.py#L111-L137)), yet nowhere in [REMOTE-2.md](file:///plans/REMOTE-2.md#L35-L53) or [box_ssh.py](file:///src/forge/box_ssh.py#L69-L126) is `autoreview` checked on the Linux host, given a setup/fallback rule when missing or unpinned, or given a snapshot/report transfer contract.
   Case: normal use - implementing READ or REVIEW within Scope, or running a remote close review on a Linux host without the pinned autoreview helper.
   Gain 5, Work 3, Harm 3
   Disposition: keep the read and review operations in the shared guest. Both tasks now own the shared files, and review checks the helper pin on its execution host and validates the returned report on the laptop.

2. Blocking: TOOLS misses Antigravity's per-worktree SSH sign-in trap, Claude Agent SDK install and zero-ready-tool setup rules, and live Claude log streaming
   Raise: Plan gap
   [REMOTE-2.md](file:///plans/REMOTE-2.md#L8), `:37`, and `:40` promise one-time sign-in per tool on Linux while running each round in a new worktree, yet `src/forge/antigravity.py` is not in `TOOLS`'s Scope (`:62`). In [antigravity.py](file:///src/forge/antigravity.py#L55-L60), `profile(top, mode="full", checkout)` derives `--gemini-dir` from `_key(checkout)`, and over `SSH_CONNECTION` each full profile requires its own login ([antigravity.py](file:///src/forge/antigravity.py#L469-L470), [doctor.py](file:///src/forge/doctor.py#L654-L660), [task.py](file:///src/forge/task.py#L341-L357)); every fresh remote worktree therefore fails as signed out unless the plan pins how one signed-in Linux profile is reused safely across run worktrees (for both `TOOLS` and `PLAN`). In addition, [box_ssh.py](file:///src/forge/box_ssh.py#L90-L96) installs only `openai-codex`, while Claude workers require the pinned Claude Agent SDK ([claude_sdk.py](file:///src/forge/claude_sdk.py#L10), `:18-56`), and `TOOLS` never pins whether setup installs `claude-agent-sdk` automatically or whether setup refuses when zero tools are ready on the host. Finally, [worker.py](file:///src/forge/worker.py#L964-L977) prints nothing to stdout for Claude until the final `result` event (`:976`), and `worker.py` is absent from `TOOLS`'s Scope, leaving Done-when 2's requirement for "a log line before the round ends" (`:41`) unpinned for Claude.
   Case: normal use - setting up SSH for Claude Code, running Antigravity rounds in fresh remote worktrees, or verifying live Claude log output before turn end.
   Gain 5, Work 3, Harm 3
   Disposition: keep one sign-in per tool. TOOLS now owns the stable Antigravity profile and Claude progress, installs the pinned Claude SDK during setup as needed, and refuses when zero tools are ready.

3. Blocking: Guest invocation entrypoint, remote process-identity stop contract, and active-round marker/nudge semantics are unpinned across ROUND, RETURN, and LANES
   Raise: Plan gap
   [REMOTE-2.md](file:///plans/REMOTE-2.md#L36) requires the guest to execute Forge's tool drivers without transport details so `FORGE-PROVIDER-3` can reuse it, yet no task pins how the laptop invokes the guest on Linux: [cli.py](file:///src/forge/cli.py#L25-L40) is already at the 27-command ceiling enforced by [test_rules.py](file:///tests/test_rules.py#L73) (and `cli.py` is in no Scope), and Forge on Linux lives in an isolated `uv tool` environment ([box_ssh.py](file:///src/forge/box_ssh.py#L83-L86)) where system `python` cannot `import forge`. Furthermore, `LANES` ([REMOTE-2.md](file:///plans/REMOTE-2.md#L44)) must stop the recorded remote process tree by verified identity and keep the pending round recoverable, while `box_ssh.off` ([box_ssh.py](file:///src/forge/box_ssh.py#L139-L143), `:181-185`) currently detects active rounds solely by `runs/<item>/<entry>.py` beside `<entry>/.git` without `<entry>.done`. `ROUND` (`:37`) pins only `provider` and `host` on the lane entry—omitting remote PID/PGID/UTC start-time fields and how `forge stop` ([machine.py](file:///src/forge/machine.py#L678-L756)) or non-worktree `PLAN`/`READ`/`REVIEW` runs interact with `.done` markers so `--box off` neither deletes active operations nor permanently refuses after a stop. Also unpinned: whether commit-nudge ([worker.py](file:///src/forge/worker.py#L417-L450)) and `_restore_settings` (`:480-488`) run inside the guest, and how remote `codex.remember` ([codex.py](file:///src/forge/codex.py#L700)) / [worker.py](file:///src/forge/worker.py#L918-L919) avoid committing Linux-only chat IDs that interfere with machine-switching full briefs (`:40`).
   Case: normal use - building ROUND, RETURN, and LANES sequentially without a pinned guest CLI entrypoint, remote process identity schema, or stop/off marker contract.
   Gain 5, Work 2, Harm 3
   Disposition: keep the existing commands. The installed guest module runs the worker steps, and shared run markers tie stop and turn-off to the verified process while keeping recovery data.

4. Blocking: Trap: no network in CI: item 2
   Raise: Test
   [REMOTE-2.md](file:///plans/REMOTE-2.md#L21) (owner-approved Done-when 2) requires "On a real Linux machine, each tool completes a normal Forge build round using the developer’s subscription", and the `Tests` column of six tasks (`ROUND`, `RETURN`, `TOOLS`, `PLAN`, `READ`, `REVIEW` at [REMOTE-2.md](file:///plans/REMOTE-2.md#L59-L65)) includes live real-Linux manual runs (`real Linux Codex build and tests`, `real Linux disconnect and return`, etc.) required "Before accepting" each part (`:41`, `:48`, `:53`). Under [review.py](file:///src/forge/review.py#L1145-L1156) and [brief.md](file:///src/forge/templates/brief.md#L418-L423), `:429`, every approved Done-when item and `Tests`-column proof is enforced at `forge close` and blocks as `Not done` when unproven. Automated CI ([test_rules.py](file:///tests/test_rules.py#L123-L133), [ssh_host.py](file:///tests/ssh_host.py#L1-L146)) has no network, no real Linux SSH target, and no live subscriptions; keep Done-when 2 and `Tests` cells strictly provable by automated command tests and place the live Linux checks in `Notes` or `must prove after merge` owner checks ([skill.md](file:///src/forge/templates/skill.md#L1262-L1264)).
   Case: normal use - running forge close and CI on ROUND, RETURN, TOOLS, PLAN, READ, or REVIEW where no real remote Linux host or live subscriptions are available.
   Gain 4, Work 1, Harm 3
   Disposition: keep - must prove after merge REVIEW (owner Forge release coordinator): Run the live Linux trial in Notes before release to verify subscription and Linux behavior outside CI. Done when and the task tests use automated SSH command proof.

5. Blocking: Disconnected fix rounds bypass worker recovery in forge land, and worker.prepare merges the default branch before _work runs
   Raise: Functional
   [REMOTE-2.md](file:///plans/REMOTE-2.md#L47) requires checking a pending remote round "On the next `forge work` (including work driven by `forge land`), under the item lock, ... before merging the default branch or starting another turn." Two codebase behaviors break this as planned: first, [repo.py](file:///src/forge/repo.py#L950-L952) calls `worker.prepare(item, tool)` ([worker.py](file:///src/forge/worker.py#L151-L168)) during `check_pin` and merges `origin/<default>` at `:159` before `_work()` starts, so pending-round recovery must be pinned inside `worker.prepare()` before `:159`; second, when a fix round (`state["status"] == "fixing"`, [worker.py](file:///src/forge/worker.py#L336)) disconnects on SSH and the user or background runner ([runner.py](file:///src/forge/runner.py#L319)) runs `forge land <item>`, [land.py](file:///src/forge/land.py#L201-L206) only invokes `worker` for `status == "started"` (at `head == start`) or `status == "working"` (with commit subject `f"{item} is working"`), so `forge land` skips `worker`, calls `close.close` (`:225`), and aborts on close's pending-round refusal (`:249-255`). `src/forge/land.py` is absent from `RETURN`'s Scope ([REMOTE-2.md](file:///plans/REMOTE-2.md#L60)).
   Case: normal use - a fix round disconnects on SSH and the developer or background runner runs forge land <item>.
   Gain 4, Work 2, Harm 3
   Disposition: keep recovery in the existing worker path. Work preparation checks before merging the default branch, and land enters that path for an interrupted fix before close.

6. Blocking: run-reference.md is missing from Scope, TOOLS leaves its brief.md change unspecified, and TOOLS touches machine.py only for a shared listing row
   Raise: Gate
   `LANES` ([REMOTE-2.md](file:///plans/REMOTE-2.md#L61)) adds remote `host` rows, non-laptop slot counting, and remote `forge stop` to `forge lanes --json` and the `/forge` pane ([register.ts](file:///src/forge/mod/hooks/register.ts#L24-L85)), which are documented in [run-reference.md](file:///src/forge/templates/run-reference.md#L5-L68) (synced to `.claude/skills/forge/run-reference.md` and `.codex/skills/forge/run-reference.md` by [story.py](file:///src/forge/story.py#L99-L102)), yet no task lists `run-reference.md` or its synced copies in Scope. In addition, `TOOLS` ([REMOTE-2.md](file:///plans/REMOTE-2.md#L62), `:73`) lists `src/forge/templates/brief.md` in Scope without stating what worker instruction changes there, and puts `src/forge/machine.py` in a third task's Scope (`ROUND`, `LANES`, `TOOLS`) solely for the one-line `COMMANDS` listing ([machine.py](file:///src/forge/machine.py#L39), rendered to `docs/commands.md`); assign that shared listing row to `LANES` (which already owns `machine.py`) and drop `machine.py` from `TOOLS`.
   Case: normal use - shipping LANES without updating run-reference.md leaves the documented lanes JSON, pane, and stop contract stale, and TOOLS adds a third shared-file dependency on machine.py for one listing line.
   Gain 4, Work 1, Harm 2
   Disposition: keep the guidance with the work it describes. LANES owns the run reference and listing, and TOOLS tells workers where to test and commit their proof.

## Round 2

7. Blocking: Sharing one remote Antigravity profile across writable and read-only turns leaves stale `config/skills.json` pointing at a prior build worktree during cold reads and reviews
   Raise: Security
   [REMOTE-2.md](file:///plans/REMOTE-2.md#L40) now shares one Antigravity profile folder per saved clone across builds, planning, cold reads, and reviews, and states "Apply the existing full-mode settings for builds and planning and the existing strict read settings and path guard for cold reads and reviews." In [antigravity.py](file:///src/forge/antigravity.py#L58-L60) and [antigravity.py](file:///src/forge/antigravity.py#L89-L96), `profile()` writes `config/skills.json` pointing to `checkout / ".codex/skills"` in `mode == "full"` and never deletes `config/skills.json` in `mode == "read"` because local runs use a separate `read-profile` directory. Reusing one profile directory across modes without explicitly removing `config/skills.json` when preparing a `read` turn leaves the previous build worktree's `.codex/skills` configured during independent cold reads and code reviews, bypassing the instruction/skill isolation enforced by [antigravity.py](file:///src/forge/antigravity.py#L170-L175). Pin removal of `config/skills.json` on `read` turns in the shared profile and test a `read` turn after a `full` turn.
   Case: normal use - running a remote Antigravity cold read or code review in the shared clone profile after a remote Antigravity build or plan turn.
   Gain 4, Work 1, Harm 4
   Disposition: keep the shared sign-in profile because clearing its skills file before each read-only launch preserves isolation for both cold reads and reviews. READ proves the transition after a build through the existing command test.

## Round 3

No findings.
