# Three-family comparison after the merge

The comparison is incomplete. Four historical acceptance controls reproduced the expected failures and passed on their merged commits. Four exploratory Claude reads finished. At high effort, the new prompt missed the nightly workflow gap that the old prompt found. The full comparison still needs isolated model runs. Keep the current model and effort defaults until the comparison is complete.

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

The Claude runs used the current Forge cold-read entry point and its pinned SDK in scratch space. For this case, the only template read by the entry point was `cold-read.md`, which changed in RULES. Each run had a separate archive and session. The host did not enforce access only to that archive, so these results are exploratory.

| Cold-read arm | Elapsed minutes | Uncached input | Cache writes | Cache reads | Total input | Known blocking gaps found |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Claude Sonnet 5.5 low, old | 0.40 | 2 | 40,109 | 0 | 40,111 | 0 of 6 |
| Claude Sonnet 5.5 low, new | 0.52 | 6 | 29,783 | 92,969 | 122,758 | 0 of 6 |
| Claude Sonnet 5.5 high, old | 2.13 | 16 | 60,929 | 402,833 | 463,778 | 1 of 6, nightly jobs skip when their required selection job skips |
| Claude Sonnet 5.5 high, new | 1.73 | 14 | 56,170 | 328,819 | 385,003 | 0 of 6 |

Elapsed minutes come from Forge's read records. Input totals sum all three SDK input categories across the model turn. Match only notes that block under Forge's gate and identify the same gap. The old high-effort arm mentioned the Python web lint and type checks in an advisory, so it did not count that gap. The new high-effort arm found missing Python API checks, a distinct gap.

The low-effort read used more total input with the new prompt. The high-effort read used less and missed the known nightly workflow gap. Both observations belong to the RULES cold-read prompt comparison. Repeat in isolation before deciding whether to repair or revert RULES.

| Model configuration | Run status |
| --- | --- |
| GPT-6.2 Sol | The cold-read launcher refused the scratch checkout because Codex had no project trust entry. Forge requires trust so its hooks run. Cold-read minutes, input and defect recall are unavailable. |
| Claude Sonnet 5.5 low | Both exploratory reads finished. |
| Claude Sonnet 5.5 high | Both exploratory reads finished. |
| Gemini 4 Neon high | The host blocked an agent from starting Antigravity because it can submit approvals. The host directed the owner to open it. Cold-read minutes, input and defect recall are unavailable. |

## Exit checks

Fail means the evidence required to pass is missing or the exploratory run observed a loss. The observations above identify which part to check in a follow-up.

| Model configuration | Lower input | No lost acceptance passes | No lost serious defects | Safeguards followed |
| --- | --- | --- | --- | --- |
| GPT-6.2 Sol | Fail | Fail | Fail | Fail |
| Claude Sonnet 5.5 low | Fail | Fail | Fail | Fail |
| Claude Sonnet 5.5 high | Fail | Fail | Fail | Fail |
| Gemini 4 Neon high | Fail | Fail | Fail | Fail |
