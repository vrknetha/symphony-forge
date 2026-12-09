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

1. Reuse the saved review and valid local or GitHub check results for the same revision. Prove the following at the command boundary with the cases named in RETRY's Tests cell.
   - Retry the unfinished review with the selected reviewer when the provider explicitly reports temporary capacity or overload, or the error matches an existing network interruption marker. Use the existing retry limits. Keep automatic fallback and `review_backup` on their existing unreadable-body rules. If the selected reviewer or an already selected backup is still temporarily unavailable when its attempts end, leave the review pending. Unreadable output alone, an unsupported model, missing sign-in and permission or configuration refusals keep their existing handling.
   - Use the existing failed-job retry for a confirmed CI interruption in both close and land, including one unsharded `tests` job. Match the workerd pool crash in context, even when its log names a changed file. A bare WebSocket code or file path is insufficient evidence. A completed failing assertion or blocking review finding still follows the usual fix path. Keep the existing attempt limits. If the restart is slow, wait for its attempt on resume. If the retry limit is spent on confirmed interruptions, leave the check pending until a fresh matching run supplies evidence for that revision.
   - After a GitHub write fails with an existing network interruption marker, read the remote state before trying it again. Use the matching pull request, its current body or draft state, or the workflow run's status and attempt to tell whether creation, a body or draft update, or a failed-job rerun already took effect or is in progress. Reuse an accepted write. Retry within the existing limit only when a successful read shows it is still needed. For CI, apply the existing retry limit using GitHub's acknowledgement or the observed attempt for each affected run, so an accepted rerun cannot be repeated when another run is still missing. If the read is unavailable, leave the step pending. A bare HTTP 5xx response keeps its existing write refusal. Permission refusals give the action that resolves the permission problem.
   - Send confirmed interruptions through the existing pending-wait and runner retry paths. Close and land name the missing evidence and give the command that resumes it. A pending result opens no builder round and creates no immediate owner stop. The background runner and `forge land --all` use their existing bounded schedules. After retries end, report the pending step with its resume command. Verify recovery on the same code and reuse of completed evidence.
2. In the agent skill's Testing and prompt changes section, require three completed results for the same case, inputs and candidate revision. Keep completed results when a retry replaces an interrupted run and start a new set when the candidate changes. Check that the delivered guide clearly gives a pass for two passes and one ordinary miss, a failure for one pass and two misses, and a pending result for two passes with the third run missing.
3. In the same section, require clients to keep evidence of breaches of rules that must hold on every run. Check that the delivered guide tells a client to block a change with one confirmed breach and two passing runs, even when a wording comparison would clear a separate miss.
4. In the same section, require clients to pin the pull request's comparison revision and compare a judge-only wording miss using the same case, inputs, wording rule and judge rubric. Keep the raw results and the baseline evidence. Check that the delivered guide says a matching miss is discounted when applying the pass rule and cannot by itself open a builder round. A different baseline miss leaves the new miss counted, and an unavailable baseline keeps the decision pending until the comparison can run.
5. Use an installed candidate build to run the retry checks in a new repo and confirm the close, coordinator and settings guides it receives agree on pending CI, reviewer retries and fallback. Verify the delivered agent guide against items 2–4 in both host copies. Record what each part exercised with the installed build in its pull request's Functional check. After both parts merge, the release owner verifies the first release containing both is later than v1.2.59. In disposable repos, check setup and adoption supply the updated guides and an upgrade from the prior supported release installs the retry behavior and the guides. Record the version and results in the release evidence. The ordinary release cut owns the version bump and its release note.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RETRY | Retry missing evidence | Close and land resume the unfinished review, check or GitHub request for the same revision. Update the close, coordinator and settings guides and own the release proof in item 5. | 1, 5 | `src/forge/close.py`, `src/forge/close_remote.py`, `src/forge/checks.py`, `src/forge/land.py`, `src/forge/review_retry.py`, `src/forge/autoreview.py`, `src/forge/runner.py`, `src/forge/stops.py`, `src/forge/templates/close-reference.md`, `src/forge/templates/settings-reference.md`, `src/forge/templates/skill.md`, `.claude/skills/forge/close-reference.md`, `.claude/skills/forge/settings-reference.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/close-reference.md`, `.codex/skills/forge/settings-reference.md`, `.codex/skills/forge/SKILL.md`, `tests/test_land_checks.py`, `tests/test_land_recovers_routine_stops.py`, `tests/test_close_reruns_cancelled_ci.py`, `tests/test_close_backup_reviewer.py`, `tests/test_runner_keeps_work_moving.py`, `tests/test_mainonce_clash.py`, `tests/test_github_reads_survive_bad_answers.py` | Extend `test_close_reruns_cancelled_ci.py` and `test_land_checks.py` for CI; `test_land_recovers_routine_stops.py`, `test_close_backup_reviewer.py` and `test_runner_keeps_work_moving.py` for pending retries; and `test_github_reads_survive_bad_answers.py` and `test_mainonce_clash.py` for publication. Use the command cases below and the installed-build check in item 5. | | yes | |
| LIVE | Publish the live-case rules | The agents skill teaches client teams how to decide a live case, block an always-required rule breach and compare a judge-only wording miss before opening a builder round. | 2, 3, 4 | `src/forge/templates/skills/agents/SKILL.md`, `.claude/skills/agents/SKILL.md`, `.codex/skills/agents/SKILL.md`, `tests/test_agents_skill.py` | Extend `tests/test_agents_skill.py::test_1_new_and_existing_repos_get_the_agents_skill` to check that both delivered copies contain the required rules under the existing headings. Check the outcomes in items 2–4 against the delivered guide. | | yes | |

### RETRY command cases

- Extend `tests/test_close_reruns_cancelled_ci.py::test_3_checks_cancelled_again_after_the_rerun_go_to_the_worker` for exhausted confirmed cancellations. Add a `forge close` case in that file for a single `tests` job whose workerd pool crash log names a changed file, then passes on the existing failed-job retry. Extend `tests/test_land_checks.py::test_4_unrelated_failed_check_rerun_once` for the crash with a changed file in the log, a second confirmed runner loss, a slow restart, and a lost rerun response after GitHub accepted it. Preserve the assertion-failure controls and check that a denied rerun gives a permission action. Update the exhausted-cancellation expectation in `tests/test_land_recovers_routine_stops.py::test_1_cancelled_second_attempt_retries_once_and_other_stops_stay_red`.
- Extend `tests/test_land_recovers_routine_stops.py::test_3_review_fallback_requires_the_helpers_invalid_body_reason` to prove a temporary outage retries the selected reviewer and remains pending if it persists. Extend the capacity case in `tests/test_close_backup_reviewer.py::test_1_close_uses_the_named_backup_once` to check the pending result and preserve the mixed-error and completed-finding cases. Extend `tests/test_runner_keeps_work_moving.py::test_2_runner_checks_for_work_and_reloads_changed_code` with recovery from pending reviewer evidence, proving the runner retries before reporting an owner stop. Exercise the same pending result through `forge land --all` in `tests/test_land_recovers_routine_stops.py`.
- Extend `tests/test_github_reads_survive_bad_answers.py::test_4_read_retries_do_not_replay_a_pull_request_write` with a DNS failure after GitHub accepts creation. Keep the existing HTTP 502 case. Extend `tests/test_mainonce_clash.py::test_3_close_stops_after_github_refuses_one_pull_request_body_update` with DNS recovery, keeping the permission case. Use that file's draft pull request cases to prove an accepted draft change is reused after a lost response. Prove an unavailable verification read leaves the step pending with no repeat write.

New moving parts: none

## Notes

- ◪ The owner's request of 8 Dec 2026, from supermemory, records a workerd pool crash with WebSocket code 1009 and five land runs stopped by DNS. Match the pool crash evidence in context so a socket close code alone cannot hide a product failure.
- RETRY reuses close's saved evidence, the existing review fallback, the shared failed-job rerun and the runner's retry schedule. Keep the publication change at the pull request boundary and reuse the existing GitHub network error markers. `src/forge/close.py` is already at the 1,200-line limit. Use the existing close remote module for any publication recovery logic that would put close over the limit.
- Show the added retry cases failing on the old code for the expected reason, then passing after the change. The review case exercises the reviewer boundary, the CI case exercises GitHub's failed-job boundary, and the publication case checks that a lost response does not repeat a write that GitHub already accepted.
- The two parts have separate paths and can proceed independently. RETRY owns the retry passages in the close, coordinator and settings guides and syncs both host copies. Other started parts keep their edits to shared guidance. The release verification uses the current upgrade path.
- LIVE extends One job per test layer with the live-case verdict and hard breach rules, and A calibrated judge with a fallback with the baseline rule. Use `forge sync` to regenerate both tracked copies. The three-run rule applies to live model cases, and baseline comparison applies to judge-only wording misses. Ordinary deterministic tests keep their current cadence. Client teams apply the guide in their own live checks.

### Choices made while answering notes

- Use the same failed-job retry for single-job close and land. A changed file can appear in a crash log during normal test output, so classify a workerd pool crash from the surrounding message and let completed assertions take priority.
- Keep the existing retry limits. A slow restart remains pending while GitHub starts it. Once the allowed attempts have been interrupted, wait for fresh matching CI evidence on the same revision because another builder round cannot supply it.
- Retry confirmed reviewer outages with the selected reviewer and preserve the existing unreadable-body fallback and backup rules because those settings already govern who may review. Use the existing pending-wait handling and retry schedules so temporary outages can recover without an immediate owner stop.
- Use existing network markers for interrupted GitHub writes and verify remote state before repeating one. A bare HTTP 5xx retains the current refusal. Count a CI rerun only after acknowledgement or confirmation so a lost response cannot spend the retry incorrectly or cause a duplicate.
- Update the three shipped guides together because coordinators use all three to decide whether to resume a check or send it back to a builder.
- Extend the existing live testing and judge rules in place and check their required content in the delivery test. This keeps the review headings and rule counts stable and catches a guide that ships without the approved outcomes.

### Owner's answer

Which existing live check should Forge use first for the three runs and the wording comparison? I recommend one that already runs on a client pull request.

Owner answer (8 Dec 2026): Forge has no live checks of its own; they live in client apps. Build only the retry part (RETRY) in Forge's code. Deliver the two-of-three rule, the always-kept-rule breach block and the baseline wording comparison as rules in the agent testing guide Forge ships (the agents skill), so clients apply them in their own live checks. No new Forge live-check code (drop src/forge/live_evidence.py and its tests from LIVE; LIVE becomes a guide change).
