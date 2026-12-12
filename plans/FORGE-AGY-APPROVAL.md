# Approve story plans in Antigravity chat

2 parts · Risks: none · New moving parts: none

## What changes for you

- Owners can approve the displayed story plan with one tap or by typing the approval line in Antigravity chat and seeing a confirmation.
- Forge shows both chat options in its approval guidance and keeps terminal approval available.

Design: none (owners use the existing plan, chat question, approval line and confirmation)

## Why

Forge cannot verify Antigravity chat approvals today, so it sends owners to a terminal to approve a story plan.

## Done when

1. **Verify in a live Antigravity session that both approval hooks can read the matching human action in the transcript recorded by Antigravity.**
2. **A tap approves only the current plan after Forge matches the recorded answer to the conversation and question call. Each answered question counts as one owner touch.**
3. **A typed approval records the current plan only after Forge verifies the first invocation and an explicit user message with the matching story key and six-character code. The chat then confirms approval.**
4. **Worker attempts, replayed events, and stale plans record no approval. Owners can still approve from their own terminal.**
5. **Setup, adoption, and upgrade install working hooks on macOS, Linux, and Windows, and the Forge guides explain both chat options and the terminal fallback.**

## Risks

Risks: none

## For the builders

### Done-when details

1. In a live interactive Antigravity chat, use disposable stories and harmless answers. At the question result hook and at PreInvocation, read the host's own transcript while each hook runs. Record the version, event names, timing, response format for each hook, how to locate the conversation and how to distinguish a human action from an automated one. Compare a repeat invocation and a worker run. Keep only redacted examples and observations in review evidence. The conversation marker also occurs in headless runs. Neither that marker, hook input alone nor a transcript available only later proves the action. If either action cannot be verified in time, report the missing evidence and stop before enabling chat approval. Terminal approval alone does not satisfy this story.
2. Exercise the observed question event through `forge hook approval`. Match the conversation and question call to the recorded question, its current plan digest and the owner's explicit approval choice. Use a hidden question field for the full approval digest if the transcript preserves it. Otherwise compute it from the single unchanged owner-facing plan shown immediately before that call in the same recorded turn. Stop if neither binding is verifiable. Keep keys, codes and hashes out of the visible question. Reject ambiguous matches and answers from another call, conversation or plan. Check the reported touch count for distinct answered questions, including an ordinary question and a non-approval choice. Count either choice once on the matched story checkout even from the default branch. Count ordinary answers only on the current work item. Never count approval again when saving. Blank, cancelled and repeated results add nothing.
3. On the first invocation of a submission only, match the hook to the corresponding explicit user message in that conversation. Require the complete printed `approve KEY CODE` line with the waiting story's key and six-character code. Reject quoted examples, injected prompts, previous messages, later invocations and mismatches. Use the existing eligibility, replay and save checks for both routes. Demonstrate both successes in live chat, including visible confirmation only after the story records approval. Check with `forge next` that the approved story leaves the waiting list.
   For native Antigravity events, test exit 0 for success, refusal and ignored input. Capture save and promotion output in the verified hook JSON response. Confirm only the recorded outcome and clear `last_refusal` on success. For a verified approval attempt with a stale plan, wrong key or code, malformed line or missing sign-off, save the reason in `last_refusal` and show it with the next step in chat via JSON. Never emit raw text. A non-approval choice, ordinary input, worker or runner, unverifiable event, replay or later invocation produces no output and leaves the refusal unchanged.
4. Run the installed commands against pending stories. Try worker and runner input, a missing or unreadable transcript, a repeated event from another checkout and an old answer or line after the owner-facing plan changes. Verify no new approval, success message or duplicate touch. Keep the existing rejection of Antigravity input masquerading as Claude or Codex. Confirm `forge story approve` still refuses inside chat and succeeds with owner confirmation in a separate terminal.
5. Record the shell and arguments Antigravity actually uses on each platform from live hook launches, including Windows. In the existing installed-forge matrix, run both generated commands with those shells and observed inputs on macOS, Linux and Windows. Include Windows line endings and check exit status, JSON or silence and approval state. Trigger the matrix on changes to the approval handlers, hook generation and associated tests. If the wrapper fails, fix Antigravity quoting in `sync.command` without changing other hosts or masking launch failures. Check fresh init, adoption with client hooks, upgrade and a second sync. Each handler appears once, existing startup, command checks and client entries survive, and repeat sync leaves the files unchanged. In Antigravity, `forge next` and the installed guides must explain how to present the unchanged plan, offer the plain question with the binding verified in step 2 or exact approval line, check confirmation and use the owner's terminal if verification fails. Refresh the plan and code after a change. Preserve Claude and Codex guidance.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| VERIFY | Approve from a verified chat action | The live transcript proves both actions. A tap counts once. A matching typed line approves and confirms the current plan. | 1, 2, 3 | `src/forge/agy_approval.py`, `src/forge/approval.py`, `tests/test_agy_chat_approval.py` | Live check in 1–3 with temporary workspace hooks, `tests/test_agy_chat_approval.py` for matching, touches, exit codes, refusal state and JSON confirmation, `tests/test_antigravity_approval.py`, `tests/test_approval.py`, `tests/test_codex_typed_approval.py` | | yes | |
| INSTALL | Offer verified approval in every client | Installed hooks reject unverified or outdated actions. Owners see both chat choices and can still approve in their terminal. | 4, 5 | `.github/workflows/forge-next.yml`, `src/forge/sync.py` (if needed), `src/forge/githooks.py`, `src/forge/approval.py`, `src/forge/templates/skill.md`, `src/forge/templates/plan-reference.md`, `.agents/hooks.json`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/plan-reference.md`, `.codex/skills/forge/plan-reference.md`, `tests/test_antigravity_approval.py`, `tests/test_antigravity_chat.py`, `tests/test_agy_chat_approval.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_agy_chat_approval.py` for installed refusals and terminal fallback, `tests/test_antigravity_approval.py` for guidance and host isolation, `tests/test_antigravity_chat.py` for init, adoption and sync, `tests/test_upgrade_to_installed_release.py`, `tests/test_upgrade_synced.py`, `tests/test_prompt_template_byte_limits.py`, three-platform command checks in `tests/test_agy_chat_approval.py` per 5 | VERIFY | yes | |

New moving parts: none

## Notes

- VERIFY owns the Antigravity event reader and dispatch in the existing approval command. Pin the observed event identities, question format and response with a command test before INSTALL consumes them. Reuse the current approval markers and touch tracking. No transcript archive, new command or separate approval store.
- INSTALL owns only the guidance change in `approval.py`. Keep terminal-only guidance until the hooks ship. Replace the obsolete terminal-only expectation in the earlier Antigravity test while retaining its unverified-input checks. Reuse story setup and redacted examples across both parts. Extend the single installed-release upgrade test for upgrade delivery only.
- VERIFY goes first with no listed external overlap. Before INSTALL, reconcile `githooks.py` with FORGE-COMPANIONS-1/CHECKS and `plan-reference.md` with FORGE-LEANINSTR-1/RULES. Keep their edits. INSTALL alone updates the shared coordinator guide and refreshes tracked copies through sync. No changes to the CLI, next-step report or global test fixtures are needed.
- Estimate two hand-edited production files for VERIFY and five for INSTALL (six if quoting changes), counting the workflow and excluding synced copies. Target about 400 and 300 changed lines respectively, with about 190 and 140 new test lines. Run the rule-label and module-size checks each round.

### Choices made while answering notes

- Extend the existing three-platform job because a Linux shell cannot prove that Windows parses the installed commands correctly. Confirm the host shell before changing quoting.
- Shorten the approval guidance in `skill.md` to point to `plan-reference.md`. Put the full Antigravity instructions there because the skill has only 49 bytes left under its 63,000-byte limit.
- Return zero for handled events so a refusal cannot block a turn. Use the host response for confirmation and actionable refusals so plain command output cannot break JSON. Preserve the last reason on skipped events and deliberate declines so unrelated turns cannot overwrite it.
- Prefer hidden metadata, then the plan shown with the call, because a tap must identify the reviewed version without putting identifiers in the question.
- Attribute both approval choices to the matched story because the default checkout has no work item of its own.
