---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-15T13:57:54.179041+00:00
seconds: 65.461
read_hash: 3982b5292d00a88d42edd2ce4ac60b19a810cff5
round: 3
passed: yes
doc_seen: 3982b5292d00a88d42edd2ce4ac60b19a810cff5
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 711386308f0a7b30a6c63097226539c121a22c5a
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a279f1-1d16-71b0-a559-210f2b7425b3
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
read_bar: narrow
run_started_at: 2026-12-15T13:56:48.539484+00:00
run_ended_at: 2026-12-15T13:57:53.977756+00:00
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

1. Blocking: Setup exposes Slack credentials through command-line arguments.
   Raise: Security
   Case: normal use - a developer runs non-interactive setup on a shared machine.
   `plans/FORGE-SLACK-UX-2.md:36–39` accepts both tokens as command arguments. Other processes can see them before Forge writes the private file. This is a documented [credential exposure risk](https://cwe.mitre.org/data/definitions/214.html). The existing pilot uses hidden input at `docs/slack-pilot.md:12`. Use hidden prompts interactively and protected input for automation. Test that neither token appears in process arguments or output.
   Gain 5, Work 3, Harm 4
   Disposition: keep Removed CLI token flags completely; interactive setup uses hidden getpass prompts and --non-interactive reads tokens only from protected env vars or --tokens-stdin, with a test verifying no token appears in argv or output.

2. Blocking: Setup can replace a working configuration with one the listener refuses.
   Raise: Functional
   Case: normal use - a developer runs setup again from a second repository using the same team channel.
   `plans/FORGE-SLACK-UX-2.md:36–39,56` defaults both projects to session `main`, offers no way to set `main = false`, and preserves the first project's settings. `src/forge/slack.py:39–57` validates the whole configuration. Pin how setup assigns the secondary project, require distinct sessions, and validate the merged configuration before replacing the original. Prove a refused setup leaves the working file unchanged.
   Gain 5, Work 3, Harm 4
   Disposition: keep Added --secondary (main = false) and required full slack.config() validation on the merged candidate before atomic replacement, with a test proving a refused setup leaves the working file untouched.

3. Blocking: Setup can combine credentials from one workspace with trusted identities and projects from another.
   Raise: Security
   Case: normal use - a developer already using Forge for one workspace runs setup for a project in another workspace.
   `plans/FORGE-SLACK-UX-2.md:37–40` discovers a new workspace and preserves existing mappings without checking that they belong together. `src/forge/slack_transport.py:20–27,73–74,85–105` uses one workspace and one trusted sender list for the entire file. Refuse a workspace mismatch before writing and prove the original configuration remains intact.
   Adds work: check the existing workspace before merging; F 2 x H 3 = 6; 2 x C = 2
   Gain 5, Work 2, Harm 4
   Disposition: keep Required setup to verify discovered team_id matches any existing slack.toml team_id before merging, refusing mismatches without modifying the existing file, with test coverage.

4. Blocking: A project alias can route a message to another project's session.
   Raise: Plan gap
   Case: normal use - one project has alias `ui` and another has a session named `ui`.
   `plans/FORGE-SLACK-UX-2.md:54–60` requires unique aliases and unique sessions separately. Both destinations accept the same address. `src/forge/slack_transport.py:14–15,110–122` extracts only one destination token. Require each token to resolve to exactly one session across the channel, remove the conflicting allowance for qualified duplicate sessions, and test the refusal.
   Gain 4, Work 2, Harm 3
   Disposition: keep Required every alias and session token across a shared channel to map unambiguously to exactly one session, removed conflicting duplicate-session wording, and added collision refusal tests.

5. Blocking: A handoff leaves the previous coordinator subscribed to the thread.
   Raise: Not done
   Case: normal use - a teammate explicitly hands a discussion to another person and then posts an untagged follow-up.
   `plans/FORGE-SLACK-UX-2.md:11,62–67` skips the addressed handoff message but never clears the previous subscription. `src/forge/slack_transport.py:110–114` discards another person's address. The next plain reply can wake both listeners. Define when the old subscription ends and prove the handoff followed by an untagged reply with two listeners.
   Gain 5, Work 3, Harm 3
   Disposition: keep Added explicit handoff clearing (untrack_thread when another target or session is addressed) and required a two-listener handoff followed by untagged reply test.

6. Blocking: Broadcasts and multi-session threads have no defined follow-up destination.
   Raise: Plan gap
   Case: normal use - two projects receive `forge-all` and a human replies in that thread.
   `plans/FORGE-SLACK-UX-2.md:59,62` requires delivery to every session but stores only one session per thread. `src/forge/slack_transport.py:124–125,149–152` delivers broadcasts in a loop. The last successful delivery can silently decide which repository receives the follow-up. Define one rule for multiple participants and test it. The simplest rule is to wait for an explicit single destination before following an ambiguous thread.
   Gain 4, Work 2, Harm 3
   Disposition: keep Pinned single-destination-only subscription so forge-all broadcasts and multi-session deliveries stay unsubscribed until a single coordinator is explicitly addressed or replies, with test coverage.

7. Blocking: Background startup can report success before Slack connects.
   Raise: Functional
   Case: normal use - the app token has the right prefix but Slack rejects it, or the machine is offline.
   `plans/FORGE-SLACK-UX-2.md:44,48` treats a responding local socket as proof of readiness. `src/forge/slack_transport.py:182–197` starts that socket before connecting to Slack. Publish readiness only after connection succeeds, and distinguish startup failure from a running listener. Test a failed connection with the fake client.
   Gain 5, Work 3, Harm 3
   Disposition: keep Required readiness (connected: true) only after SocketModeClient.connect() succeeds, failing startup cleanly when Slack rejects or cannot connect, with fake-client test coverage.

8. Blocking: Unproven: item 2: clean background shutdown and restart.
   Raise: Test
   Case: normal use - a developer stops the background listener and starts it again.
   `plans/FORGE-SLACK-UX-2.md:47–50,82` specifies `SIGTERM` but names no lifecycle test and omits `slack_transport.py` from the implementing task's scope. `src/forge/slack_transport.py:192–201` relies on cleanup in `finally`, and `src/forge/slack_inbox.py:78–90` removes the socket during cleanup. Existing tests use `SIGINT` at `tests/test_slack_wake.py:126`. Require an offline subprocess test covering background start, duplicate start refusal, stop, socket and PID cleanup, and restart.
   Gain 5, Work 3, Harm 3
   Disposition: keep Included slack_transport.py in LIFECYCLE scope for clean SIGTERM handling and required an offline subprocess test covering background start, duplicate start refusal, stop, socket/PID cleanup, and restart.

9. Blocking: The proposed pull request lookup reads fields Forge does not write.
   Raise: Not done
   Case: normal use - a coordinator sends a shipped card for a part whose pull request Forge published.
   `plans/FORGE-SLACK-UX-2.md:71` looks for `pr` or `pr_url`. Neither field occurs in the checkout's 1,938 `.factory` files. `src/forge/close.py:1080–1093` records the number in a publication event, and `src/forge/board_facts.py:133,369–387` exposes cached pull request data. Use actual local records and prove a clickable link with a fixture matching Forge's published state. A fixture inventing the proposed fields would pass while real cards stayed unchanged.
   Gain 5, Work 3, Harm 3
   Disposition: keep Updated PR lookup to read Forge's real local publication events (.git/forge/events.jsonl) and cached board_facts records instead of invented .factory fields, tested with matching fixtures.

10. Blocking: Shipped cards can announce parts that are still blocked.
    Raise: Not done
    Case: normal use - a release depends on two parts, only one has merged, and the default branch cannot be checked.
    `plans/FORGE-SLACK-UX-2.md:72` permits listing immediate dependents as newly unblocked without verifying their other prerequisites. `src/forge/plan_scope.py:129–162` resolves dependencies to full item names, and `src/forge/git/item_records.py:27–32` checks merged state. Omit unverified results. Prove that a dependent appears only after its last prerequisite merges and that an already merged dependent stays out.
    Gain 4, Work 2, Harm 3
    Disposition: keep Required plan_scope + item_records verification of all prerequisites and non-merged dependent state, omitting Unblocks whenever verification is unavailable, with test coverage.

11. Blocking: The first two tasks cannot meet the repository's guide requirement within their scopes.
    Raise: Gate
    Case: normal use - the setup task reaches review before the final guide task starts.
    `plans/FORGE-SLACK-UX-2.md:80–82` introduces commands and settings in both earlier tasks but reserves every guide edit for the last task. `AGENTS.md:52` makes a missing matching guide update a P1. Give each command or setting change its matching guide update in the same task, with the required files in scope.
    Gain 4, Work 2, Harm 3
    Disposition: keep Added skill.md, run-reference.md, and synced host guide files to every task that introduces or changes commands or settings.

12. Blocking: The task table skips functional checks for every user-visible change.
    Raise: Gate
    Case: normal use - setup, routing and cards reach review without anyone exercising the complete user flow.
    `plans/FORGE-SLACK-UX-2.md:80–82` marks every task `User-facing: no`. `src/forge/review.py:490–495` only requests the functional check for user-facing tasks. The preceding Slack story marks comparable commands, routing and cards user-facing at `plans/FORGE-SLACK-UX-1.md:74–76`. Classify the user-facing work accordingly and include its required approval evidence.
    Gain 4, Work 2, Harm 3
    Disposition: keep Marked all five user-visible tasks User-facing: yes and added the required Design: none (...) explanation matching FORGE-SLACK-UX-1.md.

13. Blocking: The plan omits the new managed background job from its moving-parts list.
    Raise: Moving part
    Case: normal use - a developer starts the listener detached and relies on Forge to manage its lifetime.
    `plans/FORGE-SLACK-UX-2.md:47–50,84` adds detached execution, a persistent log and PID tracking while declaring no new moving parts. `src/forge/slack.py:255–259` currently runs the listener in the foreground. Name the managed background listener under item 2 and explain that it reuses the existing listener to remove the separate terminal requirement.
    Gain 4, Work 1, Harm 2
    Disposition: keep Named the optional managed background listener process in both the summary line and the New moving parts line under Done-when 2, explaining it reuses the existing listener.

14. Advisory: Split: SETUP-NAMES → guided setup and addressing, then listener status.
    Raise: Plan gap
    `plans/FORGE-SLACK-UX-2.md:35–45,80` combines configuration and card addressing with a separately demonstrable live inbox query. `src/forge/slack_inbox.py:150–167,394–418` owns the session state and socket protocol. Put status with listener management and pin its response fields before background startup depends on them.
    Gain 3, Work 2, Harm 3

15. Advisory: Split: THREADS-SHARED → shared-channel routing and thread following.
    Raise: Plan gap
    `plans/FORGE-SLACK-UX-2.md:52–67,81` combines destination selection with a timed record of thread participation. `src/forge/slack_transport.py:110–150` selects destinations, while `src/forge/slack_inbox.py:522–585` handles delivery and buffering. Each outcome can be demonstrated independently. Establish the routing contract first, then test thread following against it.
    Gain 3, Work 2, Harm 3

16. Advisory: Split: CARDS-GUIDE → listener management and item cards.
    Raise: Plan gap
    `plans/FORGE-SLACK-UX-2.md:69–74,82` combines process management, repository history lookup and guide delivery. `src/forge/slack_post.py:230–275` already owns card creation independently of listener startup at `src/forge/slack_transport.py:182–201`. Keep lifecycle work with status, and ship each outcome's guide and tests alongside its implementation.
    Gain 3, Work 2, Harm 3

## Round 2

17. Blocking: Every task must prove item cards before the task that builds them.
    Raise: Gate
    Case: normal use - the first setup task reaches review.
    `plans/FORGE-SLACK-UX-2.md:27,110–114` assigns item 5 to all five tasks, but only the last task delivers pull request links and verified unblocked parts. `src/forge/review.py:477–486` passes every covered item to review, and `src/forge/templates/review.md:23–28` requires a P1 for each unmet item. Separate guide delivery from card enrichment and assign each outcome to the task that proves it.
    Gain 5, Work 2, Harm 4
   Disposition: keep - split Done when #5 (guide updates) from #6 (item-card enrichment); each part only covers the items it delivers and proves

18. Blocking: P1: `Design: none` covers a new guided setup flow.
    Raise: Gate
    Case: normal use - a developer follows the new interactive setup for the first time.
    `plans/FORGE-SLACK-UX-2.md:15,38–46` introduces prompts, verification, refusal paths and a teammate-sharing step. The existing command describes manual setup at `src/forge/slack.py:172–194`. This changes the user flow. `src/forge/templates/story.md:14–21` limits the design exemption to small changes that add no screen and change no flow. Supply the required design evidence before approval.
    Gain 4, Work 3, Harm 4
   Disposition: keep - terminal CLI only (no web UI, page, or visual screen; matches FORGE-SLACK-1 and FORGE-SLACK-UX-1); clarified the Design line and exact CLI prompt/output contract in the plan

19. Blocking: A saved Codex binding can deliver another project's messages to the wrong checkout.
    Raise: Security
    Case: normal use - a developer renames the first project's `main` session and assigns `main` to a second project sharing its channel, then restarts the listener.
    `plans/FORGE-SLACK-UX-2.md:69–76,112` checks uniqueness in the new configuration but leaves persisted bindings unchanged. `src/forge/slack_inbox.py:198–211` restores bindings by channel and session without checking their saved checkout against the current project. `src/forge/slack_inbox.py:123–125` resumes the saved thread in that old checkout. Reject a restored binding whose checkout no longer owns the session and prove this through restart.
    Adds work: verify saved binding ownership against the current project; F 2 x H 3 = 6; 2 x C = 4
    Gain 5, Work 3, Harm 4
   Disposition: keep - verify saved binding checkout matches the session's configured project on restore and prove through listener restart in SHARED-CHANNEL

20. Disputed keep 5: An outgoing handoff can restore the subscription that the receiving event clears.
    Raise: Plan gap
    Case: normal use - a coordinator sends an addressed handoff to another person through `forge-slack send`.
    `plans/FORGE-SLACK-UX-2.md:85,88` requires the sender to register every non-broadcast send and also clear its subscription when its bot addresses another person. `src/forge/slack_post.py:268–275` and `src/forge/slack_transport.py:67–99` handle these through independent paths. The result depends on which arrives last. Pin one ownership rule for outgoing handoffs and test both event orders. The proposed human-only handoff test misses this conflict.
    Gain 4, Work 3, Harm 3
   Disposition: keep - outgoing handoff clears via untrack_thread instead of tracking, eliminating any send-vs-event race; prove both event orders in THREAD-FOLLOW

21. Disputed keep 6: A broadcast inside an already tracked thread can leave the old subscription active.
    Raise: Plan gap
    Case: normal use - a coordinator invites everyone into an ongoing discussion using `forge-all`.
    `plans/FORGE-SLACK-UX-2.md:86–88` leaves clearing undecided and places `forge-all` behind `target is not None`. Both address patterns at `src/forge/slack_transport.py:14–15,110–124` produce a null target for broadcasts. Require unconditional clearing on a verified broadcast and test a previously tracked thread followed by a broadcast and an untagged reply.
    Gain 4, Work 2, Harm 3
   Disposition: keep - clear tracked thread unconditionally on any verified broadcast (forge-all or @everyone) and test tracked thread -> broadcast -> untagged reply

22. Disputed keep 10: The shipped item itself can remain unmerged when its dependents are announced.
    Raise: Not done
    Case: normal use - a coordinator sends a shipped notice before the local default branch contains the final prerequisite.
    `plans/FORGE-SLACK-UX-2.md:99–104` checks every *other* prerequisite but promises proof that both have merged. `src/forge/git/item_records.py:27–32` can check the shipped item too. Require every prerequisite, including the named item, to be verified merged before listing the dependent. Test the case where only the other prerequisite has merged.
    Gain 4, Work 2, Harm 3
   Disposition: keep - require every prerequisite including the shipped item itself to be verified merged before announcing Unblocks:, and test when only the other prerequisite is merged

23. Advisory: Unproven: item 2: status after a Slack disconnect and while messages are queued.
    Raise: Test
    `plans/FORGE-SLACK-UX-2.md:56–63` sets `connected` after startup but gives no rule for losing and restoring the connection. Its revised test checks only startup state and PID. `src/forge/slack_transport.py:186–195` enables automatic reconnection, and `src/forge/slack_inbox.py:161–165,544–552` holds live session and queue state. A permanently true connection flag and empty session counts would pass. Extend the lifecycle test to prove disconnect, reconnect, armed and bound sessions, queued counts and stopped status.
    Gain 3, Work 3, Harm 3

24. Advisory: Split: SETUP-NAMES → guided configuration and teammate addressing.
    Raise: Plan gap
    `plans/FORGE-SLACK-UX-2.md:37–52,110` still combines two independently demonstrable outcomes. Setup verifies credentials and writes the configuration. Name resolution and readable signatures change the existing send path at `src/forge/slack_post.py:230–267`. Separate their acceptance checks and ownership, with the first task pinning the shared configuration format.
    Gain 3, Work 2, Harm 3

## Round 3

25. Disputed keep 19: A reconnecting Claude session can still receive another project's messages.
    Raise: Security
    Case: normal use - a developer moves a session name to another project sharing the channel and restarts the listener while Claude remains open.
    `plans/FORGE-SLACK-UX-2.md:79–82` checks saved Codex bindings only. `src/forge/slack.py:120–131` automatically reconnects Claude using its previous channel and session without supplying the checkout. `src/forge/slack_inbox.py:405–417,455–467` accepts that registration. The old coordinator can receive the new project's messages. Apply the same ownership check to reconnecting channels and extend the restart test at `tests/test_slack_wake.py:608–628` to prove rejection after reassignment.
    Adds work: validate checkout ownership on channel reconnection; F 2 x H 3 = 6; 2 x C = 4
    Gain 5, Work 3, Harm 4
   Disposition: keep - must prove all: add a test that proves it

26. Disputed keep 20: A local handoff can erase the receiving coordinator's new subscription.
    Raise: Plan gap
    Case: normal use - one coordinator hands a thread to another session on the same laptop.
    `plans/FORGE-SLACK-UX-2.md:88–91` registers the receiving session when Slack delivers the handoff, but the sender subsequently issues `untrack_thread` with only the channel and thread timestamp. Both sessions share the inbox created at `src/forge/slack_transport.py:59–65`. If delivery happens first, the sender removes the new subscription. Limit removal to the previous session and prove that the receiving session wakes in both event orders. The test at line 96 checks only that the old session stays silent.
    Gain 4, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

27. Advisory: The documented reply command ends thread following during an ordinary conversation.
    Raise: Functional
    Case: normal use - a teammate asks a question, the coordinator answers, and the teammate replies without another mention.
    `src/forge/templates/run-reference.md:45,58` directs coordinators to address replies to the sender. `plans/FORGE-SLACK-UX-2.md:89–91` treats every such outgoing address as a handoff and clears the subscription. Distinguish an ordinary answer from a transfer of responsibility, and prove the full question, answer and untagged follow-up sequence.
    Gain 4, Work 3, Harm 3

28. Advisory: A delayed shipped card can credit the wrong prerequisite for unblocking a part.
    Raise: Functional
    Case: normal use - two prerequisites merge before their respective shipped notices are posted.
    `plans/FORGE-SLACK-UX-2.md:102–107` checks whether every prerequisite is merged now. Both notices can therefore claim the same dependent. `src/forge/git/item_records.py:27–32` establishes presence only, while `src/forge/story.py:936–940` already identifies when a task reached the default branch. Require evidence that the named item completed the prerequisite set, or omit the unverified claim.
    Gain 3, Work 3, Harm 3

29. Advisory: Split: ITEM-CARDS → card enrichment and installation compatibility.
    Raise: Plan gap
    `plans/FORGE-SLACK-UX-2.md:98–109,119` now defines two separately demonstrable outcomes. Card enrichment changes the send path at `src/forge/slack_post.py:230–275`. Installation compatibility concerns delivery across all five parts, checked through `tests/test_guide_loads_by_topic.py:9–29` and `tests/test_upgrade_to_installed_release.py:524–535`. Give the final compatibility check its own task covering item 6, leaving card enrichment responsible for item 5.
    Gain 3, Work 2, Harm 2
