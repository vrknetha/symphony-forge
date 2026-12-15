---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-15T13:47:49.707436+00:00
seconds: 297.965
read_hash: e2a4ffbb7fbab8bcc5b17600fa6088e58dda28ab
round: 1
passed: no
doc_seen: e2a4ffbb7fbab8bcc5b17600fa6088e58dda28ab
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a279f1-1d16-71b0-a559-210f2b7425b3
session:
loop_choice:
loop_reason:
read_bar: narrow
run_started_at: 2026-12-15T13:42:51.571092+00:00
run_ended_at: 2026-12-15T13:47:49.451617+00:00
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
