---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-17T11:49:42.929449+00:00
seconds: 55.758
read_hash: d556bccf1b9580ffb1d903d50afebc10d21955cd
round: 2
passed: yes
doc_seen: d556bccf1b9580ffb1d903d50afebc10d21955cd
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: e9c22f5cc2a7ec6aab8fcbc191394dbe5550906b
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a283c7-aa16-7271-8b22-f8b46f545705
session:
loop_choice:
loop_reason:
read_bar: narrow
run_started_at: 2026-12-17T11:48:47.067891+00:00
run_ended_at: 2026-12-17T11:49:42.815819+00:00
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

1. Blocking: A broadcast can stop another project's tracked replies.
   Raise: Security. `plans/FORGE-SLACK-DELIVERY-1.md:37` limits recipients by project but unconditionally marks the thread ambiguous. `src/forge/slack_inbox.py:372–382` replaces the subscription for the entire channel and thread. A sender trusted only by project A can therefore silence project B's tracked session. Preserve an existing subscription when its project does not trust the sender, as `src/forge/slack_transport.py:478–481` already does for handoffs.
   Case: normal use - Two projects share a channel and have different trusted teammates.
   Gain 5, Work 2, Harm 4
   Disposition: keep Restricted broadcast thread-ambiguity marking so it marks a thread ambiguous only when untracked or tracked by a session in authorized_projects, preserving another project's tracked subscription; added shared-channel proof to test_1.

2. Blocking: The ordinary-message fallback can revive rejected bot messages.
   Raise: Plan gap. `plans/FORGE-SLACK-DELIVERY-1.md:43,53` requires malformed addressed messages to stay rejected but also sends otherwise dropped messages through `channel_all`. A listed bot posting `<@USER> missing From` fails parsing at `src/forge/slack_transport.py:494–505` and has no explicit sender mismatch to reject. Restrict the fallback to ordinary traffic and prove that malformed addressed messages remain rejected with `deliver = "all"`.
   Case: normal use - A listed bot sends a mention without the required sender header.
   Gain 4, Work 2, Harm 3
   Disposition: keep Restricted channel_all strictly to ordinary unaddressed traffic so addressed and malformed-addressed messages (such as `<@USER> missing From` or `forge-all` without `From`) remain rejected even with deliver = "all", with test coverage in test_3.

3. Blocking: Shared-channel replies have incompatible delivery rules.
   Raise: Plan gap. `plans/FORGE-SLACK-DELIVERY-1.md:53–54` makes ordinary delivery conditional on a message otherwise being dropped, yet excludes only the tracking project when a tracked reply succeeds. `src/forge/slack_transport.py:634–670` records the event once and builds one receipt for every recipient. Specify that a tracked reply reaches the tracking session once and each other eligible project's primary session once, with separate `via`, buffering and reaction rules. Prove both deliveries from one event.
   Case: normal use - One project tracks a thread while another project on the channel enables `deliver = "all"`.
   Gain 4, Work 2, Harm 3
   Disposition: keep Specified per-recipient deliveries from one deduplicated event so an unaddressed reply in a tracked thread reaches the tracking session once with via = "thread_follow", buffering and reactions, and each other eligible deliver = "all" project's primary session once with via = "channel_all", no buffering and no reactions (skipping LocalInbox._notify and restart reaction tracking for channel_all); added single-event shared-channel proof to test_3.

4. Blocking: Not done: Item 4 misses bots listed only in another project.
   Raise: Not done. `plans/FORGE-SLACK-DELIVERY-1.md:60` handles project-specific rejection for humans but checks only `not bot_owners` for bots. At `src/forge/slack_transport.py:485–490,549–554`, a bot listed in project A can explicitly mention the listener's bot for project B and be rejected with a nonempty `bot_owners`. Count that rejection once and cover it in the status test.
   Case: normal use - Related repositories share a Slack channel but maintain separate bot lists.
   Gain 4, Work 2, Harm 3
   Disposition: keep Extended dropped_unlisted_mentions to count bots listed only in another project on a shared channel when their envelope mentions `<@eff_bot_user>` targeting a project where that bot_id is unlisted, deduplicated once and proved in test_4.

5. Blocking: Trap: An older running listener ignores the upgrade: item 5.
   Raise: Plan gap. `plans/FORGE-SLACK-DELIVERY-1.md:62,66–68` promises upgraded delivery and a live count. The current listener rejects the new repository setting at `src/forge/state/settings.py:345–347`, retains its previous routing at `src/forge/slack_transport.py:248–256`, and returns a responsive status without the counter at `src/forge/slack_inbox.py:451–478`. The upgrade test uses a stopped listener. Document the one-time listener restart after upgrade and report the count as unavailable when a running older listener omits it.
   Case: normal use - A developer upgrades Forge and runs `forge sync` while the background listener remains running.
   Gain 4, Work 2, Harm 3
   Disposition: keep Documented the one-time listener restart after upgrade in What changes for you and run-reference.md, updated forge-slack status to report dropped_unlisted_mentions as null (JSON) and unavailable with restart instructions (plain text) when a running older listener omits it, and added test coverage in test_4 and test_upgrade_to_installed_release.py.

6. Advisory: Unproven: Item 2: Sender attribution survives an actual `forge-slack send`.
   Raise: Test. `plans/FORGE-SLACK-DELIVERY-1.md:42–48` relies on the context block for sibling-session delivery. The existing fake Slack event at `tests/test_slack_ux2.py:2011–2026` and bot payload helper at `tests/test_slack_ux2.py:2235–2242` omit blocks. Hand-built events can pass even if `src/forge/slack_post.py:666–670` never supplies the sender. Feed an actual unaddressed send's captured blocks into the listener and prove sibling delivery and self-exclusion.
   Gain 3, Work 2, Harm 3

7. Advisory: Unproven: Item 3: Ordinary traffic can gain a reaction after restart.
   Raise: Test. `src/forge/slack_inbox.py:1031–1039` persists messages during re-arming even with `buffer_unarmed=False`. On restart, `src/forge/slack_transport.py:392–408` reconstructs reaction tracking for every pending receipt, and lines 281–286 add `eyes` on delivery. The live no-reaction test at `plans/FORGE-SLACK-DELIVERY-1.md:56` would pass despite this. Exclude `channel_all` receipts from restored reaction tracking and prove they remain quiet.
   Gain 3, Work 2, Harm 3

8. Advisory: The synced guide still promises that plain notices wake nobody.
   Raise: Not done. `plans/FORGE-SLACK-DELIVERY-1.md:47,66` updates thread-follow guidance and adds the new mode, but `src/forge/templates/run-reference.md:70,80` also promises that plain messages and sends without `--to` wake nobody. Qualify those statements for tracked bot replies and ordinary delivery so the guide gives one consistent rule.
   Gain 3, Work 1, Harm 2

9. Advisory: Split: BROADCAST-FOLLOW → built-in broadcasts and listed-bot thread replies.
   Raise: Plan gap. `plans/FORGE-SLACK-DELIVERY-1.md:74` combines two independently demonstrable outcomes. Human broadcast routing starts at `src/forge/slack_transport.py:562–580`. Bot replies change the separate branch at lines 483–505 and the outgoing payload at `src/forge/slack_post.py:666–670`. Give each outcome its own task and order the shared routing edits.
   Gain 2, Work 2, Harm 2

10. Advisory: Split: DELIVER-ALL-AND-STATUS → ordinary delivery and rejected-mention reporting.
   Raise: Plan gap. `plans/FORGE-SLACK-DELIVERY-1.md:75` combines live delivery configuration with independent warning and status reporting. Configuration starts at `src/forge/slack.py:150–188`, while reporting uses `src/forge/slack_inbox.py:451–478` and `src/forge/slack.py:344–398`. Split the outcomes, keep their respective guide updates with them, and run the combined upgrade proof last.
   Gain 2, Work 2, Harm 2

## Round 2

11. Advisory: The delivery-setting task lacks its required coordinator guide update.
   Raise: Gate. `plans/FORGE-SLACK-DELIVERY-1.md:83–84` introduces `deliver` in `DELIVER-ALL` but assigns the `skill.md` update exclusively to the following task. `AGENTS.md:52` requires a matching coordinator or builder template update when a setting changes. Include the delivery-setting update to `src/forge/templates/skill.md:118` and its synced copies in `DELIVER-ALL` so that part can pass review independently.
   Gain 4, Work 1, Harm 2

12. Advisory: The first task using `eligible_projects` lacks its definition.
   Raise: Plan gap. `plans/FORGE-SLACK-DELIVERY-1.md:47` requires `BOT-THREAD-FOLLOW` to use `eligible_projects`, but line 57 defines it only in the later `DELIVER-ALL` task. `src/forge/worker.py:827–834` supplies builders with detailed instructions only for their covered items. Define the bot eligibility rule in item 2 and reuse it in item 3 so both tasks apply the same project-specific owner checks.
   Gain 3, Work 1, Harm 2
