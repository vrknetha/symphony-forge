---
reader: codex (gpt-6.1-terra)
read_at: 2026-12-06T03:57:38.218490+00:00
seconds: 533.374
read_hash: d46fa4594c1294ca2ab4f099f3ee28cb88bfcf87
round: 3
passed: yes
doc_seen: d46fa4594c1294ca2ab4f099f3ee28cb88bfcf87
spec_seen: b74ed799f55756511e271f76fb337ed337451f57
notes_seen: c3bc6cf5d22935d971a8d6c6e8bf63bd9902cc09
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a248cc-2696-7fc2-afa7-3df24908004f
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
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

1. Blocking: Trap: the new `SubagentStop` usage hook picks up the shared generator's fail-closed `|| exit 2`. For this event, exit 2 stops the subagent from ending (item 2).
   Raise: Plan gap. `src/forge/sync.py:96-97` wraps every host hook as `forge hook <name> || exit 2' || exit 2`. Decision 0038 requires this "portable fail-closed" form for every future hook. NATIVE says to install the hook "through sync" from "the shared generator", so it gets the same wrapper.
   For `PreToolUse`, a blocking exit is the point. For `SubagentStop`, Claude Code reads exit 2 as "don't stop" and sends stderr back to the subagent. Any nonzero exit therefore keeps the subagent running and spending tokens. That includes a Python error on an unexpected transcript line, a pin refusal, or a missing `.forge/hooks.sh`.
   The hook also fires for every subagent in every Claude session in the repo, not only Forge's native rounds. `forge doctor` (`src/forge/doctor.py:715-728`) runs each registered hook with a sample payload that has no agent fields.
   The plan says to keep "unknown usage when the host cannot supply… a count". It never states that this hook must always exit 0, and no NATIVE test checks the exit status for a malformed transcript or for an unrelated agent.
   Case: normal use - a Claude Code update changes the transcript's usage shape, or a user's own Explore subagent stops in a synced repo, and the hook exits nonzero.
   Gain 4, Work 1, Harm 3
   Disposition: keep - must prove NATIVE: The background hook lets subagents finish even when the shared launcher returns 2. The doctor sample, unrelated agents and unreadable usage exit successfully.

2. Blocking: Unproven: item 4: no rule says where native Claude runs get their billing basis, so native runs on a sign-in plan fall to "unknown" instead of "on plan".
   Raise: Plan gap. Done-when detail 1 says "Read the active billing mode from the provider or the actual invocation… Allow plan, API key or unknown". For a native Claude round there is no Forge invocation, and the `SubagentStop` payload has no billing field. The repo has no billing detection anywhere today: `apiKeySource`, `account/read` and "billing" have no matches in `src/forge`. The only `claude auth status` call is a sign-in check in `src/forge/box_ssh.py:63`.
   The spec counts at least 67 of 96 reviewed items as native Claude builds, so this is the main run type. A builder following the plan can mark every native receipt "unknown" and still pass NATIVE's tests (`tests/test_tools_native_work.py`, `tests/test_tools_native_reads.py`), which check no billing. Spec acceptance 3 ("a plan-login run shows its tokens and 'on plan'") would then go unmet for most items.
   Case: normal use - a developer on a Claude plan runs native builds, and the board shows "unknown" billing with no "on plan" and no estimate.
   Gain 4, Work 2, Harm 2
   Disposition: keep - must prove PUBLISH: A native Claude Code run with confirmed plan billing shows its tokens and “on plan” in the pull request without a dollar amount. Uncertain billing stays unknown.

3. Advisory: Split: NATIVE → "Claude Code stop hook, its install on init and sync, and handback matching" and "Codex child usage replay for native work and reads".
   Raise: Plan gap. NATIVE covers two separate host mechanisms. One is a transcript reader that counts each response once, sets a baseline for resumed agents and matches stop and handback in either order, plus hook install across `githooks.py`, `sync.py`, `cli.py` and `.claude/settings.json`. The other is a new `thread/resume` replay client with a trusted baseline. Its Scope lists seven production files plus a new module, so it is likely well over the plan's own "around 400 changed lines". Both halves wait only on HEADLESS and share no file except `codex_turn.py`.
   Gain 2, Work 1, Harm 1

4. Advisory: Split: PUBLISH → "Keep grouped usage through folding and refresh (3, 6)" and "Dated rate table and cost calculator (4)".
   Raise: Plan gap. PUBLISH covers three Done-when items at once. It holds the grouped aggregation in `item_usage.py`, folding with a dedupe boundary and open attempts, legacy coverage, and the refresh/publish merge rules in `time_records.py` (1,161 of 1,200 lines). It also holds a cited, dated rate table with a calculator that separates complete, partial, unavailable and "on plan" results, plus skill updates. That likely exceeds about 400 changed lines. The rate table and calculator touch none of the time-record files, so they can be built separately and joined before STORY.
   Gain 2, Work 1, Harm 1

## Round 2

5. Blocking: Unproven: item 3: a large token total makes the whole pull request time record unreadable.
   Raise: Data loss. [time_records.py](/src/forge/time_records.py:771) rejects every JSON number above 315,360,000, and its [record reader](/src/forge/time_records.py:824) then returns no record. The plan adds grouped token totals to that record without a test for this limit. Existing saved runs include more than 23 million cached tokens in one run.
   Case: normal use - 15 similar runs in one model, activity and billing group total 345 million cached tokens. A fresh clone cannot read the saved time or usage record; a refresh can replace it with incomplete history.
   Gain 4, Work 2, Harm 4
   Disposition: keep - must prove PUBLISH: A fresh clone reads a folded group with 345 million cached tokens and retains its time, exact token total, estimate and coverage after refresh. Token counts have their own range because routine totals can exceed the duration limit.

6. Blocking: Unproven: item 3: a late background hook can leave the final story read out of the saved snapshot.
   Raise: Data loss. The new hook runs in the background and may spend up to five seconds checking billing. [Claude Code](https://code.claude.com/docs/en/hooks#run-hooks-in-the-background) continues without waiting. [native.py](/src/forge/native.py:422) hands the result to [story.py](/src/forge/story.py:494), which commits the read notes. The planned tests do not require the hook to finish after that commit.
   Case: normal use - the coordinator hands back the last passing read before its hook finishes. The count reaches the local log afterward, but the committed snapshot available to a fresh clone can omit it.
   Gain 3, Work 2, Harm 4
   Disposition: keep - must prove STORY: When the final Claude Code read commits before its hook finishes, the existing approval commit captures the late receipt and a fresh clone shows it once. If the hook never reports, approval completes with usage marked unknown.

7. Advisory: Unproven: item 1: headless Claude helper attempts can be absent from the receipts.
   Raise: Test. [worker.py](/src/forge/worker.py:1025) supplies helper agents to the Claude SDK, but [claude_turn.py](/src/forge/claude_turn.py:23) drops each response’s usage and parent identifier. HEADLESS calls for the structured result, while NATIVE matches session offers and handbacks. The listed tests can pass with one combined result and no receipt for an SDK helper.
   Gain 3, Work 3, Harm 3

8. Advisory: Unproven: item 6: upgrade can miss counts kept only in older turn logs.
   Raise: Test. [codex.py](/src/forge/codex.py:728) keeps turn counts separately, while [time_records.py](/src/forge/time_records.py:562) reads run-end events. The [confirmed spec](/docs/specs/item-cost.md:32) identifies 16 cold reads whose turn logs had counts that their run records lacked. The planned upgrade test does not name that case; it can pass using older run-end counts while those reads remain unknown.
   Gain 3, Work 2, Harm 3

## Round 3

9. Blocking: Unproven: item 3: a story read after its parts start can be lost from the finished story.
   Raise: Data loss. Forge permits an already approved story to be read again, as [this test](/tests/test_story_reads_limit_done_when_items.py:82) shows. [Task start](/src/forge/task.py:580) copies the notes when it creates each part; it does not update already-started parts. The [finished-story board](/src/forge/board.py:717) reads the notes on the default branch. The plan tests a late receipt before approval, but does not cover a later read whose snapshot remains on the story branch.
   Case: normal use - all parts have started, then a change to the story’s risks needs another read without a new approval. When the parts merge, a fresh clone can miss that read’s recorded usage.
   Gain 3, Work 4, Harm 4
   Disposition: keep - must prove all: add a test that proves it

10. Disputed keep 5: an older pinned checkout can overwrite the enlarged record.
    Raise: Data loss. [Forge runs a checkout’s pinned release](/src/forge/repo.py:1001), and [close refreshes an already merged pull request](/src/forge/close.py:208) before updating the branch. The older release’s [record reader](/src/forge/time_records.py:824) still rejects the newly allowed 345 million token total; its refresh can replace the structured record with partial local history. The new test uses the upgraded reader and does not exercise this older writer.
    Case: normal use - one developer upgrades and publishes the total, then another closes the merged item from a checkout still pinned to the earlier release.
    Gain 4, Work 4, Harm 4
   Disposition: keep - must prove all: add a test that proves it
