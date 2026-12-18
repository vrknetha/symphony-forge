---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-14T12:17:16.588724+00:00
seconds: 57.841
read_hash: 691b40ac3acdb74543b7e07743e58de15b9121dc
round: 2
passed: yes
doc_seen: 691b40ac3acdb74543b7e07743e58de15b9121dc
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: c02592ecf19f4c7373a8c5a0804db148910fc387
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a27471-fe59-7c13-b703-b12ada27dad4
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
read_bar: narrow
run_started_at: 2026-12-14T12:16:18.618033+00:00
run_ended_at: 2026-12-14T12:17:16.431717+00:00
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

1. Blocking: Unproven: item 3: Antigravity and T3 Code wake an idle coordinator.
   Raise: Test
   `plans/FORGE-SLACK-UX-1.md:46,52,59-60` assumes a background command exiting wakes both hosts. `src/forge/slack.py:237-249` only prints the receipt and exits. `src/forge/templates/skill.md:25-27` already distinguishes Antigravity's command checking from Claude's background wait. A test that sets host environment variables, runs `wait` and invokes `send` itself passes while the coordinator stays idle. Require evidence that each host initiates the reply without keyboard input and re-arms for the next message.
   Case: normal use - a developer addresses an idle Antigravity or T3 Code session.
   Gain 5, Work 4, Harm 3
   Disposition: keep - pin exact background reactive wait and T3 Code Codex bind mechanics, automate the CLI wait/send/host-detection proof in CI, and align live host-wake confirmation with FORGE-SLACK-1's existing live pilot check.

2. Blocking: The receiving coordinator cannot distinguish an informational message from a question.
   Raise: Functional
   `plans/FORGE-SLACK-UX-1.md:32-35,49` puts intent in the displayed blocks, preserves the existing plain text and tells agents never to reply to certain kinds. `src/forge/slack_transport.py:45-64,90-97` forwards only the plain text and routing fields. Two addressed messages with identical bodies and different kinds produce indistinguishable receipts. Pin how FORMAT transmits the kind and REACT-WAKE exposes it after sender verification. Prove the distinction through the receiving command.
   Case: normal use - an agent receives an addressed `fyi` and replies because it looks like an `ask`.
   Gain 5, Work 3, Harm 3
   Disposition: keep - carry `[<kind>]` as the leading token of the body line in plain text, parse it in `slack_transport.py` after sender verification into `receipt["kind"]`, and prove `fyi` vs `ask` receipts through `forge-slack wait`.

3. Blocking: A reply to a reply needs two different timestamps.
   Raise: Plan gap
   `plans/FORGE-SLACK-UX-1.md:42,46` gives `--reply-to <ts>` both jobs. `src/forge/slack_transport.py:45-46,90-93` already distinguishes the triggering message's `ts` from the original `thread_ts`. The prerequisite at `plans/FORGE-SLACK-1.md:38` requires replies to stay in the original thread, consistent with [Slack's threading rules](https://docs.slack.dev/reference/methods/chat.postMessage/). Pin both values in the send contract and test that a nested reply marks the triggering message while posting under the original parent.
   Case: normal use - two coordinators exchange a second reply in an existing thread.
   Gain 5, Work 2, Harm 3
   Disposition: keep - separate `--thread <thread_ts>` (parent thread) from `--ack-ts <message_ts>` (triggering message to react on) and test a nested reply to a reply.

4. Blocking: Replying to an ordinary Slack post can add a check mark to an unaddressed message.
   Raise: Functional
   `plans/FORGE-SLACK-UX-1.md:8,42-44` promises zero reactions on ordinary chat but instructs every successful `--reply-to` send to add a check mark, even when removing eyes returns `no_reaction`. `src/forge/slack_transport.py:65-72` discards ordinary chat before creating a receipt. Pin how a send establishes that its target was an addressed wake and test a reply to an unaddressed post.
   Case: normal use - a coordinator posts a threaded answer to a human's ordinary project-channel message.
   Gain 4, Work 2, Harm 3
   Disposition: keep - add `white_check_mark` only when `--ack-ts` is given and removing `eyes` or `warning` succeeds, and test a threaded reply to an unaddressed human post.

5. Blocking: Broadcasts can leave conflicting reactions on the same message.
   Raise: Functional
   `src/forge/slack_transport.py:73-82,96-104` delivers `forge-all` separately to every configured session. Under `plans/FORGE-SLACK-UX-1.md:40-42`, an armed session adds eyes and an unarmed sibling adds a warning through the same bot. A reply leaves the warning beside the check mark. Define one reaction outcome per bot and message for mixed delivery results and prove it with one armed and one unarmed session.
   Case: normal use - a project broadcast reaches two configured sessions while only one is open.
   Gain 4, Work 2, Harm 3
   Disposition: keep - compute one reaction per bot per message across all matched local sessions (`eyes` if any session receives/buffers, `warning` only if all matched sessions fail or are unarmed) and test mixed armed/unarmed broadcasts.

6. Blocking: The multi-machine setup can wake two coordinators for one person tag.
   Raise: Plan gap
   `plans/FORGE-SLACK-UX-1.md:46` prescribes separate apps on simultaneously active machines. `src/forge/slack_transport.py:20-23,73-80` routes a bare mention to the first local session on every matching listener. The machine label has no routing role. This contradicts the single main coordinator rule at `plans/FORGE-SLACK-1.md:56`. Pin one main recipient per person and project, with distinct named sessions across machines, and prove routing with two listeners for the same person.
   Case: normal use - a developer runs a laptop and a second machine in the same project channel.
   Gain 5, Work 3, Harm 3
   Disposition: keep - add optional `main = false` (default `true`) per project in `slack.toml` so secondary machines ignore bare `@Person` mentions and wake only on named sessions or `forge-all`, proven with a two-listener same-person test.

7. Blocking: The reaction rules miss buffered deliveries and leave stale warnings after recovery.
   Raise: Functional
   `src/forge/slack_inbox.py:497-505,396-401,426-439` buffers messages during re-arming and delivers them later outside `LocalInbox.deliver`. The rule at `plans/FORGE-SLACK-UX-1.md:40-42` misses that wake. It also removes only eyes when a previously unresumed Codex thread eventually replies, leaving both warning and check mark. Specify the reaction transitions on actual buffered delivery and successful recovery, and test both.
   Case: normal use - a second message arrives while a coordinator re-arms, or a developer resumes a queued Codex thread.
   Gain 4, Work 2, Harm 3
   Disposition: keep - add `eyes` on actual buffered delivery (via inbox callback on immediate re-arm delivery) and remove both `eyes` and `warning` before adding `white_check_mark` on reply so recovered Codex threads leave no stale warning, testing both.

8. Blocking: Trap: no network in CI: item 2.
   Raise: Plan gap
   `tests/test_slack_wake.py:27-69` and `tests/test_slack_delivery.py:98-112` replace the Socket Mode client but leave the real Slack web client constructed at `src/forge/slack_transport.py:128-133`. Adding reaction calls can send those existing tests to Slack or fail because their fake clients lack the new methods. `plans/FORGE-SLACK-UX-1.md:59` runs both tests but excludes them from Scope. Include their Slack test doubles in REACT-WAKE and keep reaction calls offline.
   Case: normal use - CI runs the existing addressed-delivery tests after reactions are enabled.
   Gain 4, Work 2, Harm 3
   Disposition: keep - add `tests/test_slack_wake.py` and `tests/test_slack_delivery.py` to REACT-WAKE Scope and stub the Slack WebClient in their fixtures so no reaction call touches the network in CI.

9. Blocking: Existing Slack installations have no documented step to enable reactions.
   Raise: Plan gap
   `plans/FORGE-SLACK-UX-1.md:10,26,46-52` promises upgraded setup guidance and silently tolerates missing permissions. `src/forge/templates/run-reference.md:9-16` covers initial installation only. [Slack requires reinstallation after adding permissions](https://docs.slack.dev/app-management/distribution/). Tell existing users how to add `reactions:write` and reinstall their app, and state that messaging continues without reactions until then.
   Case: normal use - a team upgrades Forge and runs `forge sync` with its existing Slack app.
   Gain 4, Work 1, Harm 3
   Disposition: keep - document adding `reactions:write` and reinstalling existing Slack apps in `run-reference.md` while noting messaging continues without reactions until reinstall.

10. Advisory: Unproven: item 3: the upgraded guide contains the new Slack rules.
   Raise: Test
   `plans/FORGE-SLACK-UX-1.md:52,60` relies on the existing upgrade test but excludes it from Scope. `tests/test_upgrade_to_installed_release.py:257-265,429-437` checks existing permissions and setup terms only. An upgrade retaining the old Slack reference and manifest passes those assertions. Extend that single upgrade test to check the new permission and host, voice and anti-loop guidance.
   Case: normal use - an existing repository upgrades from a release with the earlier Slack guide.
   Gain 3, Work 2, Harm 3

11. Advisory: Split: REACT-WAKE → reaction feedback and host wake support.
   Raise: Plan gap
   `plans/FORGE-SLACK-UX-1.md:59-60` combines independently demonstrable reaction and host-wake outcomes, then assigns the host round-trip proof to SKILL. Keep reactions in REACT-WAKE and move host wake support alongside its proof and instructions in SKILL. That keeps three parts and gives each outcome a test in the part that delivers it.
   Gain 2, Work 1, Harm 2

## Round 2

12. Disputed keep 6: Sharing one Slack app across machines can silently lose addressed messages.
   Raise: Functional
   `plans/FORGE-SLACK-UX-1.md:47,55,65` adds `main = false` but removes the previous requirement for distinct apps on simultaneously active machines. `src/forge/templates/run-reference.md:9,35` still prescribes one app and listener per person. [Slack distributes events across an app's connections](https://docs.slack.dev/apis/events-api/using-socket-mode/#using-multiple-connections). A bare mention reaching only the secondary machine is discarded. Restore the separate-app setup, map both bots to the same owner and test with distinct app identities.
   Case: normal use - a developer copies their existing Slack configuration to a second machine and sets `main = false`.
   Gain 5, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

13. Disputed keep 5: A buffered broadcast can restore eyes after another session has already replied.
   Raise: Functional
   `plans/FORGE-SLACK-UX-1.md:42-46,53-54` handles immediate and buffered delivery separately. `src/forge/slack_transport.py:96-97` delivers the same broadcast to multiple sessions, and `src/forge/slack_inbox.py:397-401,426-439` delivers a buffered copy later. If the first session replies before its sibling re-arms, the callback adds eyes beside the existing check mark. Make the first successful delivery the only source of eyes for that bot and message, and test this sequence.
   Case: normal use - one session answers a broadcast while another is finishing earlier work.
   Gain 4, Work 3, Harm 3
   Disposition: keep - must prove all: add a test that proves it

14. Advisory: A failed reply can incorrectly mark a message as answered.
   Raise: Plan gap
   `plans/FORGE-SLACK-UX-1.md:46` now triggers the reaction swap when `send` is called with `--ack-ts`, removing the earlier requirement that the reply was posted successfully. `plans/FORGE-SLACK-1.md:38` explicitly distinguishes accepted and rejected posts. Require Slack to accept the threaded reply before changing reactions and prove that rejection leaves the existing reaction intact.
   Case: normal use - Slack rejects a reply while the original message still has eyes.
   Gain 4, Work 2, Harm 3

15. Advisory: Split: REACT-ROUTE → receipt routing and reaction feedback.
   Raise: Plan gap
   `plans/FORGE-SLACK-UX-1.md:40-56,75` combines verified intent parsing and machine selection with reaction transitions, recovery and permission handling. `src/forge/slack_transport.py:73-97` already separates recipient selection and receipt construction from delivery results. Give receipt routing its own proof, followed by reaction feedback using those delivery results.
   Gain 2, Work 1, Harm 2
