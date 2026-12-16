# Reduce unnecessary coordinator wake-ups

2 parts · Risks: no one-way changes · New moving parts: saved chat notification state in the runner record

## What changes for you

- Coordinator chats hear about new reasons that work stopped, merges, and failures.
- The runner handles routine builds and close checks and picks an independent reviewer when the configured reviewer’s family helped build the change.

Design: none (the existing wait command and chat hook change what they report, and the runner uses the existing review step)

## Why

One client coordinator measured about 1,020 calls and 260 million input tokens in eight hours, mostly from wake-ups that only reported work was still running. The wait tracks changes to item state rather than whether a stop reason is new to the repo, and the hook repeats the full list when it changes.

## Done when

1. **One `forge next --wait` reports every currently unreported stop, merge and failure together. Unchanged progress and stops already reported leave it waiting, including across restarts.**
2. **The Forge needs you hook shows the total open stop count and details only for new stops. Plain `forge next` still shows the full list.**
3. **When the configured reviewer’s family helped build an item, the runner uses an available family that did not build it. If none is available, it reports the blocker.**
4. **The shared guide leaves routine background `forge land` and `forge close` to the runner, and coordinators can stay in the same chat.**
5. **New client repos get the behavior and guide at setup, and existing client repos get both on upgrade.**

## Risks

There are no one-way changes. A repeat stop still appears in plain `forge next`. Waiting uses the runner’s local view, so a remote merge can be reported after Forge sees it. Older installs did not keep a repo-wide history of what chats had seen. A reason still open at upgrade can be shown once as tracking starts.

## For the builders

### Done-when details

1. Give the wait and hook one record of reported stop reasons in the repo’s existing `runner.json`. Key each reported stop by the item and the reason shown to the owner, including the actual question or refusal. Distinguish approvals by story and approved plan content. Ignore next commands and changes such as a new commit or worker round. Remove an item's reported keys when its stop clears, so a later stop on that item reports again. Keep the current parking signature for runner retries. A reason shown by either chat entry point counts across chats, linked worktrees, and process restarts. Use the existing runner record lock and atomic write when marking a reason reported. Show unseen reasons already open when the wait starts, including stopped parts that have yet to start.

   Detect merged Forge items from newly landed item records on the locally known default branch. Save the last checked commit so merges between waits still count. Begin at the current commit on first use and skip unrelated commits. Report all newly observed merges before advancing past them. Use the existing runner completion paths to record failed checks that hold an item and failures the runner has finished retrying. Report a terminal failure as one entry: the failed default-branch full run that holds items (`runner.py` `_held`), the failing default-branch test hold that starts a repair (`mainred.hold`), and repo-level retries that ran out (`schedule_repo_retry`). Item and resource retries that end in an owner stop through `stops.ended` report once as that stop, not again as a failure. Report each failure once, including after the runner exits or clears the item’s stop. Routine retry attempts and internal waits stay quiet. Report pending results before `No work is left.` When there is no work and no pending result, keep that reply. Tests exercise a new reason, two stories with the same approval wording, a revised plan, the same item's stop after restart, a changed question, a mixed batch, concurrent readers, a merge after the folder is gone, and a terminal failure that survives a restart. Keep the existing check that the wait makes no GitHub calls.

2. Keep the `Forge needs you` hook on its existing host events. At chat start show the total of all open stops when there are any. On later shell commands show updates when the count changes or an unreported reason appears. Include the item and next step for unreported reasons only. Stay quiet only when the count is unchanged and there is nothing new to report. Deliver pending outcomes at supported hooks on hosts without a background wait. Remember the last count in the existing per-chat record. Tests exercise Claude Code and Codex hook output, Antigravity’s startup output, a count that includes a stop another chat already saw, and an unchanged shell command. Plain `forge next` continues to show every open stop and does not mark reasons as reported. Keep existing hook skips for workers and non-Forge folders.

3. In the runner’s close path, use the effective explicit reviewer choice from the repo, clone, or item. Check the current builder and all earlier builder families using the item’s Git history. If the selected reviewer built any round, reuse the existing family eligibility and sign-in checks to choose the first available independent family. Pass that choice to the actual review for this attempt. Leave saved choices and the implicit default as they are. If there is no eligible family, use the runner’s owner-stop path to explain the conflict and how to resolve it. Keep manual `forge close --reviewer` checks in force. Exercise the real runner through close with stubbed tools, showing which family actually runs. Cover a conflict from an earlier round and the no-alternative stop, which must prevent review and merge and reach `forge next --wait`.

4. Update the shipped guide and agent instructions to leave ordinary background builds and close checks to the runner. Keep one `forge next --wait` active where the host supports that existing pattern, and restart it in the same coordinator chat after a result. After `No work is left.`, wait for new work before restarting. Explain the full list on demand, each host’s existing hook limits, and explicit manual recovery. Above half context, the guide and hook suggest a handover; the owner may continue in the same chat. Keep owner approvals. Update the worker brief’s reviewer instructions to match the runner and manual close paths.

5. Use the existing setup and upgrade paths to ship the change. A fresh client gets the new behavior and generated instructions for both guides. An existing client gets the running code from the new release and refreshed instructions through the existing upgrade sync. Read older runner records with the new fields absent and keep saved pauses, reviewer and merge choices, and hook registrations. Use the existing installed-release upgrade check for guide delivery and the fresh-client setup and sync checks for generated text and preservation.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| WAKE | Report new reasons and outcomes | The wait returns for useful results, and the hook counts all stops with details only for new reasons. | 1, 2 | `src/forge/stops.py`, `src/forge/runner.py`, `src/forge/nextstep.py`, `docs/commands.md`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_runner_wait_for_stop.py`, `tests/test_owner_list_reaches_chats.py` | Update the wait and hook command tests for shared reporting, restarts, merges, failures, the full list, and host delivery. Ship the wait and hook guide changes, generated copies and matching guide assertions with WAKE. | | Yes | |
| RUNNER | Keep routine work with the runner | The runner selects an independent reviewer or reports a blocker, and both new and upgraded clients get the updated instructions. | 3, 4, 5 | `src/forge/close.py`, `src/forge/roles.py`, `src/forge/review_retry.py`, `src/forge/templates/skill.md`, `src/forge/templates/brief.md`, `src/forge/templates/adapters/AGENTS.md`, `AGENTS.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_runner_moves_approved_work_to_merge.py`, `tests/test_runner_wait_for_stop.py`, `tests/test_owner_list_reaches_chats.py` | Add runner review and blocker cases in `test_runner_moves_approved_work_to_merge.py`. Update the wait-guide and init/sync assertions. Run `test_personal_review_choice.py`, `test_item_reviewer_choice.py`, and the existing `test_upgrade_to_installed_release.py`. | WAKE | Yes | |

New moving parts: reported reason fingerprints, the last checked landed commit, and pending failure notices in the existing runner record (1, 2).

## Notes

- Keep the existing polling cadence and desktop notices. The chat wait reads local state, and the hook uses the hosts’ existing delivery points. An idle chat still cannot be woken by a host hook.
- The client’s eight-hour figures describe the reported case. The regression checks count command and hook outputs for the same stops and routine progress. Token savings remain unmeasured.
- Both parts run `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small` alongside their command tests. Reuse the installed-release upgrade case for guide delivery without adding another earlier-release fixture.
