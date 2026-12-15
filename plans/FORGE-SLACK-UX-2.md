# Make Slack setup, threads, shared channels, status, and merge cards effortless

5 parts · Risks: none one-way · New moving parts: one optional managed background listener process

## What changes for you

- A guided `forge-slack setup` command configures `~/.config/forge/slack.toml` with private `0600` permissions using hidden interactive prompts (or protected environment/stdin input for automation—never command-line token arguments), automatically discovers your workspace and bot IDs, refuses mismatched workspaces or invalid merged configs without touching a working file, verifies channel access, and prints one token-free line to share with teammates. (Source: owner's request to add Slack UX improvements to Forge v1.2.65, 15 Dec)
- You can map teammates' friendly names under `[people]` in `slack.toml` so `forge-slack send --to sakshi` (or `@sakshi` or `"sakshi ui:"`) addresses them without raw Slack user IDs, and Slack cards display readable names instead of raw user IDs when known. (Source: owner's request, 15 Dec)
- `forge-slack status` shows whether your local Slack listener is running, connected to Slack, which projects and channels are configured, which coordinator sessions are armed or bound, and how many unread messages are queued. `forge-slack listen --background` and `forge-slack stop` start (waiting until Slack connects) and cleanly stop the listener without keeping a separate terminal tab open. (Source: owner's request, 15 Dec)
- Related projects (such as two repositories coordinated in one team channel) can share a single Slack channel in `slack.toml` by giving each project a distinct `alias` and distinct non-overlapping routing tokens across aliases and session names, while single-project channels keep working without an alias. (Source: owner's request, 15 Dec)
- Replying in a Slack thread that one local coordinator joined wakes that coordinator automatically for up to 24 hours without re-tagging `@Name` on every message. Explicit handoffs to another person clear the old thread subscription, broadcasts wait for a single explicit destination before following, and bot posts never trigger thread-follow loops. (Source: owner's request, 15 Dec)
- `forge-slack send --item <KEY/TASK>` automatically enriches cards with the item's published pull request link when recorded locally, and on `shipped` updates lists only verified newly unblocked parts whose remaining prerequisites are already merged. (Source: owner's request, 15 Dec)
- New repositories receive the updated `forge-slack` commands and guides at setup and adoption; existing repositories receive them on upgrade and `forge sync`, keeping existing single-channel `slack.toml` files working unchanged. (Source: Forge upgrade rule)

Design: none (CLI commands, compact Slack Block Kit card lines, and channel routing in existing Slack channels without adding app screens or UI flows)

## Why

Live multi-developer coordination across related projects (`ukti-2.0` and `mainline`) showed five concrete points of friction: manual 6-step Slack setup and wrong raw user-ID mentions, dropped thread replies when teammates answer naturally without re-tagging on every turn, refusal to map two related repos to one shared team channel, uncertainty about whether a laptop or VM listener is armed, and manually typing PR numbers and unblocked parts into every merge notice.

## Done when

1. **Guided setup writes a valid private Slack configuration without exposing tokens in process arguments, verifies bot and channel access, refuses workspace mismatches or broken merges without overwriting a working file, resolves configured teammate names while refusing unknown names, and shows readable names on Slack cards.**
2. **A status command reports listener health, Slack connection state, connected projects, armed or bound sessions, and queued unread counts, and the listener starts cleanly in the background only after Slack connects and shuts down cleanly for restart.**
3. **Related projects can share one Slack channel using unambiguous aliases and session names without breaking single-project channels.**
4. **Human replies inside an active single-coordinator thread wake that coordinator automatically for up to 24 hours without re-tagging, clear the subscription on explicit handoffs, stay silent on ambiguous broadcast threads until one destination is named, and never auto-wake from bot messages.**
5. **Messages sent with an item key include its published pull request link from Forge's real local records when available and list only verified newly unblocked story parts on shipped updates; new repositories get all commands and guides at setup and existing repositories get them on upgrade while keeping existing configurations working unchanged.**

## Risks

Risks: none one-way. Existing single-channel `slack.toml` files and foreground `forge-slack listen` keep working unchanged; setup validates the complete merged configuration before replacing the existing file.

## For the builders

### Done-when details

1. **`SETUP-NAMES`** (`src/forge/slack_setup.py`, `src/forge/slack.py`, `src/forge/slack_format.py`, `src/forge/slack_post.py`, `src/forge/templates/skill.md`, `src/forge/templates/run-reference.md`, synced `.claude/` and `.codex/` copies, `tests/test_slack_ux2.py`):
   - **Credential-safe `forge-slack setup`:** NEVER accept `app_token` or `bot_token` as CLI flags (avoiding CWE-214 process-argument exposure).
     - Interactive mode (default): prompts for `app_token` and `bot_token` using `getpass.getpass()` (hidden input), plus `user_id`, `channel`, optional `session` names, `name`, `alias`, and `--secondary` (`main = false`).
     - Automation (`--non-interactive`): reads tokens ONLY from protected environment variables (`FORGE_SLACK_APP_TOKEN`, `FORGE_SLACK_BOT_TOKEN`) or `--tokens-stdin` (JSON object `{"app_token": ..., "bot_token": ...}` on stdin); accepts non-secret flags `--user-id`, `--channel`, `--session` (repeatable, default `["main"]`), `--name`, `--alias`, `--machine`, `--secondary` (`main = false`). Refuses missing required fields cleanly without hanging on stdin.
   - **Verification and atomic safe merge:**
     - Validates token prefixes (`xapp-`, `xoxb-`) and calls `auth.test` via `WebClient` to discover `team_id`, `bot_id`, and `bot_user_id` (refusing cleanly if `auth.test` fails; never printing tokens to stdout/stderr).
     - When `~/.config/forge/slack.toml` already exists: verifies the existing `team_id` matches the discovered `team_id` — if they differ, **refuses loudly before writing** and leaves the existing file untouched so two workspaces' credentials, `[bots]`, and `[projects]` are never mixed.
     - Verifies channel access with `conversations.history(channel=..., limit=1)`, refusing `not_in_channel` with `/invite @<bot_name>` guidance and `missing_scope` with the exact missing scope.
     - Builds the merged candidate config (preserving existing `[bots]`, `[people]`, and other `[projects]`, registering `machine.main_checkout(Path.cwd())`, adding `bot_id = user_id` under `[bots]`, and setting `main = false` when `--secondary` is given), validates the ENTIRE merged candidate via `slack.config()` **before writing**, and only then writes atomically (`0700` dir, `0600` temp file + `os.replace`). On any validation refusal, leaves the original `slack.toml` intact.
     - Prints one token-free teammate share snippet (`<BOT_ID> = "<USER_ID>"` and optional `[people]` line).
   - **`[people]` name addressing & readable signatures:**
     - Validate optional `[people]` in `slack.config()` (keys: non-empty single tokens without `:` or whitespace; values: `[UW][A-Za-z0-9]+`).
     - In `slack_post.py`, resolve `--to` values of the form `<name>`, `@<name>`, or `<name> <session>:` (case-insensitive against `[people]`) to `<@USER_ID>` / `<@USER_ID> <session>:`; refuse unknown names loudly naming the configured `[people]` entries (keeping `<@[UW]...>` and `forge-all` working unchanged).
     - In `slack_format.py` / `slack_post.py`, look up the sender's human name in `[people]` (matching `data["user_id"]`) for the visible Block Kit signature instead of raw `U...`, while keeping the wire-protocol `From <USER_ID> <session>` line unchanged.
   - Update `src/forge/templates/skill.md` (strictly `< 61,500` bytes) and `src/forge/templates/run-reference.md` + synced `.claude/` and `.codex/` copies in the same task.
   - Proved by `tests/test_slack_ux2.py`: setup with protected env / `--tokens-stdin` verifying neither token appears in process argv or output, `0600` permissions, workspace mismatch refusal leaving existing file untouched, invalid merged config refusal leaving existing file untouched, `not_in_channel` and `missing_scope` refusals, `[people]` validation + `--to sakshi` / `@sakshi` / `"sakshi ui:"` resolution + unknown-name refusal + readable signature.

2. **`LIFECYCLE`** (`src/forge/slack.py`, `src/forge/slack_inbox.py`, `src/forge/slack_transport.py`, `src/forge/templates/skill.md`, `src/forge/templates/run-reference.md`, synced host copies, `tests/test_slack_ux2.py`, `After: SETUP-NAMES`):
   - **`forge-slack status` (`action: "status"` in `slack_inbox.py`):**
     - Local inbox tracks `connected: bool` (starts `False`, becomes `True` ONLY after `SocketModeClient.connect()` succeeds in `slack_transport.py`!) and listener `pid: int`.
     - `forge-slack status` (plain human summary by default, `--json` for machine output) queries `action: "status"` and reports `running`, `connected`, `pid`, configured `projects` / channels, armed `wait` / `channel` / Codex-bound sessions, and per-session `queued` unread counts. When stopped, reports `running: false` cleanly with exit 0.
   - **`forge-slack listen --background` and `forge-slack stop`:**
     - `forge-slack listen --background`: refuses if a live listener already owns the inbox lock/socket; launches `forge-slack listen` detached with owner-only `0600` log file (`~/.config/forge/slack/listener.log`) and PID file (`~/.config/forge/slack/listener-<user_id>.pid`, `0600`); waits until `action: "status"` reports `connected: true` OR the child exits / times out. If Slack rejects tokens or the connection fails, exits non-zero with a clear startup error (pointing to the sanitized log) instead of reporting success!
     - `slack_transport.py`: install a clean `SIGTERM` handler (matching `SIGINT` behavior) so `SIGTERM` triggers the `finally` cleanup (closing Socket Mode, removing the inbox socket and PID file cleanly).
     - `forge-slack stop`: verifies the PID in `listener-<user_id>.pid` belongs to the current user's `forge-slack listen` process before sending `SIGTERM`, waits for clean exit and socket/PID removal, cleans stale PID files safely, and reports stopped vs already stopped.
   - Update `skill.md`, `run-reference.md`, and synced host copies in the same task.
   - Proved by an offline subprocess lifecycle test in `tests/test_slack_ux2.py` covering: failed Slack connect reporting non-zero startup failure (never false success), successful background start + `forge-slack status --json` showing `running: true, connected: true, pid`, duplicate background start refusal, `forge-slack stop` cleaning socket and PID file cleanly, and clean restart.

3. **`SHARED-CHANNEL`** (`src/forge/slack.py`, `src/forge/slack_setup.py`, `src/forge/slack_transport.py`, `src/forge/templates/skill.md`, `src/forge/templates/run-reference.md`, synced host copies, `tests/test_slack_ux2.py`, `After: LIFECYCLE`):
   - **Unambiguous shared-channel config in `slack.py`:**
     - Optional `alias` on `[projects."<path>"]` (non-empty single token without `:` or whitespace).
     - Single-project channels need no `alias` and behave identically to today.
     - Multiple projects may share a `channel` ID if and only if:
       1. Every project on that channel declares a distinct non-empty `alias`.
       2. Every routing token across the channel — the union of ALL project `alias` values AND ALL project `sessions` names on that channel (except a project's own `alias` matching its own first session name) — resolves to **exactly one** `(project, session)`. If project A has `alias = "ui"` and project B has session `"ui"`, or two projects both have session `"main"`, `slack.config()` refuses loudly!
       3. At most one project on a shared channel has `main = true`; if more than one has `main = true`, `slack.config()` refuses loudly asking to set `main = false` on secondary projects.
     - Update `forge-slack setup` so adding a second repo on an existing channel guides/validates distinct `--alias`, distinct `--session`, and `--secondary` (`main = false`), keeping the existing `slack.toml` untouched on any collision.
   - **Shared-channel routing in `slack_transport.py`:**
     - Bare `<@USER_ID>` (or `<@BOT_USER_ID>`) wakes only the single `main = true` project's first session on that channel (or nobody if all projects have `main = false`).
     - `<@USER_ID> <token>:` resolves `<token>` through the channel's unambiguous `token -> session` map (matching either an `alias` → that project's first session, or a unique session name).
     - `forge-all` wakes every configured session across all projects on that channel (still skipping the sender's own session on bot posts).
   - Update `skill.md`, `run-reference.md`, and synced host copies in the same task.
   - Proved by tests in `tests/test_slack_ux2.py` covering every collision refusal (missing alias, duplicate session, alias colliding with another project's session, two `main = true` projects on one channel), second-repo `setup` merge + refusal preserving the original file, and routing `@user ukti:`, `@user mainline:`, bare `@user`, and `forge-all` across two projects in one channel.

4. **`THREAD-FOLLOW`** (`src/forge/slack_inbox.py`, `src/forge/slack_transport.py`, `src/forge/slack_post.py`, `src/forge/templates/skill.md`, `src/forge/templates/run-reference.md`, synced host copies, `tests/test_slack_ux2.py`, `After: SHARED-CHANNEL`):
   - **Single-participant active thread map in `LocalInbox`:**
     - Bounded in-memory map (max 512 entries, 24-hour TTL via monotonic clock) of `(channel, thread_ts) -> (session, updated_at)`.
     - **Subscription rule (unambiguous single destination only):**
       - Recorded ONLY when a **single-session** addressed wake is delivered (`target is not None`, never on `forge-all` or multi-session deliveries!) OR when `forge-slack send` posts a non-broadcast (`--to != "forge-all"`) message from a single session and notifies the local inbox via best-effort `{"action": "track_thread", "channel": ..., "thread_ts": ..., "session": ...}` (using the returned `ts` as `thread_ts` for a new thread root, or the given `--thread` for a reply; silently ignored if the listener is not running).
       - Broadcast (`forge-all`) deliveries do NOT create a thread-follow subscription (and clear any prior subscription on that thread? Wait: leave ambiguous threads unsubscribed until one single session is explicitly addressed or replies!).
     - **Handoff clearing rule:**
       - When ANY listed human OR listed Forge bot posts a message in a tracked thread (`(channel, thread_ts)`) that explicitly addresses a **different** target (`target is not None` and either `target not in my_targets`, OR `target in my_targets` targeting a different local session, OR `forge-all`), immediately **clear/update** the previous session's subscription (`untrack_thread` when handed off to another user/bot, or switch to the newly addressed local session) so a subsequent untagged human reply NEVER wakes the previous coordinator!
     - **Auto-wake rule in `slack_transport.py`:**
       - Only for **listed humans** (never bots!) posting a thread reply (`thread_ts` present and `thread_ts != ts`) whose text has NO leading address (`HUMAN_ADDRESS` does not match and text does not start with `<@...>`): look up `(channel, thread_ts)` in the active thread map; if found and within 24h TTL, wake that tracked session (adding `"via": "thread_follow"` to the receipt) with the same `eyes` / `warning` reaction behavior.
       - Bot posts in threads NEVER trigger thread-follow.
   - Update `skill.md`, `run-reference.md`, and synced host copies in the same task.
   - Proved by tests in `tests/test_slack_ux2.py`: unaddressed human reply waking tracked session (`via: "thread_follow"`), two-listener handoff test (human hands thread from listener A to listener B, then posts an untagged follow-up — ONLY listener B wakes, listener A stays silent), `forge-all` broadcast followed by untagged reply waking nobody until one coordinator is explicitly addressed, unaddressed bot reply in a tracked thread waking nobody, and 24h TTL expiry.

5. **`ITEM-CARDS`** (`src/forge/slack_format.py`, `src/forge/slack_post.py`, `src/forge/templates/skill.md`, `src/forge/templates/run-reference.md`, synced host copies, `tests/test_slack_ux2.py`, `tests/test_guide_loads_by_topic.py`, `tests/test_upgrade_to_installed_release.py`, `After: THREAD-FOLLOW`):
   - **Real local PR link lookup in `slack_post.py`:**
     - When `forge-slack send --item <ITEM>` runs in a repo checkout (`cwd`), read Forge's actual local records — publication events in `.git/forge/events.jsonl` (`close.py:1080–1093`) and cached pull-request records from `board_facts` (`board_facts.py:133,369–387`) — to resolve the item's PR number and URL without inventing new `.factory` fields and without making live network calls. Omit cleanly if unavailable.
   - **Verified newly unblocked parts on `kind == "shipped"`:**
     - For story parts (`KEY/TASK`) when `kind == "shipped"`, resolve full dependency names via `plan_scope` (`plan_scope.py:129–162`) and verify merged state on the discovered default branch via `git/item_records.py:27–32`.
     - Include a downstream part ONLY when: (a) its `After` list includes `KEY/TASK`, (b) every other prerequisite in its `After` list is verified merged on the default branch, AND (c) the downstream part itself is NOT already merged on the default branch.
     - If the plan or default branch cannot be read/verified, omit `Unblocks:` completely (never announce still-blocked or already-merged parts).
   - Render one compact metadata line in the Block Kit section (e.g. `<https://...|PR #628> · Unblocks: GC06/RELEASE`) without duplicating text already in the message body.
   - Update `skill.md`, `run-reference.md`, synced host copies, `tests/test_guide_loads_by_topic.py`, and `tests/test_upgrade_to_installed_release.py` (verifying new and upgraded repos get the updated Slack commands and guides while preserving existing single-channel `slack.toml` configs).
   - Proved by tests in `tests/test_slack_ux2.py` using fixtures matching Forge's real published events / `board_facts` cache and real story plans: clickable PR link appears, a dependent with 2 prerequisites appears ONLY after both prerequisites are merged (and stays out when 1 is still unmerged or when the dependent itself is already merged), and missing default-branch/plan omits unverified `Unblocks:` cleanly.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| SETUP-NAMES | Guided setup and name addressing | Add `slack_setup.py` (`forge-slack setup` with hidden/env/stdin token input, `auth.test`, channel check, workspace-match and atomic merged validation), `[people]` name addressing and readable signatures, and matching guide updates. | 1, 5 | `src/forge/slack_setup.py`, `src/forge/slack.py`, `src/forge/slack_format.py`, `src/forge/slack_post.py`, `src/forge/templates/skill.md`, `src/forge/templates/run-reference.md`, `.claude/skills/forge/SKILL.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/SKILL.md`, `.codex/skills/forge/run-reference.md`, `tests/test_slack_ux2.py` | `tests/test_slack_ux2.py` | none | yes | |
| LIFECYCLE | Status and background listener lifecycle | Add `forge-slack status` (`action: "status"` with Slack connection readiness and PID), `forge-slack listen --background` (succeeds only after Slack connects), graceful `SIGTERM` `forge-slack stop`, and matching guide updates. | 2, 5 | `src/forge/slack.py`, `src/forge/slack_inbox.py`, `src/forge/slack_transport.py`, `src/forge/templates/skill.md`, `src/forge/templates/run-reference.md`, `.claude/skills/forge/SKILL.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/SKILL.md`, `.codex/skills/forge/run-reference.md`, `tests/test_slack_ux2.py` | `tests/test_slack_ux2.py` | SETUP-NAMES | yes | |
| SHARED-CHANNEL | Shared-channel multi-project routing | Allow related projects to share one Slack channel via distinct `alias` and unambiguous routing tokens across aliases and sessions, update `setup` for second-project merges, and update guides. | 3, 5 | `src/forge/slack.py`, `src/forge/slack_setup.py`, `src/forge/slack_transport.py`, `src/forge/templates/skill.md`, `src/forge/templates/run-reference.md`, `.claude/skills/forge/SKILL.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/SKILL.md`, `.codex/skills/forge/run-reference.md`, `tests/test_slack_ux2.py` | `tests/test_slack_ux2.py` | LIFECYCLE | yes | |
| THREAD-FOLLOW | Active thread-follow replies | Track single-coordinator threads for 24 hours, wake on unaddressed human replies, clear subscriptions on explicit handoffs, stay silent on broadcasts and bot replies, and update guides. | 4, 5 | `src/forge/slack_inbox.py`, `src/forge/slack_transport.py`, `src/forge/slack_post.py`, `src/forge/templates/skill.md`, `src/forge/templates/run-reference.md`, `.claude/skills/forge/SKILL.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/SKILL.md`, `.codex/skills/forge/run-reference.md`, `tests/test_slack_ux2.py` | `tests/test_slack_ux2.py` | SHARED-CHANNEL | yes | |
| ITEM-CARDS | Enriched item cards and upgrade coverage | Enrich `--item` cards with real local PR links and verified newly unblocked parts on `shipped` updates, update guides, and extend guide and installed-release upgrade tests. | 5 | `src/forge/slack_format.py`, `src/forge/slack_post.py`, `src/forge/templates/skill.md`, `src/forge/templates/run-reference.md`, `.claude/skills/forge/SKILL.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/SKILL.md`, `.codex/skills/forge/run-reference.md`, `tests/test_slack_ux2.py`, `tests/test_guide_loads_by_topic.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_slack_ux2.py`, `tests/test_guide_loads_by_topic.py`, `tests/test_upgrade_to_installed_release.py` | THREAD-FOLLOW | yes | |

New moving parts: one optional managed background listener process (reuses the existing `forge-slack listen` Socket Mode listener with private PID and log tracking under `~/.config/forge/slack/` to remove the separate terminal requirement; Done-when 2).

## Notes

- Keep `src/forge/templates/skill.md` strictly under the 61,500-byte limit (currently 61,353 bytes; keep the `Connect on Slack` row tight and place full command/config details in `run-reference.md`).
- Never accept Slack tokens as CLI arguments and never log or print `app_token` or `bot_token` anywhere in `setup`, `status`, or `listen --background` logs.
- Wait for `fix-slack-bot-mentions` to merge before starting `SETUP-NAMES` so `<@bot_user_id>` discovery and mention routing integrate cleanly.
- All new tests must run 100% offline with fake `WebClient` / fake Socket Mode clients (no live Slack network calls).
