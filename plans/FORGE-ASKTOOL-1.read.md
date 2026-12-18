---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-18T13:09:45.731061+00:00
seconds: 83.0
read_hash: 21089b5444ee05da2157a64569a80b062d6f2f1d
round: 2
passed: yes
doc_seen: 21089b5444ee05da2157a64569a80b062d6f2f1d
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 37147058fc6808d69f3a1784c82f32188787eac0
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a2892b-cdad-73d3-ac0b-be894821585a
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
read_bar: narrow
run_started_at: 2026-12-18T13:08:22.599922+00:00
run_ended_at: 2026-12-18T13:09:45.589298+00:00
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

1. Blocking: Slack delivery does not prove that the owner answered.
   Raise: Security. `plans/FORGE-ASKTOOL-1.md:45,49` treats a missing sender session as evidence of a human reply. `src/forge/slack_transport.py:560–570,579–591` delivers some bot messages under their owner's identity without a sender session. `tests/test_slack_wake.py:787–813` explicitly proves this. The human allowlist at `src/forge/slack_transport.py:102–110` also includes teammates. Require a human event from an authorized decision-maker and test both refusal cases.
   Case: normal use - A teammate's bot replies “accept” in a tracked thread and Forge accepts it as the owner's choice.
   Gain 5, Work 2, Harm 4
   Disposition: keep - must prove CAPTURE: Record Slack resolve receipts only when not is_bot and sender == config["user_id"], and prove both a bot message without sender_session and a teammate human message are rejected.

2. Blocking: A Slack answer can resolve the wrong stop.
   Raise: Security. `plans/FORGE-ASKTOOL-1.md:49` accepts a choice unless it explicitly names another open item. `src/forge/slack_transport.py:666–674,711–720` routes broadcasts and thread replies to project sessions. A bare “accept” can therefore match several pending stops. Require evidence identifying exactly one stop and refuse ambiguous replies.
   Case: normal use - Two reviews are waiting and an answer intended for one dismisses the other's findings.
   Gain 5, Work 3, Harm 4
   Disposition: keep - must prove ENFORCE: Require a Slack reply to uniquely identify one open stop (rejecting broadcasts, bare choice-only replies, and replies matching zero or multiple open stops) and prove an ambiguous reply with two open reviews is refused.

3. Blocking: The host exchange does not uniquely identify the decision.
   Raise: Security. `plans/FORGE-ASKTOOL-1.md:47` permits a title mention alone and requires a matching conversation only in Antigravity. `src/forge/review.py:407–418` derives display names from ordinary prose, and `src/forge/git/transport.py:478–483` shares records across worktrees. Two fixes can have identical titles and options. Require a unique match to the pending stop and reject conflicting identifiers or ambiguous matches.
   Case: normal use - Two coordinators have similarly named fixes open and one consumes the other's answer.
   Gain 5, Work 3, Harm 4
   Disposition: keep - must prove ENFORCE: Match every host exchange against all pending stops using runtime, active session (ANTIGRAVITY_CONVERSATION_ID / CODEX_THREAD_ID), hook worktree item, and explicit identifiers, and prove conflicting identifiers and ambiguous duplicate-title stops are refused.

4. Blocking: The verified switch choice can run a different builder.
   Raise: Not done. `plans/FORGE-ASKTOOL-1.md:35,47` verifies “Switch to <Other>” against `switch`. `src/forge/close.py:139–140,737–739` allows `--tool` to override that destination. `tests/test_item_builder_choice.py:153–185` exercises the override. Bind verification to the actual destination and prove a different destination is refused.
   Case: normal use - The owner selects “Switch to Codex” and the coordinator records `--resolve switch --tool antigravity`.
   Gain 5, Work 2, Harm 3
   Disposition: keep - must prove ENFORCE: Bind stuck-stop switch verification to the resolved destination builder (including --tool overrides) and prove selecting "Switch to Codex" is refused for --resolve switch --tool antigravity while selecting "Switch to Antigravity" succeeds.

5. Blocking: Recording the answer can prevent the owner’s split or narrow choice from succeeding.
   Raise: Functional. `plans/FORGE-ASKTOOL-1.md:43–47` retains `_touch` and consumes the exchange before committing. `src/forge/approval.py:612–622` writes the current item's tracked state without committing it. `src/forge/task.py:102–116` refuses a split or narrow operation when the task or story checkout has uncommitted changes. Record the exchange without dirtying those checkouts and preserve the answer through a refused attempt.
   Case: normal use - A coordinator asks from the task checkout, receives “Split” and immediately runs the printed command.
   Gain 5, Work 3, Harm 3
   Disposition: keep - must prove ENFORCE: Skip _touch worktree writes for resolve-eligible exchanges (storing only under .git/forge/resolve-exchanges/) and consume the exchange only after commit succeeds, proving a Split choice from a task checkout succeeds immediately and a refused resolve attempt preserves the answer for retry.

6. Blocking: Mandatory Codex questions contradict the accepted host interaction decision.
   Raise: Not done. `plans/FORGE-ASKTOOL-1.md:7,26,38` requires the interactive tool for every decision. `docs/decisions/0061-host-native-human-interaction.md:24–31` requires ordinary chat for necessary decisions in Codex Default mode. `src/forge/approval.py:59–67` already distinguishes Plan Mode from typed approval. Reconcile the new requirement with the accepted decision and state which route applies when the host prohibits the tool.
   Case: normal use - A Codex Default-mode coordinator receives a mandatory review decision and cannot follow both instructions.
   Gain 5, Work 2, Harm 3
   Disposition: keep - asked the owner to choose between accepting a verified typed reply in Codex Default chat (matching Decision 0061 and plan approval) or requiring the question tool / terminal / Slack fallback in Codex Default mode; will lock the chosen Codex Default-mode route before Round 2.

7. Blocking: Not done: Native worker handback omits the question-tool instruction.
   Raise: Not done. `plans/FORGE-ASKTOOL-1.md:36,65` omits `src/forge/native.py` from the display sites and Scope. `src/forge/native.py:636–652` stores the raw worker question and prints it directly during handback. Apply the formatter to that output and cover a native handback with options.
   Case: normal use - A native builder returns two choices and the coordinator receives only plain text.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove PROMPTS: Apply ask_tool.format_worker_question when printing native worker handback questions in src/forge/native.py without mutating saved wait text, and cover a native handback with options.

8. Blocking: Saved stuck questions can instruct the next coordinator to use the wrong host.
   Raise: Plan gap. `plans/FORGE-ASKTOOL-1.md:35` adds the instruction when creating the stop and repairs only older stops missing the line. `src/forge/close.py:689–691,740–747` saves and reuses the question, and `src/forge/nextstep.py:1076–1081` prints that saved text. Keep the saved question independent of the host and select the tool when displaying it.
   Case: normal use - Claude creates a stuck stop and a Codex coordinator picks it up later.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove PROMPTS: Keep state["stop"]["question"] host-independent in close.stuck_stop and append the active host's question-tool instruction at display time in close, nextstep, and stops, proving a stop saved under one host renders the active host's tool when viewed from another host.

9. Blocking: The required stuck-worker test will fail in PROMPTS.
   Raise: Plan gap. `plans/FORGE-ASKTOOL-1.md:35,65,75` inserts a line between the choices and next command and requires the existing test to pass. `tests/test_stuck_worker_asks.py:36–40,75–80` compares exactly the last five lines. Add that test file to PROMPTS and update the expected output to include the new instruction.
   Case: normal use - The first part implements its specified output and fails its required checks.
   Gain 4, Work 1, Harm 2
   Disposition: keep - must prove PROMPTS: Include tests/test_stuck_worker_asks.py in PROMPTS and update its trailing-line expectation to include the appended host question-tool instruction so all required checks pass in PROMPTS.

10. Blocking: Unproven: item 3: Resolving a stop that existed before upgrade.
    Raise: Test. `plans/FORGE-ASKTOOL-1.md:56–59` promises support for legacy stops without timestamps. `tests/test_upgrade_to_installed_release.py:887–891,994–999` creates both the fix and its review stop after upgrading. That test passes even if every pre-upgrade stuck stop fails. Carry an outstanding stop without `at` through the existing upgrade test and resolve it afterward.
    Case: normal use - A client upgrades while an older stuck-worker decision is waiting.
    Gain 4, Work 2, Harm 3
    Disposition: keep - must prove ENFORCE: Carry a pre-upgrade stuck-worker stop without an "at" timestamp through tests/test_upgrade_to_installed_release.py and verify that after upgrade it displays the host question-tool instruction, refuses unverified resolve, and succeeds after a real forge hook approval exchange.

11. Blocking: Split: VERIFY → record verified answers and enforce resolution.
    Raise: Plan gap. `plans/FORGE-ASKTOOL-1.md:41–59,66` combines three host integrations, Slack receipt capture, enforcement in three commands, terminal fallback, changes to existing test helpers and client delivery across seven production files and eighteen test files. Recording eligible answers and enforcing their use are independently demonstrable outcomes. Put capture and its contract first, then enforcement and upgrade coverage.
    Case: normal use - One builder must complete every integration and rewrite existing resolution tests before the verification change can pass independently.
    Gain 4, Work 2, Harm 3
    Disposition: keep - split VERIFY into CAPTURE (host and Slack recording into bounded .git/forge/resolve-exchanges/) and ENFORCE (deterministic resolve verification, fallbacks, existing test updates, and client init/adopt/upgrade delivery) so each part has one demonstrable outcome and 4 hand-edited production files.

12. Advisory: The plan adds an unbounded store of questions and answers.
    Raise: Moving part. `plans/FORGE-ASKTOOL-1.md:43–49,68` declares no new moving parts while introducing two persistent record directories for completed questions, human Slack messages and consumed markers. It specifies no removal rule. `src/forge/approval.py:612–622` currently records only the action identity for ordinary questions. Name the store and limit retained content to what resolution and replay protection need.
    Gain 3, Work 3, Harm 3

## Round 2

13. Blocking: An earlier answer can override the owner's corrected choice.
    Raise: Security. `plans/FORGE-ASKTOOL-1.md:50,59–62` accepts any matching unconsumed answer after the stop began. It does not settle conflicting answers for the same stop. `src/forge/close.py:161–171` dismisses findings when acceptance succeeds. Require the latest eligible answer for that stop to govern and prove an earlier conflicting answer cannot authorize resolution.
    Case: normal use - The owner initially accepts a review, then requests another round before the coordinator records the choice.
    Gain 5, Work 3, Harm 4
   Disposition: keep - must prove all: add a test that proves it

14. Disputed keep 3: Claude Code answers can cross coordinator sessions.
    Raise: Security. `plans/FORGE-ASKTOOL-1.md:59,100` specifies active session checks for Codex and Antigravity but omits Claude Code. `src/forge/native.py:161–168` already identifies Claude chats through `CLAUDE_CODE_SESSION_ID`. Two Claude sessions viewing the same pending stop satisfy the new unique-item check. Bind Claude exchanges to the active session and prove another session cannot consume them.
    Case: normal use - A second Claude coordinator records an answer supplied in the first coordinator's chat.
    Gain 5, Work 2, Harm 4
   Disposition: keep - must prove all: add a test that proves it

15. Blocking: Slack history catch-up can make an old answer appear fresh.
    Raise: Security. `plans/FORGE-ASKTOOL-1.md:50,54,62` does not specify whether Slack freshness uses message time or capture time. `src/forge/slack_transport.py:757–760,979–985` delivers historical messages through the same route as live messages, with a different event identifier. Use the original Slack timestamp for freshness and the channel and message timestamp for replay identity. Prove a recovered message predating the current stop is refused.
    Case: normal use - The listener reconnects after a new review stop and retrieves the owner's acceptance of an earlier round.
    Gain 5, Work 2, Harm 4
   Disposition: keep - must prove all: add a test that proves it

16. Advisory: Checkout identity conflicts with the client sign-off target.
    Raise: Functional. `plans/FORGE-ASKTOOL-1.md:51–53,59–60` requires the hook's checkout item to match the stop. `src/forge/approval.py:625–632` returns the fix name, while `src/forge/records.py:459–467` identifies the stop as `client-signoff`. `tests/test_proto_signoff.py:125–130` creates that sign-off in a differently named fix. Distinguish the checkout containing the decision from the decision's target and test both hooks from that checkout.
    Gain 4, Work 3, Harm 3

17. Disputed keep 4: The interactive prompt never offers the non-default builder required by the success test.
    Raise: Plan gap. `plans/FORGE-ASKTOOL-1.md:42,59,65` requires exact option labels with one switch destination and successful selection of Antigravity. `src/forge/close.py:28,737–739` never selects Antigravity as that destination. The proposed test helper can manufacture an option the owner never sees. Specify how the interactive prompt offers the alternative and test resolution using its actual displayed options.
    Gain 4, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

18. Advisory: Worker questions cannot use the promised Codex typed confirmation format.
    Raise: Not done. `plans/FORGE-ASKTOOL-1.md:7–8,18,43,52` promises a typed confirmation line for worker choices but restricts the parser to six stop-resolution verbs. Worker options can contain arbitrary text and use `forge work --note` at `src/forge/nextstep.py:1085–1087`. Clarify that ordinary worker answers use their displayed labels in chat and reserve the typed resolve syntax for `--resolve` decisions.
    Gain 3, Work 1, Harm 3

19. Advisory: Formatting worker questions breaks existing checks that compare their original text.
    Raise: Functional. `plans/FORGE-ASKTOOL-1.md:43` appends instructions to displayed questions while preserving stored text. `src/forge/stops.py:1012–1017` requires an exact match against the original question before attempting a source-backed answer. `src/forge/owner_choices.py:244–248` also matches the original text to calculate waiting time. Preserve both behaviors and test a worker question with options through `forge next`.
    Gain 3, Work 3, Harm 3
