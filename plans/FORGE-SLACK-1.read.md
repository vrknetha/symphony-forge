---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-09T13:43:28.976513+00:00
seconds: 290.941
read_hash: aa5c28c66c6a6d5b184510e7796957852138c66e
round: 3
passed: yes
doc_seen: aa5c28c66c6a6d5b184510e7796957852138c66e
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 9922b80f8d476361d6275933817f2ecebf1b7a6d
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

1. Blocking: App-posted messages from `forge-slack send` contradict the listener's Slack user-ID mention matching and lack sender attribution and self-wake prevention.
   Raise: Plan gap
   In `plans/FORGE-SLACK-1.md:35`, Done-when details 3 require matching Slack user IDs (`<@U...>`) for mentions, while `plans/FORGE-SLACK-1.md:36` says `forge-slack send` accepts free-text messages with the same addresses (`@Ravi ui:`) and posts via the Slack API. Slack's `chat.postMessage` does not convert literal `@Ravi` into `<@U...>`, and the local settings described in `plans/FORGE-SLACK-1.md:7` include no teammate name-to-user-ID directory, so app-posted mentions fail to match unless the plan pins either `<@U...>` input or a local alias map.
   Because `forge-slack send` posts through the shared workspace app and ingress accepts the configured app's own posts (`plans/FORGE-SLACK-1.md:33,60`), Slack delivers app posts back with the app bot as sender rather than the sending coordinator's person or session. Sending `forge-all` through `forge-slack send` therefore wakes the sending session itself, and recipients waking on an app-posted message have no sender user or session identity to address an in-thread reply (which wakes nobody unless addressed under `plans/FORGE-SLACK-1.md:20,35`).
   Case: normal use - a coordinator sends an addressed update or `forge-all` through `forge-slack send` and expects the recipient to wake and reply in the same thread
   Gain 4, Work 2, Harm 3
   Disposition: cut Limit app wake routing to Slack ID mentions or `forge-all` with a valid sender line, excluding the sending session and using the sender's address for a wakeable reply in the original thread.

2. Blocking: The local inbox IPC and peer SSH receive boundary lack access control, server-side SSH command restriction, and peer-payload validation.
   Raise: Security
   `plans/FORGE-SLACK-1.md:34,60` has `forge-slack wait` and the SSH-invoked peer receive process talk to the listener's in-memory session inbox, which wakes active Claude coordinator sessions. The plan does not pin the local IPC transport or its access control (for example, a mode `0600` Unix domain socket inside a `0700` user directory rather than an unauthenticated localhost TCP listener that any local process or browser request could post fake Slack events to).
   `plans/FORGE-SLACK-1.md:60` relies on private SSH with "a command limited to receiving an event" and `plans/FORGE-SLACK-1.md:38` covers private SSH setup in the guide, but neither requires a server-side `authorized_keys` forced command (`restrict,command="<abs-path>/forge-slack receive"`) nor accounts for non-interactive macOS SSH omitting `~/.local/bin` from `PATH` (handled elsewhere in `src/forge/sync.py:106` and `src/forge/box_ssh.py:19`). Without that restriction, a peer relay key grants unrestricted shell access on the teammate's laptop.
   Neither `PROVE` nor `WAKE` (`plans/FORGE-SLACK-1.md:44-45`) specifies or tests that the peer receive command itself re-validates workspace ID, channel ID, sender, and payload size and refuses to re-relay before delivering to the local inbox.
   Case: normal use - local inbox IPC and peer SSH receive accept events that wake an active Claude coordinator session
   Gain 4, Work 2, Harm 4
   Disposition: cut Limit inbox access to the local user and peer delivery to a restricted SSH receiver that validates one bounded event for local delivery only.

3. Blocking: No earlier task pins the shared local Slack config path, credential file permissions, or worktree-to-project lookup used across `PROVE`, `WAKE`, and `SEND-CLAIM`.
   Raise: Plan gap
   `PROVE`, `WAKE`, and `SEND-CLAIM` (`plans/FORGE-SLACK-1.md:44-46`) all read the local Slack settings and credentials (`plans/FORGE-SLACK-1.md:7,34,36,37`), yet none pins the config file path, format, `0600` permissions for stored Slack tokens (`plans/FORGE-SLACK-1.md:27`), or test override path. `forge.local.toml` rejects any unknown key (`src/forge/repo.py:48-50`) and cannot hold one-connection-per-workspace multi-project listener settings (`plans/FORGE-SLACK-1.md:34`).
   `forge task start` (`src/forge/task.py:322,337`) and `forge close` (`src/forge/close.py:883`) run inside sibling task worktrees rather than the main checkout, and `forge-slack send` resolves the current project's channel from local configuration (`plans/FORGE-SLACK-1.md:36`). Without pinning a user-level config location (as in `src/forge/machine.py:114-116`) and a worktree-safe project key in `PROVE` (such as `machine.main_checkout(top)` at `src/forge/machine.py:119`), later tasks must rework the config schema and guide or fail to find the project channel inside worktrees.
   Case: normal use - `PROVE`, `WAKE`, and `SEND-CLAIM` share one local config while `forge task start` and `forge close` run inside sibling task worktrees
   Gain 4, Work 1, Harm 2
   Disposition: cut Limit the three parts to one owner-only user config and the existing main-checkout lookup, with the standard config directory override for tests.

4. Advisory: `SEND-CLAIM` omits `src/forge/nextstep.py` for unavailable-login filtering, and `task.start()` currently mutates `story/<key>` before its assignment check.
   Raise: Functional
   `plans/FORGE-SLACK-1.md:37` requires refusing an assigned part when the caller's GitHub login is unavailable, but `src/forge/nextstep.py:740-744` skips assignment filtering when `github_login(top)` returns `None`. `forge next` then prints `Next: forge task start <KEY>/<TASK>` for assigned parts that `forge task start` now refuses, and `src/forge/runner.py:763-788` invokes `forge task start` from `nextstep.startable(top)` (`src/forge/nextstep.py:196-199`) and adds `(top, part)` to `quiet` if the refusal does not match `_transient` (`src/forge/runner.py:284-286`). `src/forge/nextstep.py` is not in `SEND-CLAIM`'s Scope (`plans/FORGE-SLACK-1.md:46`), though `WAKE` already waits on `FORGE-SETUPAPPROVAL-1/APPROVE`.
   In `src/forge/task.py:541-579`, the existing assignment check runs at line 577 after lines 541-572 create a local `story/<key>` tracking branch, add a `story-<key>` worktree, and merge `origin/main` into `story/<key>`; checking assignment before line 541 avoids mutating `story/<key>` on a refused start.
   Gain 3, Work 1, Harm 2

5. Advisory: Unproven: item 2: `forge-slack wait` behavior when the listener is down or exits, and unbounded buffering for closed sessions.
   Raise: Plan gap
   `plans/FORGE-SLACK-1.md:34,45` runs the listener separately from `forge-slack wait` and buffers arrivals during re-arm in memory per registered session, but neither specifies nor tests in `tests/test_slack_wake.py` what `forge-slack wait` does when the listener is not running (such as after a laptop reboot) or stops while `wait` is armed. Without a fail-loud refusal or non-zero exit naming how to start the listener, a Claude session can remain armed while every Slack message is missed.
   Because registered sessions stay buffered in memory during re-arm (`plans/FORGE-SLACK-1.md:34`), a closed Claude session that never re-arms `forge-slack wait` also leaves an unbounded queue in the long-running listener unless the plan sets a message cap or expiry.
   Gain 3, Work 1, Harm 2

## Round 2

6. Blocking: The plan body still specifies the replaced shared-app and SSH-relay architecture and omits the shipped app manifest, contradicting the owner decision at `plans/FORGE-SLACK-1.md:77`.
   Raise: Plan gap
   `plans/FORGE-SLACK-1.md:77` replaces the single workspace app and laptop-to-laptop SSH relay with one Slack app per person, a Forge-shipped app manifest and setup steps, and direct Socket Mode delivery to each coordinator laptop with no SSH link. Every earlier section still builds the replaced design: summary and `What changes for you` (`plans/FORGE-SLACK-1.md:3,7`), `Done when` items 1, 2, and 4 (`plans/FORGE-SLACK-1.md:18,19,21`), `Risks` (`plans/FORGE-SLACK-1.md:27`), `Done-when details` 1–4 and 6 (`plans/FORGE-SLACK-1.md:33-39,41`), `Tasks` and `New moving parts` (`plans/FORGE-SLACK-1.md:47-51`), `Builder decisions` (`plans/FORGE-SLACK-1.md:63-64`), and `Choices made while answering notes` (`plans/FORGE-SLACK-1.md:70,72-73`).
   Because of that mismatch, the plan still builds unneeded SSH relay machinery (`forge-slack receive`, `authorized_keys` forced commands, peer maps, and relay tests), omits the ready-made Slack app manifest required by `plans/FORGE-SLACK-1.md:77` from `Done when`, `Tasks`, `Scope`, and `Tests`, and keeps the single-app sender rule (`plans/FORGE-SLACK-1.md:35,38`: "the configured app", "Only the configured app may supply a sender line"). Under one app per person, a teammate's coordinator posts through that teammate's own Slack app, so accepting only the local laptop's configured app would silently drop every teammate coordinator's posts, whereas accepting arbitrary bots without a configured trust rule would let any channel bot spoof a coordinator sender line.
   Case: normal use - builders following the plan would build the rejected shared-app SSH relay without the shipped app manifest, and per-person listeners would drop teammates' app-posted messages
   Gain 5, Work 2, Harm 4
   Disposition: keep - must prove all: add a test that proves it

## Round 3

7. Advisory: Codex session configuration, setup guide steps, and undelivered-message behavior are left unspecified after adding Codex wake to item 2.
   Raise: Plan gap
   In `plans/FORGE-SLACK-1.md:19,36,47`, item 2 and `WAKE` require queuing to the exact Codex thread that owns the session and treating queued-but-not-resumed as not delivered (matching `codex queue --thread <THREAD> --message <TEXT> --resume`, where a failed resume warns and still exits 0). However, `PROVE`'s pinned `slack.toml` schema in `plans/FORGE-SLACK-1.md:35` does not record how a session distinguishes Claude wait from a Codex thread target (`--thread` UUID or exact session name), `plans/FORGE-SLACK-1.md:40` covers only "running the listener and arming each Claude session" in the setup guide without Codex setup steps, and `plans/FORGE-SLACK-1.md:36` does not say what observable listener outcome counts as "not delivered" when resume fails after the Slack envelope is acknowledged.
   Gain 3, Work 1, Harm 2
