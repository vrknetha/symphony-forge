# Make Slack setup, threads, shared channels, status, and merge cards effortless

3 parts · Risks: none · New moving parts: none

## What changes for you

- A guided `forge-slack setup` command configures `~/.config/forge/slack.toml` with private `0600` permissions from your app and bot tokens, automatically discovers your workspace and bot IDs, checks channel access, and prints one line to share with teammates. (Source: owner's request to add Slack UX improvements to Forge v1.2.65, 15 Dec)
- You can map teammates' friendly names under `[people]` in `slack.toml` so `forge-slack send --to sakshi` (or `@sakshi` or `"sakshi ui:"`) addresses them without raw Slack user IDs, and Slack cards display readable names instead of raw user IDs when known. (Source: owner's request, 15 Dec)
- `forge-slack status` shows whether your local Slack listener is running, which projects and channels are connected, which coordinator sessions are armed or bound, and how many unread messages are queued. `forge-slack listen --background` and `forge-slack stop` run and stop the listener cleanly without keeping a separate terminal tab open. (Source: owner's request, 15 Dec)
- Related projects (such as two repositories coordinated in one team channel) can share a single Slack channel in `slack.toml` by giving each project a distinct `alias` and distinct session names, while single-project channels keep working without an alias. (Source: owner's request, 15 Dec)
- Replying in a Slack thread that a coordinator already joined wakes that coordinator automatically for up to 24 hours without re-tagging `@Name` on every message, while still respecting handoffs to another person and preventing bot reply loops. (Source: owner's request, 15 Dec)
- `forge-slack send --item <KEY/TASK>` automatically enriches cards with the item's pull request link when available, and on `shipped` updates lists newly unblocked parts from the story plan. (Source: owner's request, 15 Dec)
- New repositories receive the updated `forge-slack` commands and guides at setup and adoption; existing repositories receive them on upgrade and `forge sync`, keeping existing single-channel `slack.toml` files working unchanged. (Source: Forge upgrade rule)

## Why

Live multi-developer coordination across related projects (`ukti-2.0` and `mainline`) showed five concrete points of friction: manual 6-step Slack setup and wrong raw user-ID mentions, dropped thread replies when teammates answer naturally without re-tagging on every turn, refusal to map two related repos to one shared team channel, uncertainty about whether a laptop or VM listener is armed, and manually typing PR numbers and unblocked parts into every merge notice.

## Done when

1. **Guided setup writes a valid private Slack configuration with verified bot and channel checks, name-based addressing resolves configured teammate names while refusing unknown names, and readable names appear on Slack cards.**
2. **A status command reports listener health, connected projects, armed or bound sessions, and queued unread counts, and the listener can start in the background and stop cleanly.**
3. **Related projects can share one Slack channel using distinct aliases and session names without breaking single-project channels, and human replies inside active coordinator threads wake the participating coordinator automatically without re-tagging or creating bot loops.**
4. **Messages sent with an item key include its pull request link when available and list newly unblocked story parts on shipped updates.**
5. **New repositories receive the updated commands and guides at setup, and existing repositories receive them on upgrade while keeping existing Slack configurations working unchanged.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Add `src/forge/slack_setup.py` (keeping `src/forge/slack.py` concise and well under 1,200 lines) and wire `forge-slack setup` plus `[people]` name support:
   - `forge-slack setup`: accepts `--app-token`, `--bot-token`, `--user-id`, `--channel`, `--session` (repeatable, default `["main"]`), `--name` (optional `coordinator_name`), `--alias` (optional project `alias`), `--machine` (optional), and `--non-interactive` (refusing missing required values cleanly instead of blocking on stdin when non-interactive; prompting interactively otherwise).
     - Validates token prefixes (`xapp-`, `xoxb-`) and calls `auth.test` via `WebClient` to discover `team_id`, `bot_id`, and `bot_user_id` (refusing with a clear actionable error if `auth.test` fails; never printing tokens to stdout or stderr).
     - Verifies channel membership and history scope with `conversations.history(channel=..., limit=1)`, refusing `not_in_channel` with `/invite @<bot_name>` guidance and `missing_scope` with the exact missing scope.
     - Atomically creates or merges `~/.config/forge/slack.toml` (creating parent dir with `0700` and file with `0600`, preserving existing `[bots]`, `[people]`, and other `[projects]` entries) and registers the current main checkout path (`machine.main_checkout(Path.cwd())`) plus the owner's own `bot_id = user_id` under `[bots]`.
     - Prints one ready-to-share teammate snippet (`<BOT_ID> = "<USER_ID>"` and optional `[people]` entry) without leaking tokens.
   - Optional `[people]` table in `slack.toml` (`name = "U..."`, validated in `slack.config()` so every key is a non-empty single-token name without `:` or whitespace and every value matches `[UW][A-Za-z0-9]+`, refusing invalid entries loudly).
     - In `slack_post.py`, `send()` resolves `--to` values of the form `<name>`, `@<name>`, or `<name> <session>:` (case-insensitive against `[people]`) to `<@USER_ID>` or `<@USER_ID> <session>:` before envelope/block formatting; unknown names (that are neither `forge-all` nor `<@[UW]...>`) are refused loudly listing the configured names (or pointing to `[people]` in `slack.toml`).
     - In `slack_format.py` / `slack_post.py`, resolve the sender's display name from `[people]` (matching `data["user_id"]`) when building the Block Kit signature so readable names appear instead of raw `U...` IDs when configured, while keeping the wire-protocol `From <USER_ID> <session>` line unchanged for machine verification.
   - `forge-slack status`: connects to the local inbox socket with `{"action": "status"}` (in `slack_inbox.py`) and prints a clear JSON or human-readable summary (default human-readable, `--json` for machine output) showing listener running/stopped state (and PID when available), configured projects/channels, currently armed `wait` / `channel` / Codex-bound sessions, and per-session queued unread counts. When the listener is not running, reports stopped cleanly (exit 0 with `running: false` so diagnostics never crash).
   - Proved by subprocess and fixture tests in `tests/test_slack_ux2.py` covering `forge-slack setup` (success, `0600` permissions, token non-leakage, merge with existing `slack.toml`, `not_in_channel` refusal, `missing_scope` refusal), `[people]` validation and `--to sakshi` / `@sakshi` / `"sakshi ui:"` resolution + unknown-name refusal + readable card signature, and `forge-slack status` (both stopped and live listener with armed + queued sessions).

2. Support background listener management (`forge-slack listen --background` and `forge-slack stop`) in `CARDS-GUIDE` (keeping `SETUP-NAMES` focused and under ~400 lines):
   - `forge-slack listen --background`: checks whether the local inbox socket is already live (refusing cleanly if already running), spawns `forge-slack listen` detached with owner-only `0600` log file (`~/.config/forge/slack/listener.log`) and PID file (`~/.config/forge/slack/listener-<user_id>.pid`), waits briefly until the inbox socket accepts `action: "status"`, and prints the PID and log path.
   - `forge-slack stop`: reads the listener PID (verifying the process belongs to `forge-slack listen` / current user before signaling `SIGTERM`), waits briefly for clean socket shutdown, removes stale PID files, and reports cleanly whether a listener was stopped or was already stopped.
   - `forge-slack status` surfaces the PID when running.

3. Support shared-channel multi-project routing and active thread-follow replies in `THREADS-SHARED` (`slack.py`, `slack_inbox.py`, `slack_transport.py`, `slack_post.py`):
   - **Shared-channel multi-project config in `slack.py`:**
     - Add optional `alias` (non-empty single token without `:` or whitespace) on `[projects."<path>"]`.
     - Single-project channels require no `alias` and behave identically to today.
     - Multiple projects MAY share the same `channel` ID if and only if: (a) every project on that channel declares a distinct non-empty `alias`; (b) session names do not collide across projects on that channel (or are qualified via `alias`, with unambiguous routing verified by `slack.config()`); and (c) at most one project on that shared channel has `main = true` (default `true` on single-project channels; if multiple projects share a channel and more than one has `main = true`, `slack.config()` refuses loudly asking to set `main = false` on secondary projects).
     - Routing on a shared channel in `slack_transport.py`:
       - Bare `<@USER_ID>` (or `<@BOT_USER_ID>`) wakes only the single project on that channel with `main = true` (its first session); if all projects on the channel have `main = false`, bare mentions wake nobody.
       - `<@USER_ID> <alias>:` wakes that aliased project's first session; `<@USER_ID> <session>:` wakes that uniquely named session; `forge-all` wakes every configured session across projects on that channel (still skipping the sending session on the sender's own bot post).
       - `LocalInbox` keys sessions by `(channel, project_key, session)` or enforces distinct `(channel, session)` keys across shared-channel projects so `wait`/`bind`/`channel` for `ukti-2.0` never collides with `mainline` on the same channel. Require distinct session names across projects sharing a channel (simplest, zero-migration inbox key, checked loudly in `slack.config()`), and map `alias` → that project's first session in `slack_transport.py`!
   - **Active thread-follow in `slack_inbox.py`, `slack_transport.py`, and `slack_post.py`:**
     - `LocalInbox` maintains a bounded in-memory map (max 512 entries, 24-hour TTL via `time.monotonic()`) of `(channel, thread_ts) -> session` (updated when an addressed message is delivered to a session AND when `forge-slack send` notifies the local inbox via best-effort `{"action": "track_thread", "channel": ..., "thread_ts": ..., "session": ...}` after posting a reply or addressed thread root; if the listener isn't running, `send` still succeeds without error).
     - In `slack_transport.py`: when a **listed human** (never a bot!) posts a reply inside a thread (`message.get("thread_ts")` is set and `thread_ts != ts`) whose text does NOT begin with `HUMAN_ADDRESS` (`forge-all` or `<@...>`):
       - If the text starts with any `<@OTHER>` mention (explicitly addressing another person/bot), do NOT auto-wake.
       - Otherwise, look up `(channel, thread_ts)` in the active thread map; if found and within 24h TTL, wake that tracked session (setting `via: "thread_follow"` on the receipt) and apply the same `eyes` / `warning` reaction feedback.
       - Bot posts in threads NEVER trigger thread-follow (they still require explicit bot envelope addressing), preventing bot-to-bot loops.
   - Proved by tests in `tests/test_slack_ux2.py` covering shared-channel config validation (rejecting duplicate channels without distinct aliases, rejecting duplicate sessions across a shared channel, rejecting two `main = true` projects on one channel), routing `@user ukti:` vs `@user mainline:` vs bare `@user` vs `forge-all` across two projects in one channel, thread-follow waking on unaddressed human reply, ignoring reply addressed to another user, ignoring unaddressed bot reply in a tracked thread, and 24h TTL expiry.

4. Richer `--item` cards in `slack_post.py` / `slack_format.py` + background listener + guide sync in `CARDS-GUIDE`:
   - When `forge-slack send --item <ITEM>` runs from a repo checkout (`cwd`):
     - Best-effort resolve the item's PR number and URL from local Forge state (`.factory/stories/<KEY>/tasks/<TASK>.json` or `.factory/fixes/<slug>.json`, checking `pr` / `pr_url` if recorded) without making slow network calls or failing offline.
     - For story parts (`KEY/TASK`) when `kind == "shipped"`, parse `plans/<KEY>.md` (via existing `story.parse`) to find downstream tasks whose `After` list includes `TASK` and whose other `After` dependencies are already merged on the default branch (or list immediate dependents if default-branch check is unavailable), appending a compact line such as `PR #628 · Unblocks: GC06/RELEASE` (or `Unblocks: ...` if no PR URL is saved locally) inside the Block Kit section without duplicating text already in the message body.
   - Update `src/forge/templates/skill.md` (keeping total bytes strictly under 61,500 bytes by tightening the existing `Connect on Slack` row concisely), `src/forge/templates/run-reference.md` (documenting `forge-slack setup`, `forge-slack status`, `forge-slack listen --background` / `stop`, `[people]`, shared-channel `alias`, thread-follow, and `--item` PR/unblocks enrichment), and sync `.claude/skills/forge/*` and `.codex/skills/forge/*` via `forge sync`.
   - Extend `tests/test_guide_loads_by_topic.py` and `tests/test_upgrade_to_installed_release.py` to prove new and upgraded repos get the updated Slack commands and guides while preserving existing single-channel `slack.toml` behavior.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| SETUP-NAMES | Guided setup, names, and status | Add `slack_setup.py` (`forge-slack setup` with `auth.test` and channel checks), `[people]` name addressing and readable signatures, and `forge-slack status` (`action: "status"` in `slack_inbox.py`). | 1, 2 | `src/forge/slack_setup.py`, `src/forge/slack.py`, `src/forge/slack_format.py`, `src/forge/slack_post.py`, `src/forge/slack_inbox.py`, `tests/test_slack_ux2.py` | `tests/test_slack_ux2.py` | none | no | |
| THREADS-SHARED | Shared channels and thread-follow replies | Allow related projects to share one Slack channel via distinct `alias` and session names, and add 24h active thread-follow for unaddressed human replies with anti-loop guards. | 3 | `src/forge/slack.py`, `src/forge/slack_inbox.py`, `src/forge/slack_transport.py`, `src/forge/slack_post.py`, `tests/test_slack_ux2.py` | `tests/test_slack_ux2.py` | SETUP-NAMES | no | |
| CARDS-GUIDE | Enriched item cards, background listener, and guides | Enrich `--item` cards with local PR link and `shipped` unblocked parts, add `forge-slack listen --background` and `forge-slack stop`, and update `skill.md`, `run-reference.md`, synced host guides, and upgrade tests. | 2, 4, 5 | `src/forge/slack.py`, `src/forge/slack_setup.py`, `src/forge/slack_format.py`, `src/forge/slack_post.py`, `src/forge/templates/skill.md`, `src/forge/templates/run-reference.md`, `.claude/skills/forge/SKILL.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/SKILL.md`, `.codex/skills/forge/run-reference.md`, `tests/test_slack_ux2.py`, `tests/test_guide_loads_by_topic.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_slack_ux2.py`, `tests/test_guide_loads_by_topic.py`, `tests/test_upgrade_to_installed_release.py` | THREADS-SHARED | no | |

New moving parts: none

## Notes

- Keep `src/forge/templates/skill.md` strictly under the 61,500-byte limit (currently 61,353 bytes; replace verbose phrasing on the `Connect on Slack` row rather than adding bytes, and put all command/config details in `run-reference.md`).
- Never log or print `app_token` or `bot_token` anywhere in `setup`, `status`, or `listen --background` logs.
- Wait for `fix-slack-bot-mentions` to merge before starting `SETUP-NAMES` (or rebase cleanly onto `main`) so `<@bot_user_id>` mention routing and `bot_user_id` config stay integrated seamlessly.
- All new tests must run 100% offline with fake `WebClient` / fake Socket Mode clients (no live Slack network calls).
