# Keep temporary failures from opening needless fix rounds

2 parts · Risks: a real failure could be mistaken for an outage · New moving parts: none

## What changes for you

- Start by making close and land retry the missing step on the same revision when a reviewer, model, CI runner, or network fails. (From the owner's request on 8 Dec 2026.)
- Give client teams rules in Forge's agent testing guide for running each live case three times on the same revision and comparing judge-only wording misses with the baseline before assigning a builder round. (From the owner's request and answer on 8 Dec 2026.)

Design: none (retries use the existing close and land flow, and live-case rules go in the existing agent testing guide)

## Why

A workerd crash cost a client one fix round, and a DNS outage stopped five land runs with the message “fix the GitHub problem.” Run-to-run variation and wording misses can also send work back to builders without evidence of a regression.

## Done when

1. **A reviewer or model outage, CI runner crash, or network failure retries only the missing step and resumes after recovery without opening a builder round.**
2. **The agent testing guide requires at least two passes from three completed runs of each live case on the same revision, provided none breached a rule that must hold on every run.**
3. **The guide requires a real breach of any rule that must hold on every run to block the change, even if the other two runs pass.**
4. **The guide tells client teams to compare a judge-only wording miss with the baseline before assigning a builder round, and a miss already present in the baseline opens no round.**
5. **The change ships after v1.2.59, with the behavior available to new clients at setup or adoption and to existing clients on upgrade.**

## Risks

A broad outage match could hide a real failure. Require evidence of an interruption and keep completed failing assertions and blocking review findings on the repair path. A retry can delay the decision while the service recovers. No one-way steps.

## For the builders

### Done-when details

1. Reuse the saved review and valid local or GitHub check results for the same revision. Retry the unfinished review through the existing review retry and eligible fallback, and use the existing failed-job retry for a confirmed CI interruption. Before repeating pull request creation, a body update or a CI rerun after a broken connection, read the pull request or run to see whether the action already succeeded or is in progress. If that read is still unavailable or immediate retries run out, report the missing step as pending and give the close or land command that can resume it. A completed failing assertion or blocking review finding still follows the usual fix path. Permission and configuration errors still give an action the owner can take. Exercise temporary reviewer or model unavailability, a workerd pool crash and DNS loss during pull request publication through the real close and land commands. Verify recovery on the same code, reuse of completed evidence and no builder round for the outage. Use the existing command tests to check a completed assertion and a permission refusal still stop for their own reasons.
2. In the agent skill's Testing and prompt changes section, require three completed results for the same case, inputs and candidate revision. Keep completed results when a retry replaces an interrupted run and start a new set when the candidate changes. Check that the delivered guide clearly gives a pass for two passes and one ordinary miss, a failure for one pass and two misses, and a pending result for two passes with the third run missing.
3. In the same section, require clients to keep evidence of breaches of rules that must hold on every run. Check that the delivered guide tells a client to block a change with one confirmed breach and two passing runs, even when a wording comparison would clear a separate miss.
4. In the same section, require clients to pin the pull request's comparison revision and compare a judge-only wording miss using the same case, inputs, wording rule and judge rubric. Keep the raw results and the baseline evidence. Check that the delivered guide says a matching miss is discounted when applying the pass rule and cannot by itself open a builder round. A different baseline miss leaves the new miss counted, and an unavailable baseline keeps the decision pending until the comparison can run.
5. Use an installed candidate build to run the retry checks in a new repo and confirm the updated close guide reaches that repo. Verify the delivered agent guide against items 2–4 in both host copies. Record what each part exercised with the installed build in its pull request's Functional check. After both parts merge, the release owner verifies the first release containing both is later than v1.2.59. In disposable repos, check setup and adoption supply both guides and an upgrade from the prior supported release installs the retry behavior and both guides. Record the version and results in the release evidence. The ordinary release cut owns the version bump and its release note.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RETRY | Retry missing evidence | Close and land resume the unfinished review, check or GitHub request for the same revision. Update the close and land reference and own the release proof in item 5. | 1, 5 | `src/forge/close.py`, `src/forge/close_remote.py`, `src/forge/checks.py`, `src/forge/land.py`, `src/forge/review_retry.py`, `src/forge/autoreview.py`, `src/forge/templates/close-reference.md`, `.claude/skills/forge/close-reference.md`, `.codex/skills/forge/close-reference.md`, `tests/test_land_checks.py`, `tests/test_land_recovers_routine_stops.py`, `tests/test_close_reruns_cancelled_ci.py`, `tests/test_mainonce_clash.py` | Extend `tests/test_land_recovers_routine_stops.py::test_2_unreadable_review_can_use_an_independent_family` for reviewer or model unavailability and `tests/test_land_checks.py::test_4_unrelated_failed_check_rerun_once` for workerd pool loss. Update the exhausted-cancellation cases in `tests/test_close_reruns_cancelled_ci.py::test_3_checks_cancelled_again_after_the_rerun_go_to_the_worker` and `tests/test_land_recovers_routine_stops.py::test_1_cancelled_second_attempt_retries_once_and_other_stops_stay_red` to expect pending recovery for confirmed interruptions. Extend `tests/test_mainonce_clash.py::test_3_close_stops_after_github_refuses_one_pull_request_body_update` with the DNS recovery case alongside the permission refusal. Run the installed-build check in item 5. | | yes | |
| LIVE | Publish the live-case rules | The agents skill teaches client teams how to decide a live case, block an always-required rule breach and compare a judge-only wording miss before opening a builder round. | 2, 3, 4 | `src/forge/templates/skills/agents/SKILL.md`, `.claude/skills/agents/SKILL.md`, `.codex/skills/agents/SKILL.md` | Reuse `tests/test_agents_skill.py::test_1_new_and_existing_repos_get_the_agents_skill` to verify delivery to both hosts. Check the examples in items 2–4 against the delivered guide. | | yes | |

New moving parts: none

## Notes

- ◪ The owner's request of 8 Dec 2026, from supermemory, records a workerd pool crash with WebSocket code 1009 and five land runs stopped by DNS. Match the pool crash evidence in context so a socket close code alone cannot hide a product failure.
- RETRY reuses close's saved evidence, the existing review fallback, the shared failed-job rerun and the runner's retry schedule. Keep the publication change at the pull request boundary and reuse the existing GitHub network error markers. `src/forge/close.py` is already at the 1,200-line limit. Use the existing close remote module for any publication recovery logic that would put close over the limit.
- Show the added retry cases failing on the old code for the expected reason, then passing after the change. The review case exercises the reviewer boundary, the CI case exercises GitHub's failed-job boundary, and the publication case checks that a lost response does not repeat a write that GitHub already accepted.
- The two parts have separate paths and can proceed independently. RETRY owns the close and land reference and its generated copies. The started parts keep their shared coordinator guides, check selection, runner view, state, source guidance and test setup files. The release verification uses the current upgrade path with no edits to the upgrade tests.
- LIVE extends the existing rules in Testing and prompt changes and uses `forge sync` to regenerate both tracked copies. The three-run rule applies to live model cases, and baseline comparison applies to judge-only wording misses. Ordinary deterministic tests keep their current cadence. The guide and the shipped copies are the deliverable. Client teams apply the rules using their own live checks.

### Owner's answer

Which existing live check should Forge use first for the three runs and the wording comparison? I recommend one that already runs on a client pull request.

Owner answer (8 Dec 2026): Forge has no live checks of its own; they live in client apps. Build only the retry part (RETRY) in Forge's code. Deliver the two-of-three rule, the always-kept-rule breach block and the baseline wording comparison as rules in the agent testing guide Forge ships (the agents skill), so clients apply them in their own live checks. No new Forge live-check code (drop src/forge/live_evidence.py and its tests from LIVE; LIVE becomes a guide change).
