---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-12T18:04:31.359572+00:00
seconds: 61.266
read_hash: c7015a835555502691a48b4025c34d8540294525
round: 2
passed: yes
doc_seen: c7015a835555502691a48b4025c34d8540294525
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: a7ce045172f9d98feb5b7cb7258b78df260996a7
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

1. Blocking: Trap: Windows line endings and shells: item 5 — three-platform host-shell checks have no macOS or Windows test path in Scope and `sync.command` uses POSIX `sh -c` quoting
   Raise: Plan gap
   Done-when 5 and INSTALL's Tests cell require running both generated hook commands through the host shell on macOS, Linux, and Windows, but `.github/workflows/forge.yml:23,63,132,154,221` runs only on `ubuntu-24.04`, and `.github/workflows/forge-next.yml:7-14,56,73-74,91` (the only workflow with `macos-latest` and `windows-latest`) triggers only on pane/runner-view paths and runs only three unrelated tests; no workflow file is in INSTALL's Scope. In addition, `src/forge/githooks.py:168` generates `.agents/hooks.json` handlers with `sync.command(action)` (`src/forge/sync.py:93-100`), which emits single-quoted POSIX `sh -c '... && ... || exit 2' || exit 2`; `cmd.exe` does not treat single quotes as delimiters so `&&` and `||` split at the top level, `tests/test_antigravity_chat.py:74` only runs `["sh", "-c", command]`, and `src/forge/sync.py` is not in VERIFY's or INSTALL's Scope. Pin which Windows shell Antigravity uses for `.agents/hooks.json` (adding `src/forge/sync.py` to Scope if a Windows-safe command is needed) and either add the three-platform CI check to Scope or narrow Done-when 5 to the platforms CI executes.
   Case: normal use - INSTALL promises three-platform host-shell hook checks in Done-when 5, but CI runs only on Ubuntu, no workflow or `src/forge/sync.py` is in Scope, and `sync.command` uses POSIX `sh -c` single-quoted syntax.
   Gain 4, Work 2, Harm 3
   Disposition: keep The existing installed-forge matrix can check both commands in the observed shells without dropping platform support.

2. Blocking: Trap: `skill.md` 63,000-byte limit: item 5 — INSTALL edits `src/forge/templates/skill.md` with only 49 bytes of headroom left and omits the byte-limit test
   Raise: Plan gap
   `tests/test_prompt_template_byte_limits.py:7-14` fails CI if `src/forge/templates/skill.md` exceeds 63,000 bytes, and the file at HEAD is 62,951 bytes (49 bytes remaining). Done-when 5 asks the installed guides to explain how to present the unchanged plan, offer the question or approval line, check confirmation, refresh after a change, and fall back to the terminal, and puts `src/forge/templates/skill.md` in INSTALL's Scope without directing the detailed rules to `src/forge/templates/plan-reference.md:74-88` (which already holds host-specific approval rules and has no byte cap), keeping `skill.md` at or under 63,000 bytes, or adding `tests/test_prompt_template_byte_limits.py` to INSTALL's Tests cell.
   Case: normal use - Adding even one sentence about Antigravity chat approval to `src/forge/templates/skill.md` exceeds 63,000 bytes and fails `tests/test_prompt_template_byte_limits.py`.
   Gain 4, Work 1, Harm 2
   Disposition: keep A short reference fits the skill limit and keeps detailed instructions in one place. INSTALL checks the byte limit.

3. Blocking: Antigravity hook exit codes, refusal visibility, and stdout wrapping under `sync.command` are unspecified for items 2, 3, and 4
   Raise: Plan gap
   `src/forge/sync.py:93-100` wraps every hook command in `... && forge hook approval || exit 2' || exit 2`, so any non-zero exit from `forge hook approval` (such as `repo.refuse` exiting 1 in `src/forge/approval.py:185-187`) becomes blocking exit 2. By contrast, Codex's `_typed` (`src/forge/approval.py:241-270`) catches `repo.Refused`, writes `last_refusal(top)`, prints the reason, and returns 0 so a stale or malformed prompt does not block the turn, while `tests/test_antigravity_approval.py:48-56` (which VERIFY runs without editing) requires `returncode == 0` and empty stdout for an unverified `PreInvocation` payload. Also, `_save_approval` (`src/forge/approval.py:358,372`) and `_to_promoted` (`src/forge/approval.py:386,394`) print plain text directly to stdout, whereas Antigravity hooks return JSON (`src/forge/state/agychat.py:46-50`, `src/forge/deny.py:47-50`). Done-when 2–4 do not state whether Antigravity refusals exit 0 so `PreInvocation` never blocks turns or workers, what the owner sees in chat and whether `last_refusal(top)` updates on stale/wrong/malformed/missing-signoff/non-approval inputs (and stays untouched on later invocations), or that `_save_approval`/`_to_promoted` stdout must be captured into the hook response.
   Case: normal use - An owner types a stale code or taps a non-approval option, or a worker triggers `PreInvocation` under `sync.command`'s `|| exit 2` wrapper.
   Gain 4, Work 1, Harm 3
   Disposition: keep Handled events exit zero so refusals cannot block chat. The plan specifies JSON output, silence and refusal state for each outcome.

4. Blocking: Item 2 binds a tap question to the current plan digest without resolving the conflict with Forge's no-IDs-in-questions rule
   Raise: Plan gap
   Done-when 2 requires matching the recorded question call to "its current plan digest", and Done-when 4 requires rejecting an old tap after the owner-facing plan changes. Codex satisfies this because `request_user_input` has a hidden `id` field (`approve_plan_<64-char-digest>`, `src/forge/approval.py:452-458`) while keeping the visible question plain English. `src/forge/templates/adapters/AGENTS.md:34` ("Use no IDs, hashes or jargon in questions") and `src/forge/templates/skill.md:362` ("Use no IDs, paths or slugs in questions") forbid placing digests, codes, or keys in visible question text. The plan does not specify how Antigravity's question call binds to the current plan digest if the question tool has no hidden `id` field (for example, hashing the unchanged plan shown in the same conversation turn as `src/forge/approval.py:437` does for Claude, or explicitly allowing a short approval code in the approval question), leaving both VERIFY's matcher and INSTALL's `approval.guidance()` contract unsettled.
   Case: normal use - An owner approves a story plan by tap in Antigravity chat, or taps an old question after the plan changed, when the question tool has no hidden `id` field.
   Gain 4, Work 1, Harm 2
   Disposition: keep Hidden metadata or the plan recorded with the call binds the tap to a version while keeping the question readable.

5. Advisory: Item 2 does not specify how a non-approval choice records a touch when the coordinator runs on the default branch
   Raise: Plan gap
   Done-when 2 requires counting distinct answered questions "including an ordinary question and a non-approval choice", while Notes says to reuse the existing touch tracking. Today `src/forge/approval.py:182-190` skips `_touch()` when an approval question raises `REFUSALS["not_approved"]`, and `_touch()` (`src/forge/approval.py:476-496`) records touches only for `_item_here(top)` (returning nothing on the default branch, as `tests/test_next.py:34-39` tests). Because a coordinator chat normally runs in the main checkout on `main` while waiting stories live in separate `story/<KEY>` worktrees (`src/forge/approval.py:300-301`), the plan should state whether a non-approval tap on an approval question records its touch on the matched story worktree or only when `cwd` is inside an item worktree.
   Gain 3, Work 1, Harm 2

## Round 2

No findings.
