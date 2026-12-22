# Slack pilot setup

Ravi and Kirti each use their own laptop, Slack app, and Claude account. Use the same public test channel in the `knacklabs-ai` workspace. Use the pilot checkout on both laptops.

1. Open [Slack Your Apps](https://api.slack.com/apps). Select **Create New App**, then **From an app manifest**. Select `knacklabs-ai`. Choose JSON and paste [the Forge manifest](../src/forge/templates/slack-app-manifest.json) (which includes `reactions:write`). Change only the two display names to identify your app, for example `Forge Pilot Ravi`. Select **Next**, then **Create**. If reusing an existing Slack app, add `reactions:write` under **OAuth & Permissions → Scopes → Bot Token Scopes** and reinstall the app to the workspace.
2. Open **OAuth & Permissions**. Select **Install to Workspace** (or **Install to knacklabs-ai**), then **Allow**. Copy the **Bot User OAuth Token** that starts with `xoxb-`. In the test channel, use `/invite` and select your app. Both apps must be in the channel.
3. Open **Basic Information → App-Level Tokens → Generate Token and Scopes**. Name the token `forge-pilot`. Add the `connections:write` scope. Select **Generate**. Copy the token that starts with `xapp-`.
4. In Slack, open your profile, select the three-dot menu, and select **Copy member ID**. Get the other person's member ID the same way. Open the test channel details and copy the channel ID from the bottom of the details.
5. From the pilot checkout, run `uv sync --frozen`. Then run the command below and paste your bot token at the hidden prompt. Copy the workspace ID and your app's bot ID from the output. Exchange only the bot IDs with the other person.

   ```sh
   uv run --frozen python -c 'from getpass import getpass; from slack_sdk import WebClient; r = WebClient(token=getpass("Bot token: ")).auth_test(); print("Workspace ID:", r["team_id"]); print("Bot ID:", r["bot_id"])'
   ```

6. Create the private settings file. Run these commands from your main checkout. The last command prints the path to use in the project key. If you use a linked worktree, run that command in the main checkout instead.

   ```sh
   mkdir -p "${XDG_CONFIG_HOME:-$HOME/.config}/forge"
   touch "${XDG_CONFIG_HOME:-$HOME/.config}/forge/slack.toml"
   chmod 600 "${XDG_CONFIG_HOME:-$HOME/.config}/forge/slack.toml"
   pwd -P
   ```

7. Open that file in a local text editor and enter the settings below. Replace each example value. Set `user_id` to your own member ID. Use the bot IDs as the keys under `[bots]`. Keep the tokens in this file on your laptop.

   ```toml
   app_token = "xapp-..."
   bot_token = "xoxb-..."
   team_id = "T_WORKSPACE"
   user_id = "U_YOU"

   [bots]
   B_RAVI = "U_RAVI"
   B_KIRTI = "U_KIRTI"

   [projects."/absolute/path/to/main/checkout"]
   channel = "C_TEST_CHANNEL"
   sessions = ["pilot"]
   ```

8. Open a terminal in the pilot checkout. Start one listener in the background (this also registers an OS login/keep-alive service; stop it later with `.venv/bin/forge-slack stop`, which removes the service and records a manual stop).

   ```sh
   .venv/bin/forge-slack listen --background
   ```

   If the listener restarts while `forge-slack wait` or `forge-slack channel` is armed, both reconnect automatically (warning on stderr if any messages were dropped).

9. Open a second terminal in the same checkout. Register the local channel and start Claude Code with your own account.

   ```sh
   claude mcp add --scope local --transport stdio forge-slack -- "$(pwd -P)/.venv/bin/forge-slack" channel pilot
   claude --dangerously-load-development-channels server:forge-slack
   ```

10. Accept the development channel prompt. Check that the startup banner lists `server:forge-slack`. Use `/mcp` to check that the server is connected. Then leave Claude idle at its prompt.

Claude starts `forge-slack channel pilot`, which waits for messages in that Claude session. For a terminal-only check, exit Claude first and run `.venv/bin/forge-slack wait pilot`. That command prints one message and exits. Use the Claude channel for the live test.

[Slack Socket Mode setup](https://docs.slack.dev/apis/events-api/using-socket-mode/) · [Slack bot identity lookup](https://docs.slack.dev/reference/methods/auth.test/) · [Claude Code channel setup](https://code.claude.com/docs/en/channels-reference)

## Live test script

Run this script after the owner gives the go-ahead. Use Slack's mention picker for each `@` name. Allow up to 60 seconds for each local Claude reply. Leave both Claude prompts untouched during each check.

| Step | Action in the test channel | Ravi's laptop | Kirti's laptop |
| --- | --- | --- | --- |
| 1 | Ravi posts: `@Kirti pilot: Reply in this Claude session with PILOT-KIRTI-ONLINE.` | Claude stays idle. | The `pilot` session wakes and displays `PILOT-KIRTI-ONLINE`. |
| 2 | Kirti posts: `@Ravi pilot: Reply in this Claude session with PILOT-RAVI-ONLINE.` | The `pilot` session wakes and displays `PILOT-RAVI-ONLINE`. | Claude stays idle. |
| 3 | Kirti disconnects her laptop from the network. Ravi posts: `@Ravi pilot: Reply in this Claude session with PILOT-RAVI-SOLO.` | The `pilot` session wakes and displays `PILOT-RAVI-SOLO`. | The laptop stays offline and Claude stays idle. |

Claude replies in its local terminal. Record the Slack message link, time, receiving laptop, session name, and reply for each step. Record any missing reply as a failure. Keep tokens and settings file contents out of the proof. Reconnect Kirti's laptop after step 3.

## Live host-wake check (Antigravity and T3 Code)

Use this short check alongside the two-laptop pilot script to verify interactive wake and threaded reply without keyboard input on Antigravity and T3 Code. Keep `.venv/bin/forge-slack listen` running in one terminal. Because the listener refuses conflicting registrations on the same session name by default, close any earlier Claude Code session on `pilot` (or exit `forge-slack channel pilot` / `wait pilot`) before starting step 1, and pass `--replace` when taking `pilot` over from Codex.

1. **Antigravity (standalone or inside T3 Code):** in an idle Antigravity coordinator session, start `.venv/bin/forge-slack wait pilot` (or `.venv/bin/forge-slack wait pilot --replace` if `pilot` was previously bound to Codex) as an async/background command and leave the session untouched with no keyboard input. From another Slack account, post `@<You> pilot: Reply in this thread with HOST-WAKE-AGY.` in the test channel. Verify that:
   - Slack shows a single `eyes` reaction on the post;
   - the Antigravity turn wakes automatically when `forge-slack wait pilot` prints the JSON receipt and exits;
   - the coordinator replies in the same thread using `forge-slack send --to "<@SENDER>" --session pilot --thread <thread_ts> --ack-ts <ts> --kind handoff "HOST-WAKE-AGY"` with the `Antigravity` (or `T3 Code · Antigravity`) signature;
   - the `eyes` reaction swaps cleanly for `white_check_mark`, and the coordinator re-arms `forge-slack wait pilot`.
2. **T3 Code running Codex:** stop the re-armed `forge-slack wait pilot` command from step 1 first (the listener refuses `bind` while an active `wait` is still connected). Then, with the Codex daemon running, hand `pilot` over to Codex in T3 Code via `.venv/bin/forge-slack bind pilot --replace` and leave T3 Code idle with no keyboard input. From another Slack account, post `@<You> pilot: Reply in this thread with HOST-WAKE-T3-CODEX.` in the test channel. Verify that the session wakes without keyboard input, replies in-thread via `forge-slack send --to "<@SENDER>" --session pilot --thread <thread_ts> --ack-ts <ts> --kind handoff "HOST-WAKE-T3-CODEX"` with the `T3 Code · Codex` signature, and swaps `eyes` for `white_check_mark`.

Record the Slack message link, host label, time, and reaction swap for each check. Keep tokens and `slack.toml` contents out of the proof.
