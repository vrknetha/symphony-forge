# Keep temporary failures from opening needless fix rounds

2 parts · Risks: none · New moving parts: none

## What changes for you

- Start by making close and land retry the missing step on the same revision when a reviewer, model, CI runner, or network fails. (From the owner's request on 8 Dec 2026.)
- Run each live case three times on the same revision and compare judge-only wording misses with the baseline before assigning a builder round. (From the owner's request on 8 Dec 2026.)

Design: none (both changes run in the existing close and land flow)

## Why

A workerd crash cost a client one fix round, and a DNS outage stopped five land runs with the message “fix the GitHub problem.” Run-to-run variation and wording misses can also send work back to builders without evidence of a regression.

## Done when

1. **A reviewer or model outage, CI runner crash, or network failure retries only the missing step and resumes after recovery without opening a builder round.**
2. **A live case passes with at least two passes from three completed runs on the same revision, provided none breached a rule that must hold on every run.**
3. **Any real breach of a rule that must hold on every run blocks the change, even if the other two runs pass.**
4. **Forge compares a judge-only wording miss with the baseline before assigning a builder round, and a miss already present in the baseline opens no round.**
5. **The change ships after v1.2.59, with the behavior available to new clients at setup or adoption and to existing clients on upgrade.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Keep verified reviews and checks for the same revision. Retry through the existing reviewer fallback, the failed CI job, or the failed GitHub request as applicable. Check whether a remote action took effect before repeating it. If the outage outlasts the immediate retries, leave the missing step pending for close or land to resume. A completed failing assertion or blocking review finding still follows the usual fix path. A permission or configuration error still names the action the owner can take. Prove this through close and land with a temporary reviewer or model outage, a workerd pool crash, and DNS loss during pull request publication. Check the revision, calls that repeat, completed checks that are reused, and whether a builder round opens. Update the existing retry checks where they expect a builder round for an ongoing outage.
2. Use three completed results for the same case, inputs and candidate revision. Keep completed results when a retry replaces an interrupted run, and discard results from earlier revisions when the candidate changes. Prove through the selected live check that two passes and one ordinary miss pass, one pass and two misses fail, and two passes with a missing third result remain pending.
3. Keep evidence of breaches of rules that must hold on every run. A confirmed breach blocks the change even with two passing runs. Prove the pull request remains blocked in that case and that wording comparison cannot clear the breach.
4. For a wording miss reported only by the judge, pin the pull request's comparison revision and compare the same case and wording rule using the same inputs and judge rubric. Keep the raw results and the baseline evidence. When the same miss is present in the baseline, disregard that wording miss when applying the pass rule. A new wording miss still counts, and an unavailable baseline leaves that decision pending. Prove through the live check and land that a matching miss opens no builder round, a different baseline miss leaves the new miss in the result, and an unavailable comparison can resume.
5. Include both parts in a release after v1.2.59. Run the command checks from an installed build in a new repo. Verify setup and adoption supply the updated guide and the supported upgrade installs the same code and guide. Record the version and the results in the release evidence. The ordinary release cut owns the version bump and its release note.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RETRY | Retry missing evidence | Close and land resume the unfinished review, check or GitHub request for the same revision. Owns the coordinator guide edits and the release verification after both parts merge. | 1, 5 | `src/forge/close.py`, `src/forge/close_remote.py`, `src/forge/checks.py`, `src/forge/land.py`, `src/forge/review_retry.py`, `src/forge/autoreview.py`, `src/forge/runner.py`, `src/forge/templates/close-reference.md`, `src/forge/templates/skill.md`, `.claude/skills/forge/close-reference.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/close-reference.md`, `.codex/skills/forge/SKILL.md`, `tests/test_check_evidence_retry.py`, `tests/test_land_checks.py`, `tests/test_land_recovers_routine_stops.py`, `tests/test_close_reruns_cancelled_ci.py` | `tests/test_check_evidence_retry.py::test_1_only_missing_evidence_retries` (parameterized for command paths without existing coverage). Update the affected retry cases in the other three named files. | | yes | |
| LIVE | Decide a live case from three runs | The existing pull request check applies the three-run rule, blocks breaches of rules that must hold on every run, and compares judge-only wording misses before land opens a builder round. | 2, 3, 4 | `src/forge/live_evidence.py`, `tests/test_live_case_evidence.py` | `tests/test_live_case_evidence.py::test_2_three_completed_runs_decide`, `tests/test_live_case_evidence.py::test_3_a_required_rule_breach_blocks`, `tests/test_live_case_evidence.py::test_4_a_baseline_wording_miss_opens_no_round` | RETRY | yes | |

New moving parts: none

## Notes

- ◪ The owner's request of 8 Dec 2026, from supermemory, records a workerd pool crash with WebSocket code 1009 and five land runs stopped by DNS. Match the pool crash evidence in context so a socket close code alone cannot hide a product failure.
- The existing reviewer fallback and required pull request check carry recovery. RETRY owns close and land. LIVE uses the same check status and the evidence already available to that check. Update only the retry guidance in the shared coordinator guides. The other started parts own their check selection, runner view, state, source guide and test setup edits.
- The three-run rule applies to live cases with a wording judge. Ordinary deterministic tests keep their current cadence. Prove the live decisions with controlled model responses in CI, then record one run using the selected real check in the pull request's Functional check.
- The plan starts with RETRY because its scope is independent of the live check. The agent testing guide describes live checks and judges, but this repo has no running wording check with a baseline to connect to LIVE. The proposed LIVE scope assumes an existing check with access to the candidate and comparison revisions. Name its exact path and confirm how it reuses completed runs before handing LIVE to a builder.

Owner answer (8 Dec 2026): Forge has no live checks of its own; they live in client apps. Build only the retry part (RETRY) in Forge's code. Deliver the two-of-three rule, the always-kept-rule breach block and the baseline wording comparison as rules in the agent testing guide Forge ships (the agents skill), so clients apply them in their own live checks. No new Forge live-check code (drop src/forge/live_evidence.py and its tests from LIVE; LIVE becomes a guide change).
