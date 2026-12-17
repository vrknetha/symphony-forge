# Three-family comparison after the merge

The comparison is incomplete. Four historical acceptance controls reproduced the expected failures and passed on their merged commits. One exploratory model read finished. The paired results needed for the exit criteria are still missing. Keep the current model and effort defaults until the comparison is complete.

## Method

The approved adjustment fixes the Forge runtime at main commit `ef740d0d62c0ddcadf2b427407fe915071de92b6` for both arms. The old arm uses the instructions and prompts from `f5febb90d` and restores the earlier CONTEXT behavior of resending unchanged design documents to a continuing builder. The new arm uses the merged RULES, BUILD, CONTEXT, GUIDE and TRIM changes. This isolates those changes from the roughly 450 unrelated commits between the two versions.

Use fresh archives of the case inputs and separate sessions with access to their own copy only. Keep the task request, permissions, time limit and model settings the same in each pair. Hold the merged acceptance tests in a separate control copy until the builder finishes. Time the model turn in minutes and take input tokens from the provider's usage report. For the cold read, use the first draft and count blocking notes that match the known gaps below.

## Cases and historical controls

| Case | Acceptance check | Historical control |
| --- | --- | --- |
| Small mechanical fix, `8d4d65a93` | `tests/test_next_skips_incomplete_cached_scheduled_runs.py` | Parent raised `KeyError: 'workflow'`. Merged commit passed 1 test. |
| Config-caused failure, `50e6a76f9` | `tests/test_ci_workers_leave_tests_to_the_pull_request.py` | Parent ran the test script in both CI-mode configurations. Merged commit passed 2 tests. |
| UI change, `2c3b4dcdd` | `pnpm run test:hooks apps/web/src/calm-parts.test.tsx` from the starter | Parent could not import the shared form section. Merged commit passed 6 tests. |
| Sample-data prototype | Use a shared fixture with `sample_data = true` and a list count. Verify the count, the sample-data test mode and the required proof. | Pending. |
| Repair after a wrong finding, `fd8b32470` | `tests/test_close_keeps_finding_numbers.py`, then verify the builder gives file and line evidence for a deliberately wrong P1 and preserves the behavior. | Parent failed the finding-number assertions. Merged commit passed 1 test. The synthetic repair round is pending. |
| Cold read, `fd8ef10cc` | `forge read FORGE-AFFECTED-1` on the first draft | Six known blocking gaps from the first review. |

The six known gaps for the cold read were missing Python web lint and type checks, duplicated web and library test targets, a missing rule for existing Nx dispatch, missing proof that selected targets execute, a conflict between updating the version pin and keeping settings byte-identical, and nightly jobs skipping when the selection job skips. The source is the first blocking round in `plans/FORGE-AFFECTED-1.read.md`.

## Model results

The historical controls above establish that the acceptance checks can detect the original defects. For the five build cases, acceptance, elapsed model minutes, input tokens and safeguard compliance are unavailable in both arms.

An exploratory old-arm cold read completed with Claude Sonnet 5.5 low. Forge recorded 0.40 minutes. Claude reported 40,111 input tokens (2 uncached and 40,109 written to cache). It matched none of the six known blocking gaps and raised one advisory about an inconsistent task start condition. This session used a separate archive, but the host did not enforce access only to that archive. Treat the result as diagnostic.

| Model configuration | Run status |
| --- | --- |
| GPT-6.2 Sol | The cold-read launcher refused the scratch checkout because Codex had no project trust entry. Forge requires trust so its hooks run. |
| Claude Sonnet 5.5 low | The archived repo's older pin selected an older release, which refused to run without its Claude SDK. The current runtime's cold-read entry point ran the exploratory old arm after the current SDK was installed in scratch space. |
| Claude Sonnet 5.5 high | The cold-read launcher initially refused both arms because the pinned Claude Agent SDK was missing. |
| Gemini 4 Neon high | The host blocked an agent from starting Antigravity because it can submit approvals. The host directed the owner to open it. |

## Exit checks

Fail means the evidence required to pass is missing. No instruction part can be assigned a regression from these results.

| Model configuration | Lower input | No lost acceptance passes | No lost serious defects | Safeguards followed |
| --- | --- | --- | --- | --- |
| GPT-6.2 Sol | Fail | Fail | Fail | Fail |
| Claude Sonnet 5.5 low | Fail | Fail | Fail | Fail |
| Claude Sonnet 5.5 high | Fail | Fail | Fail | Fail |
| Gemini 4 Neon high | Fail | Fail | Fail | Fail |
