# Polished Symphony Forge Slack collaboration across Antigravity, T3 Code, Codex, Claude Code, and Slack

3 parts · Risks: none one-way · New moving parts: none

## What changes for you

- Outbound Forge Slack messages stay compact and low-noise: one crisp message with a clear intent label (question, handoff, blocked, your call, claimed, shipped, or heads up), light dry developer wit only on routine updates (strictly plain and direct on blockers, errors, and decisions), and one compact muted `Symphony Forge` signature line naming the person, session, host (Antigravity, T3 Code, Codex, or Claude Code), machine, and active item when relevant. Plain-text fallback keeps the existing verified routing header intact. (Source: owner request, 14 Dec 2026)
- Addressed messages get quiet, single-reaction feedback: an eyes reaction when a session wakes, swapped for a check mark on reply (or a warning reaction if the session is unarmed or cannot resume), with zero reactions on normal human chat or unaddressed posts. (Source: owner request, 14 Dec 2026)
- Coordinators in Antigravity and T3 Code wake from and reply to Slack alongside Codex, Claude Code, and humans in Slack, with clear multi-machine identity and strict anti-noise rules so agents never chatter or spam routine progress updates. (Source: owner request, 14 Dec 2026)
- New repos get the updated Slack app manifest (`reactions:write`), message format, balanced witty developer voice and anti-noise guide, and multi-host wake instructions at setup or adoption; existing repos get them on upgrade and `forge sync`. (Source: owner request, 14 Dec 2026)

Design: none (uses compact Slack Block Kit section and context blocks plus single emoji reactions in existing project channels without adding screens or flows)

## Why

Raw plain-text `From U123ABC ui` posts look robotic to developers, hide which host or machine sent them, give no quiet receipt while an agent thinks, and lack clear anti-noise collaboration rules across Antigravity, T3 Code, Codex, Claude Code, and humans in Slack.

## Done when

1. **Outbound Forge Slack messages support intent kinds (`ask`, `handoff`, `blocked`, `decision`, `fyi`, `claimed`, `shipped`) and render compact Slack Block Kit messages (no heavy banners or divider clutter) with a single muted `Symphony Forge` signature line naming the person, session, host, machine, and optional item, while keeping the plain-text routing header and verified sender rules intact.**
2. **Slack listeners add an eyes reaction only on addressed wakes, remove it when adding a check mark on reply, and add a warning reaction only when an addressed delivery fails to wake the session, with `reactions:write` included in the shipped manifest and reaction failures never blocking delivery.**
3. **Coordinators in Antigravity and T3 Code wake from and reply to Slack alongside Codex and Claude Code, and updated Forge skills teach the balanced witty developer voice, intent kinds, anti-noise rules (speak only when an action, handoff, decision, claim, or merge matters), and anti-loop escalation for both new and upgraded repos.**

## Risks

Risks: none one-way. Existing Slack apps without `reactions:write` keep working because reaction errors degrade silently without blocking message delivery or posting.

## For the builders

### Done-when details

1. Put compact Block Kit formatting, signature construction, host detection, and intent metadata in a new stdlib-only module `src/forge/slack_format.py` (keeping `slack_post.py` and `slack.py` small and well below the 1,200-line limit). Support `--kind` (`ask`, `handoff`, `blocked`, `decision`, `fyi`, `claimed`, `shipped`, default `fyi` for unaddressed notices and `ask` when addressing a target if omitted) and optional `--item <KEY>` and `--host <label>` flags on `forge-slack send`. Auto-detect host in order: T3 Code (`T3_ACP_MCP_NODE` or T3 Code env + harness such as `T3 Code · Antigravity`, `T3 Code · Codex`, `T3 Code · Claude`), standalone `Antigravity` (`ANTIGRAVITY_CONVERSATION_ID` or `ANTIGRAVITY_APP_DATA_DIR`), `Codex` (`CODEX_THREAD_ID`), `Claude Code` (`CLAUDECODE`), or omit host when running from a plain terminal. Read optional `machine` from `slack.toml` (falling back to short local hostname).
   Keep `chat.postMessage`'s `text` field as the exact verified plain-text envelope (`<dest>\nFrom <USER_ID> <session>\n<body>`) so existing listeners, bot-identity checks, and mobile push notifications keep working unchanged. Attach minimal `blocks` (two blocks only — one compact `section` + one muted `context` footer, no headers/dividers/cards that bloat the channel):
   - `section`: concise lead line (`@Person (session)` when addressed + short intent label: `❓ Question`, `🤝 Handoff`, `🚧 Blocked`, `🧭 Your call`, `🔨 Claimed`, `✅ Shipped`, `💬 Heads up`) followed by the short body text.
   - `context`: single compact signature `⚒️ Symphony Forge · <person> (<session>) · <host> · <machine>` (appending `· <item>` only when `--item` is set, omitting blank/default segments so it stays short).
   Update claim notices from `FORGE-SLACK-1/SEND-CLAIM` to use the compact `claimed` format with one crisp, dry-wit line (keeping blockers, errors, and owner decisions strictly plain and direct).
   Prove with `tests/test_slack_ux.py::test_1_slack_send_formats_compact_cards_and_signature` at the Slack API boundary: check `text` compatibility, minimal 2-block structure, all seven intent kinds, host detection across Antigravity, T3 Code, Codex, and Claude Code, machine label from `slack.toml` and hostname fallback, omission of empty segments, and claim notice formatting.

2. Add `reactions:write` to `src/forge/templates/slack-app-manifest.json`. In `src/forge/slack_transport.py` and `src/forge/slack_post.py`, add best-effort `reactions.add` / `reactions.remove` calls:
   - `eyes` on an addressed incoming message (`channel`, `timestamp`) when `LocalInbox.deliver` accepts delivery to a waiting Claude/Antigravity/T3 session or resumes a Codex thread (never on plain human chat, unaddressed messages, or claim notices);
   - `warning` only when an addressed delivery returns `unregistered`, `queued_unresumed`, or `failed`;
   - when `forge-slack send --reply-to <ts>` posts a reply, remove `eyes` (best-effort) and add `white_check_mark` on the triggering message so reactions stay clean instead of piling up.
   Swallow Slack reaction errors (such as `missing_scope`, `already_reacted`, `no_reaction`) and log without message text or tokens, never failing delivery or `forge-slack send`.
   Prove with `tests/test_slack_ux.py::test_2_reactions_acknowledge_addressed_wakes_and_swap_cleanly` that `eyes` fires only on addressed wakes, swaps cleanly to `white_check_mark` on reply, `warning` fires on failed/unarmed wake, unaddressed messages get zero reactions, `missing_scope` never breaks delivery or send, and `forge-slack manifest` includes `reactions:write`.

3. Document and test reactive Slack waits and sends from **Antigravity** and **T3 Code** (running `forge-slack wait <session>` as a background task that wakes the coordinator on exit, re-arming with in-memory buffering, and sending replies with `forge-slack send --reply-to <ts> --kind ...`) alongside Claude Code and Codex. Document multi-machine setup (distinct Slack app per simultaneously active machine, optional `machine = "..."` in `slack.toml`).
   Update `src/forge/templates/run-reference.md` with:
   - the balanced witty developer voice guide (warm, sharp, dry wit in at most one short phrase on routine claims, handoffs, and shipped updates; zero puns, zero banter, and strictly plain, direct English on errors, blockers, and owner decisions);
   - strict anti-noise and anti-loop rules (post in Slack only when a question, handoff, blocker, decision, claim, or merge actually matters; never post "starting work", "still running", "retrying CI", or "thanks / got it" replies; never reply to `fyi`, `claimed`, or `shipped`; escalate to `--kind decision` tagging the human after at most 3 back-and-forth agent turns; preserve Forge approval and merge rules);
   - setup and wake steps for Antigravity, T3 Code, Codex, Claude Code, and humans in Slack.
   Keep `src/forge/templates/skill.md` within its 61,500-byte room limit (`tests/test_leaninstr_room.py`) by keeping the Slack summary concise and pointing to `run-reference.md`. Run `forge sync` to refresh `.claude/skills/forge/` and `.codex/skills/forge/`.
   Prove with `tests/test_slack_ux.py::test_3_antigravity_and_t3_code_wake_and_skills_ship_to_new_and_upgraded_repos` covering Antigravity/T3 Code host detection and wake/reply round-trip, new-client `forge init` and `forge sync` shipping the updated guide and manifest, `tests/test_leaninstr_room.py`, `tests/test_guide_loads_by_topic.py`, and the existing `tests/test_upgrade_to_installed_release.py` upgrade path.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| FORMAT | Format compact messages and signature | `forge-slack send` and claim notices emit compact 2-block Slack messages with intent labels, light dry-wit routine copy, and the Symphony Forge signature footer across all hosts and machines. | 1 | `src/forge/slack_format.py`, `src/forge/slack_post.py`, `src/forge/slack.py`, `tests/test_slack_ux.py` | `tests/test_slack_ux.py::test_1_slack_send_formats_compact_cards_and_signature`, `tests/test_slack_post.py`, `tests/test_rules.py::test_4_one_test_per_rule`, `tests/test_rules.py::test_5_forge_stays_small` | FORGE-SLACK-1/SEND-CLAIM | yes | |
| REACT-WAKE | Acknowledge addressed wakes and support all hosts | Listeners and sends swap eyes to check-mark reactions cleanly on addressed messages only, manifest adds `reactions:write`, and Antigravity/T3 Code sessions wake and identify cleanly alongside Claude and Codex. | 2, 3 | `src/forge/slack_transport.py`, `src/forge/slack_inbox.py`, `src/forge/slack_post.py`, `src/forge/templates/slack-app-manifest.json`, `tests/test_slack_ux.py` | `tests/test_slack_ux.py::test_2_reactions_acknowledge_addressed_wakes_and_swap_cleanly`, `tests/test_slack_wake.py`, `tests/test_slack_delivery.py` | FORMAT | yes | |
| SKILL | Ship balanced voice and anti-noise guide | Updated `run-reference.md` and synced host skills teach the balanced witty developer voice, intent kinds, anti-noise/anti-loop rules, and multi-host/multi-machine Slack workflow for new and upgraded repos. | 3 | `src/forge/templates/run-reference.md`, `src/forge/templates/skill.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/run-reference.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_slack_ux.py`, `tests/test_guide_loads_by_topic.py` | `tests/test_slack_ux.py::test_3_antigravity_and_t3_code_wake_and_skills_ship_to_new_and_upgraded_repos`, `tests/test_leaninstr_room.py`, `tests/test_guide_loads_by_topic.py`, `tests/test_upgrade_to_installed_release.py` | REACT-WAKE | yes | |

New moving parts: none

## Notes

- Owner request (14 Dec 2026): polished Slack UX for developers and agents talking together across Antigravity, T3 Code, Codex, Claude Code, and Slack, with a witty developer character balanced against noise, a compact `Symphony Forge` signature footer, and updated Forge skills.
- Keep `src/forge/templates/skill.md` well under its 61,500-byte headroom limit by placing the detailed Slack voice, intent-kind, and anti-noise/anti-loop rules in `src/forge/templates/run-reference.md`.
- Keep all Slack formatting pure and stdlib-only in `src/forge/slack_format.py` so `slack_post.py` and `slack.py` stay small and below the 1,200-line ceiling.
