---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-06T07:29:32.654469+00:00
seconds: 223.837
read_hash: d4a75be2ab0af3e8b906657c87e2fd55f8d4baff
round: 2
passed: yes
doc_seen: d4a75be2ab0af3e8b906657c87e2fd55f8d4baff
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 6c57fbcce6e49f1457d5bd7e715ac541ff57d7d1
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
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

1. Blocking: The plan has no Tasks rows and leaves the summary and Done-when details as template placeholders
   Raise: Plan gap
   `plans/FORGE-AGY-READONLY-1.md:3` still has `<n> parts · Risks: ... · New moving parts: ...`, line 38 still has `1. <Evidence, edge cases and the tests that prove item 1.>`, items 2 to 4 have no Done-when details, and the `## Tasks` table at lines 63–64 has zero rows. No task maps any of the four Done-when items to Scope, Tests, After, or User-facing values, and `src/forge/story.py:496` cannot finish a story with no tasks.
   Case: normal use - approving this plan leaves zero tasks to start and no builder specification, scopes, or proving tests for any Done-when item.
   Gain 5, Work 3, Harm 3
   Disposition: keep - fixed in the plan: the summary line, the three Done-when details and the Tasks table (ACCESS, then GUIDE after it) are filled, with Scope, Tests, After and User-facing for each part.

2. Blocking: Done-when 2 opens shell commands, `.git`, `AGENTS.md`, and outside-copy reads without specifying how writes, repo hooks, prompt-injection rules, and secrets stay blocked
   Raise: Security
   Unlike Codex's OS-level read-only sandbox (`src/forge/codex_turn.py:140,186,299`), Antigravity currently enforces read-only isolation only by stripping `.git`, `.agents`, `.agent`, `_agents`, `_agent`, `.gemini`, `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, and `tracked_sensitive_paths` in `copy_for_reading()` (`src/forge/antigravity.py:165-193`), denying `command(*)` and `write_file(*)` in `read-profile` (`src/forge/antigravity.py:92-95`), and rejecting reads outside `cwd` in `_permission()` (`src/forge/antigravity.py:342-350`). Its `PreToolUse` hook (`src/forge/deny.py:133-159`) blocks only a small destructive denylist (`rm -rf`, `git reset --hard`, `git push -f`, `--no-verify`, `gh pr merge`) and allows arbitrary shell writes, redirections, `git commit`, or `python -c`. Running `git log`, `diff`, `show`, and `status` requires `.git`, which `copy_for_reading()` strips (`src/forge/antigravity.py:173-174`); running in the real checkout or review clone (`src/forge/review.py:838`) instead exposes repository-supplied `.agents/hooks.json`, `.agents/mcp_config.json`, git hooks/diff drivers, `.env` secrets (`tests/test_antigravity_review.py:64,191`), and `AGENTS.md` (which Antigravity loads as agent instructions rather than evidence, breaking `tests/test_antigravity_review.py:144-146,200,262-263`). The plan also does not say how `src/forge/antigravity.py:370,557-575` (which prepends `"Shell commands are unavailable in read-only mode."` and retries on tool refusals) changes, or whether sibling caller `intake.start` (`src/forge/intake.py:85`, which also calls `antigravity.read(..., kind="explore")`) gets the same access.
   Case: normal use - any Antigravity ask, cold read, or code review on a repository or untrusted branch can write files, execute repo-supplied hooks or git drivers, follow malicious `AGENTS.md` instructions, or read secrets unless the enforcement mechanism and security exceptions are pinned down.
   Gain 5, Work 3, Harm 5
   Decided: Shell: full shell, not an allowlist. Antigravity read-only turns may run any command in a throwaway fresh clone of the repo (so git log, diff, show and status work) with the sensitive files removed. Writes go to that copy. Unlike Codex, nothing at the OS level blocks writes outside the copy or network calls; the owner accepted that. Forge's destructive-command guard (deny.py PreToolUse) stays as it is. The clone is fresh, so no hook, diff driver or textconv from the user's .git/config runs. (owner, 6 Dec 2026)
   Decided: Reads and AGENTS.md: same as Codex. Antigravity may read files anywhere on the machine, and AGENTS.md and the other host files Codex would see stay in the copy and load as instructions. Accepted risk, same as Codex: a branch's AGENTS.md can steer the reviewer, and the reviewer can quote a secret it reads. (owner, 6 Dec 2026)
   Disposition: keep - fixed in the plan (Done-when 1 and 2, details, Risks): `copy_for_reading` becomes a fresh `git clone --no-local` with the sensitive files removed and the working-tree files overlaid; `.git`, AGENTS.md and the other host files stay; `deny.py` guard stays; the read profile drops only `command(*)` and keeps write_file, web and MCP denied; the "Shell commands are unavailable" prompt line is removed; the tool-refusal retry text is updated; `intake.start` explore, `forge ask` and cold reads reach the same code through `antigravity.read` and get the same access, and `test_1` covers explore.

3. Blocking: Unproven: item 1: the live Antigravity-vs-Codex comparison has no verification matrix, CI skip gate, or fallback when Antigravity cannot match Codex safely
   Raise: Plan gap
   `plans/FORGE-AGY-READONLY-1.md:16-17` makes Done-when 2 ("wherever Codex's read-only sandbox permits it, subject to documented security exceptions") and Done-when 4 ("each retained restriction") depend on Done-when 1's live comparison, but never names the exact read/command/write/hook cases to compare, the required `agy` version (`src/forge/antigravity.py:20` pins `1.5.12`), how the live test stays off CI (`tests/test_antigravity_live.py:15,54-58` skips without `FORGE_LIVE_AGY`, and this repo's test rules require `FORGE_LIVE_CODEX=1` for real Codex calls), or the stop/fallback rule if live Antigravity cannot keep shell writes, repo hooks, or auto-loaded `AGENTS.md` blocked.
   Case: normal use - a builder executing item 1 has no pass/fail matrix, no CI gating rule, and no rule for which restrictions to retain when live Antigravity differs from Codex.
   Gain 4, Work 2, Harm 3
   Disposition: cut - the live comparison Done-when item is removed. The proof is now behaviour tests with fake agy binaries that run the forge command (new `tests/test_antigravity_read_access.py`, plus the updated `tests/test_antigravity_review.py`, `tests/test_ask_command.py` and the Neon recovery tests). The existing `FORGE_LIVE_AGY`-gated live test in `tests/test_antigravity_live.py` stays as optional evidence and never runs in CI.

4. Blocking: Done-when 3 does not specify the CLI interface, session storage, `cwd` lifecycle, or error and non-Antigravity behavior for resuming an ask
   Raise: Plan gap
   `src/forge/ask.py:11-15` accepts only `question`, `--model`, and `--effort`, creates a random `item = f"ask-{uuid.uuid4().hex[:8]}"` per call (`src/forge/ask.py:56`), prints only the raw answer (`src/forge/ask.py:31-33`), and calls `antigravity.read(..., kind="explore")` (`src/forge/ask.py:80-81`), which runs in a deleted `TemporaryDirectory` (`src/forge/antigravity.py:294-296`) and neither reads nor saves a session ID (`src/forge/antigravity.py:292,306-307`). Meanwhile `src/forge/stops.py:375-376` strictly parses `ask.read_answer()` with `re.fullmatch(r"ANSWER:...\nSource:...")` and `tests/test_ask_command.py:171` asserts `stdout` equals the raw answer. The plan leaves unspecified how a caller initiates or selects a follow-up (flag name, printed ID vs. saved last conversation, per-repo vs. per-worktree scope), how the stable `cwd` required for `session/resume` is kept, how `NoSession` is handled, and how a follow-up request behaves when the target family is Codex or Claude.
   Case: normal use - a builder cannot implement or test `forge ask` follow-up resume without inventing a user-facing command interface and risking breaking `stops._answer` or existing `forge ask` callers.
   Gain 5, Work 2, Harm 3
   Decided: No follow-up asks and no ask resume. Done-when 3 is dropped entirely. Asks stay one turn each on both families. (owner, 6 Dec 2026)
   Disposition: cut - the resume item is removed, so no flag, session storage or Codex and Claude behaviour is added; `forge ask`, `stops._answer` and `tests/test_ask_command.py` keep their raw-answer output.

5. Blocking: The plan omits what new and existing repos get at init, adoption, and upgrade, and does not align guide and template updates
   Raise: Gate
   This repo's Review rules mark it P1 to omit what new clients get at init or adoption and what existing clients get on upgrade, or to change commands, options, or builder/coordinator behaviour without updating `src/forge/templates/skill.md` or `src/forge/templates/brief.md`. `plans/FORGE-AGY-READONLY-1.md` states no init/adoption/upgrade behaviour (including whether existing on-disk `read-profile` files in `antigravity.home(top)` refresh on upgrade) and omits updates to `src/forge/templates/skill.md:110`, `docs/commands.md:8`, and `src/forge/templates/brief.md:107-109` (which currently states `"On new and upgraded repos, Antigravity reviews and cold reads refuse shell commands."`, contradicting Done-when 2). Done-when 4 (`plans/FORGE-AGY-READONLY-1.md:19`) also says `"The guide lists what each family receives for each turn..."` without specifying whether that matrix lives in `docs/guide.md`, `src/forge/templates/skill.md`, or both, or where the owner sees each retained restriction, the failure it prevents, and its cost.
   Case: normal use - builders will either leave contradictory rules in `brief.md`/`skill.md`, add internal per-turn tables to every coordinator chat in `skill.md`, or fail the repo's init/upgrade and template-update P1 gates at close.
   Gain 4, Work 2, Harm 3
   Decided: The guide lists what each family is sent per turn (files copied, files dropped, the prompt plus Review rules suffix, the profile folder contents), in the same shape for Codex and Antigravity. Each restriction Forge still keeps on Antigravity names the failure it prevents and its cost. (owner, 6 Dec 2026)
   Disposition: keep - fixed in the plan: What changes for you says what a new repo (init or adoption) and an existing repo (upgrade, `forge sync`, and `profile()` rewriting the read-profile folder at the next read-only turn) each get. GUIDE names `src/forge/templates/brief.md` (lines 106-109 no longer say shell is refused), `src/forge/templates/skill.md` (one short pointer line beside the `forge ask` row), `docs/guide.md` (the per-turn list lives here) and `docs/commands.md` (checked; changed only if it says Antigravity cannot use shell or Git), with a test in `tests/test_antigravity_read_guide.py`.

6. Blocking: Trap: Windows shells and quoting: item 2 requires `grep`, `ls`, and read-only command filtering without defining Windows behavior
   Raise: Plan gap
   Forge tests and ships Antigravity on Windows (`src/forge/antigravity.py:80`, `tests/test_antigravity_guard.py:16`, `tests/test_antigravity_review.py:22`, `tests/test_ask_command.py:34`), where Antigravity runs hook commands through `cmd.exe` (`plans/FORGE-ANTIGRAVITY-1.md:89`) and `grep` and `ls` are not built-in `cmd.exe` commands. In addition, `src/forge/deny.py:107` tokenizes commands with `shlex.shlex(text, posix=True)`, which assumes POSIX quoting and treats `\` as an escape rather than a Windows path separator; extending it into a read-only shell filter without a Windows rule risks both rejecting valid Windows paths and missing `cmd.exe`/PowerShell write or redirection syntax.
   Case: normal use - Windows CI runs `@pytest.mark.platform` tests for Antigravity and `forge ask`, where POSIX-only `grep`/`ls` assumptions or POSIX-only command parsing will fail or leave gaps.
   Gain 4, Work 2, Harm 2
   Disposition: keep - fixed in the plan (Done-when 1 details, Windows): with a full shell there is no command filter to port. The shell is whatever agy runs on Windows, the `deny.py` guard behaves on Windows as it does today, and tests marked platform must keep passing. The plan adds one Windows step: removing the old copy handles the read-only Git object files.

## Round 2

7. Blocking: Keeping `.agents`, `.agent`, `_agents`, `_agent`, and `.gemini` in the throwaway clone lets untrusted branches execute Antigravity workspace hooks and MCP configs on session start
   Raise: Security
   `plans/FORGE-AGY-READONLY-1.md:42` deletes the drop of `.agents`, `.agent`, `_agents`, `_agent`, and `.gemini` on the ground that `"those stay in the copy, as they are visible files to Codex"`, and line 53 overlooks that `tests/test_antigravity_review.py:145,263` asserts `.agents` and `_agents` are absent. Unlike `AGENTS.md` (which the owner accepted as "same as Codex"), Codex ignores `.agents/` and refuses any untrusted project hook (`src/forge/codex_turn.py:196-208`). Antigravity loads workspace hooks, MCP servers, and plugins from `.agents/hooks.json`, `_agents/hooks.json`, and `.agents/mcp_config.json` (`plans/FORGE-ANTIGRAVITY-1.md:87`), and Forge itself ships `.agents/hooks.json` executing `.forge/hooks.sh` on `SessionStart` and `PreToolUse` in every repo (`src/forge/githooks.py:18-19,121-159`). Leaving those folders in the clone lets an untrusted branch that adds or edits `.agents/hooks.json`, `_agents/hooks.json`, `.agents/mcp_config.json`, or `.forge/hooks.sh` (`tests/test_antigravity_review.py:192-195`) execute arbitrary code automatically as soon as Antigravity opens the session, contradicting line 28 ("Forge keeps its existing block on the web and tool-server tools") and line 53 ("keep the checks that hooks and textconv do not run"). Keep `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, and `.git` as decided, and drop the Antigravity hook/MCP/plugin config paths (`.agents`, `.agent`, `_agents`, `_agent`, `.gemini`) unless the owner explicitly accepts untrusted workspace hooks running.
   Case: normal use - cold-reading or reviewing any branch that edits `.agents/hooks.json`, `_agents/hooks.json`, `.agents/mcp_config.json`, or `.forge/hooks.sh` runs untrusted branch code automatically on Antigravity session start.
   Gain 4, Work 1, Harm 4
   Disposition: keep - the plan now keeps dropping .agents, .agent, _agents, _agent and .gemini (Codex also refuses untrusted project hooks, so this matches the owner's same-as-Codex decision), and the access test proves a branch's .agents/hooks.json is absent and does not run

8. Advisory: `git clone -q --no-local --no-hardlinks` does not check out a detached `HEAD`, breaking Antigravity reviews that delete a file, touch a generated/binary file, or repair a conflict
   Raise: Functional
   `plans/FORGE-AGY-READONLY-1.md:42` replaces `copy_for_reading` with `git clone -q --no-local --no-hardlinks <source> <dest>`. On any code review where a branch deletes a file or changes a generated or binary file (such as a lockfile or image), `autoreview.hide_generated` (`src/forge/autoreview.py:77-98`, called at `src/forge/review.py:909-911`) creates a synthetic commit `snapshot` not referenced by any `refs/heads/*` branch and runs `git checkout -q -f --detach <snapshot>` in `tree`; conflict-repair reviews do the same at `src/forge/review.py:897-901`. When `review_engine` (`src/forge/review_process.py:157-162`) clones `tree`, `git clone` cannot map the detached `HEAD` to any branch ref, fails to check out `snapshot`, and leaves the copy without the reviewed commit checked out (and `forge ask` on a detached `HEAD` hits the same failure). `tests/test_antigravity_review.py:187-202` adds only small text files so `hide_generated` returns early and would pass while this path is broken. `clone_for_reading` needs to fetch and check out `source`'s `HEAD` commit explicitly when `source` is detached, with a test case covering a detached `HEAD` or deleted/generated file in review.
   Gain 4, Work 2, Harm 3

9. Advisory: Duplicate `test_1` rule label across `tests/test_antigravity_read_access.py` and `tests/test_antigravity_read_guide.py` fails `tests/test_rules.py::test_4_one_test_per_rule`
   Raise: Gate
   `plans/FORGE-AGY-READONLY-1.md:37` labels each new test file with the story key (`STORY = "FORGE-AGY-READONLY-1"`), lines 49–52 and 70 define `test_1`, `test_2`, and `test_3` in `tests/test_antigravity_read_access.py` (`ACCESS`, covering Done-when `1, 2`), and lines 64 and 71 define `test_1` in `tests/test_antigravity_read_guide.py` (`GUIDE`, covering Done-when `3`). `tests/test_rules.py:26-53` (`test_4_one_test_per_rule`) requires `(STORY, number)` to be unique across all test files of a story, so two `test_1_*` functions will fail the rule check. Name `GUIDE`'s test `test_3_*` for Done-when 3 and fold `ACCESS`'s third case into `test_1_*` or `test_2_*`.
   Gain 3, Work 1, Harm 2

10. Advisory: `_permission()` still rejects `execute` when ACP sends an `id-only` permission request without `toolCall.kind`
    Raise: Functional
    `src/forge/antigravity.py:408,561` notes that ACP `session/request_permission` can omit `toolCall.kind` and send only `toolCallId` (exercised by `tests/stubs/agy:123-132`), whereas `plans/FORGE-AGY-READONLY-1.md:45` allows `read`, `search`, `execute`, and `think` in `_permission()` (`src/forge/antigravity.py:340-342`) and rejects unknown kinds (`None`) without resolving `toolCallId` against the `kind` recorded from prior `tool_call` updates (`src/forge/antigravity.py:431-438`). If live `agy` sends an `id-only` permission request for `run_command` in read mode, `_permission()` will still answer `reject_once`.
    Gain 3, Work 1, Harm 2
