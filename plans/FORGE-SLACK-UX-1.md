# Polished Symphony Forge Slack collaboration across Antigravity, T3 Code, Codex, Claude Code, and Slack

3 parts · Risks: none one-way · New moving parts: none

## What changes for you

- Outbound Forge Slack messages stay compact and low-noise: one crisp message with a clear intent label (question, handoff, blocked, your call, claimed, shipped, or heads up), light dry developer wit only on routine updates (strictly plain and direct on blockers, errors, and decisions), and one compact muted `Symphony Forge` signature line naming the person, session, host (Antigravity, T3 Code, Codex, or Claude Code), machine, and active item when relevant. Plain-text fallback keeps the existing verified routing header and intent tag intact so receiving coordinators know whether a reply is expected. (Source: owner request, 14 Dec 2026)
- Addressed messages get quiet, single-reaction feedback: an eyes reaction when a session wakes, swapped cleanly for a check mark on reply (or a warning reaction if all matched local sessions are unarmed or cannot resume), with zero reactions on normal human chat or unaddressed posts. (Source: owner request, 14 Dec 2026)
- Coordinators in Antigravity and T3 Code wake from and reply to Slack alongside Codex, Claude Code, and humans in Slack, with an optional per-project `main = false` setting for secondary machines so one person running two machines wakes only one main coordinator on a bare mention, plus strict anti-noise rules so agents never chatter or spam routine progress updates. (Source: owner request, 14 Dec 2026)
- New repos get the updated Slack app manifest (`reactions:write`), message format, balanced witty developer voice and anti-noise guide, and multi-host wake instructions at setup or adoption; existing repos get them on upgrade and `forge sync`, including how to add `reactions:write` and reinstall an existing Slack app. (Source: owner request, 14 Dec 2026)

Design: none (uses compact Slack Block Kit section and context blocks plus single emoji reactions in existing project channels without adding screens or flows)

## Why

Raw plain-text `From U123ABC ui` posts look robotic to developers, hide which host or machine sent them, give no quiet receipt while an agent thinks, lack an intent signal on received messages, and lack clear anti-noise and multi-machine rules across Antigravity, T3 Code, Codex, Claude Code, and humans in Slack.

## Done when

1. **Outbound Forge Slack messages support intent kinds (`ask`, `handoff`, `blocked`, `decision`, `fyi`, `claimed`, `shipped`) and render compact two-block Slack messages with a single muted `Symphony Forge` signature line naming the person, session, host, machine, and optional item, while carrying the intent kind in the verified plain-text envelope so receiving coordinators can distinguish informational updates from questions.**
2. **Slack listeners add one consistent reaction per bot per addressed message (eyes on delivery or buffered re-arm delivery, warning only when every matched local session fails or is unarmed), swap eyes or warning for a check mark on threaded replies to addressed wakes without reacting to ordinary human chat, include `reactions:write` in the shipped manifest, and route bare person mentions to one main machine when a developer runs two machines.**
3. **Coordinators in Antigravity and T3 Code connect, wake, and reply alongside Codex and Claude Code, and updated Forge skills teach the balanced witty developer voice, intent kinds, anti-noise and anti-loop rules, multi-machine setup, and existing-app reaction reinstall steps for both new and upgraded repos.**

## Risks

Risks: none one-way. Existing Slack apps without `reactions:write` keep working because reaction errors degrade silently without blocking message delivery or posting.

## For the builders

### Done-when details

1. Put compact Block Kit formatting, intent encoding/parsing, signature construction, and host detection in a new stdlib-only module `src/forge/slack_format.py` (keeping `slack_post.py` and `slack.py` small and well below the 1,200-line limit). Support `--kind` (`ask`, `handoff`, `blocked`, `decision`, `fyi`, `claimed`, `shipped`, default `fyi` for unaddressed notices and `ask` when addressing a target if omitted), `--thread <thread_ts>` (original parent thread timestamp for Slack `thread_ts`), `--ack-ts <message_ts>` (triggering message timestamp for reaction swap on addressed replies, distinct from `--thread` on nested replies), and optional `--item <KEY>` and `--host <label>` flags on `forge-slack send`. Auto-detect host in order: T3 Code (`T3_ACP_MCP_NODE` or `T3_CODE_*` combined with harness: `T3 Code · Antigravity`, `T3 Code · Codex`, `T3 Code · Claude`), standalone `Antigravity` (`ANTIGRAVITY_CONVERSATION_ID` or `ANTIGRAVITY_APP_DATA_DIR`), `Codex` (`CODEX_THREAD_ID`), `Claude Code` (`CLAUDECODE`), or omit host when running from a plain terminal. Read optional `machine` from `slack.toml` (falling back to short local hostname).
   Keep `chat.postMessage`'s `text` field as the verified plain-text envelope (`<dest>\nFrom <USER_ID> <session>\n[<kind>] <body>`) so existing listeners, bot-identity checks, and mobile push notifications keep working unchanged AND the receiving listener can parse `[<kind>]` reliably after sender verification. Attach minimal `blocks` (two blocks only — one compact `section` + one muted `context` footer, no heavy headers or dividers):
   - `section`: concise lead line (`@Person (session)` when addressed + short intent label: `❓ Question`, `🤝 Handoff`, `🚧 Blocked`, `🧭 Your call`, `🔨 Claimed`, `✅ Shipped`, `💬 Heads up`) followed by the short body text.
   - `context`: single compact signature `⚒️ Symphony Forge · <person> (<session>) · <host> · <machine>` (appending `· <item>` only when `--item` is set, omitting blank/default segments).
   Update claim notices from `FORGE-SLACK-1/SEND-CLAIM` to use the compact `claimed` format with one crisp, dry-wit line (keeping blockers, errors, and owner decisions strictly plain and direct).
   Prove with `tests/test_slack_ux.py::test_1_slack_send_formats_compact_cards_and_signature` at the Slack API boundary: check `text` compatibility with `[<kind>]` tag, minimal 2-block structure, all seven intent kinds, nested replies carrying distinct `--thread` and `--ack-ts` timestamps, host detection across Antigravity, T3 Code, Codex, and Claude Code, machine label from `slack.toml` and hostname fallback, omission of empty segments, and claim notice formatting.

2. Add `reactions:write` to `src/forge/templates/slack-app-manifest.json`.
   - **Verified `kind` in receipts:** In `src/forge/slack_transport.py`, after workspace/channel/bot/From verification, parse any leading `[<kind>]` token from the body via `slack_format.parse_kind` and expose `"kind"` in the delivered JSON receipt (defaulting to `"ask"` for untagged addressed messages so human messages without tags are treated as questions/requests, while `[fyi]`, `[claimed]`, and `[shipped]` arrive with their exact kind).
   - **One reaction per bot per addressed message:** In `src/forge/slack_transport.py`, evaluate all matched local sessions for a single incoming addressed event before reacting:
     - if at least one matched session delivers immediately (`delivered`) → add `eyes` once (do NOT also add `warning` if a sibling session on `forge-all` is unarmed);
     - if a message is buffered during re-arm (`buffered`/`overflow`), do not prematurely fail it; when `LocalInbox._handle` actually delivers the buffered message to the re-arming waiter, fire an inbox callback to add `eyes` on that message's `(channel, ts)`;
     - only if **every** matched local session returns `unregistered`, `queued_unresumed`, or `failed` → add `warning` once.
     - Plain human chat, wrong channels, unverified bots, and claim notices get **zero** reactions.
   - **Clean swap on reply & recovery without reacting to ordinary chat:** In `src/forge/slack_post.py`, when `forge-slack send` is called with `--ack-ts <ts>`, attempt `reactions.remove` for `eyes` and `warning` (best-effort) on `(channel, ack_ts)`. Add `white_check_mark` **only** if at least one of those removals succeeded (proving this bot previously reacted to an addressed wake or failed wake on that exact message; a threaded reply to an ordinary unaddressed human post where neither `eyes` nor `warning` existed adds **zero** reactions, and a recovered Codex thread cleanly removes `warning` before adding `white_check_mark`). Swallow Slack reaction errors (`missing_scope`, `already_reacted`, `no_reaction`, network errors) and log without message text or tokens, never blocking delivery or `forge-slack send`.
   - **Single main coordinator across multiple machines:** Support optional `main = false` (default `true`) per project table in `slack.toml`. When `main = false`, `slack_transport.py` ignores bare `<@USER_ID>` mentions and wakes only on explicit `<@USER_ID> <session>:` or `forge-all`, so a developer running a laptop (`main = true`) and a second machine (`main = false`, distinct named sessions such as `vm-main`) wakes exactly one main coordinator on a bare tag.
   - **Offline CI test doubles:** Update the test doubles in `tests/test_slack_wake.py` and `tests/test_slack_delivery.py` to stub the Slack WebClient (`reactions_add`, `reactions_remove`) so no existing test ever attempts real Slack network calls.
   Prove with `tests/test_slack_ux.py::test_2_reactions_intent_and_multi_machine_routing`:
   - `fyi` vs `ask` addressed messages produce distinct verified `receipt["kind"]` through `forge-slack wait`;
   - nested reply (`--thread <root_ts> --ack-ts <reply_ts>`) posts under `<root_ts>` while swapping `eyes` → `white_check_mark` on `<reply_ts>`;
   - threaded reply to an unaddressed human post adds zero reactions;
   - `forge-all` broadcast with one armed and one unarmed local session adds only `eyes` (no conflicting `warning`);
   - buffered re-arm delivery adds `eyes` on actual delivery, and a recovered queued Codex reply removes `warning` and adds `white_check_mark`;
   - two listeners for the same person (`main = true` laptop + `main = false` secondary machine) wake only the primary on bare `<@USER_ID>` and wake the secondary on `<@USER_ID> vm-main:`;
   - `missing_scope` never blocks delivery or send; `forge-slack manifest` includes `reactions:write`.

3. Document and verify multi-host collaboration across **Antigravity, T3 Code, Codex, Claude Code, and humans in Slack**:
   - **Host wake mechanics:** In Antigravity (standalone or inside T3 Code), coordinators run `forge-slack wait <session>` as an async/background command that prints the JSON receipt and exits, waking the turn reactively so the coordinator replies with `forge-slack send --thread <thread_ts> --ack-ts <ts> --kind ...` and re-arms `forge-slack wait <session>` (with in-memory buffering during re-arm). In T3 Code running Codex, coordinators use `forge-slack bind <session>` (auto-detected as `T3 Code · Codex`). Record a short live-wake check section in `docs/slack-pilot.md` alongside the existing two-laptop pilot check for interactive Antigravity and T3 Code wakeup without keyboard input, while CI proves the real `forge-slack wait` / `bind` / `send` commands, receipt parsing, and host detection end-to-end.
   - **Balanced witty developer voice & anti-noise rules in `src/forge/templates/run-reference.md`:**
     - **Voice:** warm, sharp, dry developer wit in at most one brief phrase on routine claims, handoffs, and shipped updates; zero puns, zero banter, and strictly plain direct English on errors, blockers, and owner decisions.
     - **Anti-noise:** post in Slack only when a question, handoff, blocker, decision, claim, or merge actually matters; never post "starting work", "still running", "retrying CI", or "thanks / got it" messages.
     - **Anti-loop:** never reply to receipts with `kind` in (`fyi`, `claimed`, `shipped`); cap back-and-forth agent exchanges at 3 turns before escalating to `--kind decision` tagging the human owner; preserve Forge approval and merge gates.
     - **Upgrading existing Slack apps:** document that existing Slack apps must add the `reactions:write` bot token scope in Slack app settings and **reinstall the app to the workspace**, noting that Slack messaging keeps working without reactions until reinstall.
     - **Multi-machine setup:** document `machine = "..."` and `main = false` on secondary machines with distinct session names.
   - Keep `src/forge/templates/skill.md` within its 61,500-byte room limit (`tests/test_leaninstr_room.py`) by keeping the Slack pointer concise and placing the detailed rules in `run-reference.md`. Run `forge sync` to refresh `.claude/skills/forge/` and `.codex/skills/forge/`.
   - Extend `tests/test_upgrade_to_installed_release.py` to assert the upgraded repo receives `reactions:write` in the manifest and the updated host, voice, anti-noise, and reinstall guidance in `run-reference.md`.
   Prove with `tests/test_slack_ux.py::test_3_all_hosts_round_trip_and_new_client_skill_delivery` (Antigravity, T3 Code, Codex, and Claude Code host detection + wait/send round-trip, new-client `forge init`/`forge sync` shipping the updated guide and manifest, `tests/test_leaninstr_room.py`, `tests/test_guide_loads_by_topic.py`, and `tests/test_upgrade_to_installed_release.py`).

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| FORMAT | Format compact messages and signature | `forge-slack send` and claim notices emit compact 2-block Slack messages with intent labels, `[<kind>]` plain-text tags, distinct `--thread`/`--ack-ts` flags, light dry-wit routine copy, and the Symphony Forge signature footer across Antigravity, T3 Code, Codex, and Claude Code. | 1 | `src/forge/slack_format.py`, `src/forge/slack_post.py`, `src/forge/slack.py`, `tests/test_slack_ux.py` | `tests/test_slack_ux.py::test_1_slack_send_formats_compact_cards_and_signature`, `tests/test_slack_post.py`, `tests/test_rules.py::test_4_one_test_per_rule`, `tests/test_rules.py::test_5_forge_stays_small` | FORGE-SLACK-1/SEND-CLAIM | yes | |
| REACT-ROUTE | Reactions, verified intent, and multi-machine routing | Listeners parse verified `receipt["kind"]`, apply one consistent reaction per bot per addressed message (including buffered delivery and recovery swap without reacting to ordinary chat), route bare mentions to one `main` machine, add `reactions:write` to the manifest, and keep existing Slack tests offline. | 2 | `src/forge/slack_transport.py`, `src/forge/slack_inbox.py`, `src/forge/slack_post.py`, `src/forge/templates/slack-app-manifest.json`, `tests/test_slack_ux.py`, `tests/test_slack_wake.py`, `tests/test_slack_delivery.py` | `tests/test_slack_ux.py::test_2_reactions_intent_and_multi_machine_routing`, `tests/test_slack_wake.py`, `tests/test_slack_delivery.py` | FORMAT | yes | |
| SKILL | Ship multi-host wake, voice, and anti-noise guide | Updated `run-reference.md`, `docs/slack-pilot.md`, and synced host skills teach Antigravity, T3 Code, Codex, and Claude Code wake/reply, balanced witty developer voice, anti-noise/anti-loop rules, multi-machine setup, and existing-app reaction reinstall for new and upgraded repos. | 3 | `src/forge/templates/run-reference.md`, `src/forge/templates/skill.md`, `docs/slack-pilot.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/run-reference.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_slack_ux.py`, `tests/test_guide_loads_by_topic.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_slack_ux.py::test_3_all_hosts_round_trip_and_new_client_skill_delivery`, `tests/test_leaninstr_room.py`, `tests/test_guide_loads_by_topic.py`, `tests/test_upgrade_to_installed_release.py` | REACT-ROUTE | yes | |

New moving parts: none

## Notes

- Owner request (14 Dec 2026): polished Slack UX for developers and agents talking together across Antigravity, T3 Code, Codex, Claude Code, and Slack, with a witty developer character balanced against noise, a compact `Symphony Forge` signature footer, and updated Forge skills.
- Keep `src/forge/templates/skill.md` well under its 61,500-byte headroom limit by placing the detailed Slack voice, intent-kind, and anti-noise/anti-loop rules in `src/forge/templates/run-reference.md`.
- Keep all Slack formatting pure and stdlib-only in `src/forge/slack_format.py` so `slack_post.py` and `slack.py` stay small and below the 1,200-line ceiling.
- Live interactive host-wake verification (Antigravity and T3 Code waking an idle session without keyboard input) lives in `docs/slack-pilot.md` alongside `FORGE-SLACK-1`'s live two-laptop pilot check.
