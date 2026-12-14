# Make Forge pull requests easier to read

1 part · Risks: none · New moving parts: none

## What changes for you

- Every Forge-generated pull request leads with a plain-English Summary, What changed, and Verification.
- Readers can expand one Forge run details section to see How it went, wait and resume timestamps, token counts, the Proof list, and Before coding.

Design: none (only the wording and grouping in existing pull requests change)

## Why

Forge opens pull requests with Why and Done when, then publishes review and run records without a concise account of what the branch actually changed or which checks passed.

## Done when

1. **Draft and refreshed pull requests lead with the three requested sections, use concrete changes from the branch and available builder report, and accurately report review and check results with zero additional model calls.**
2. **The requested run details stay in one collapsed HTML section after refresh, both hidden Forge comments remain readable, and the board reads old and new pull request bodies.**
3. **Forge and new, adopted, and upgraded client repos get the new format automatically on macOS, Linux, and Windows.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Capture the first GitHub create and later edits for a story part and a fix. Summary explains the outcome in everyday words. What changed describes actual edits against the branch base, excluding inherited work and Forge bookkeeping. Use relevant wording from the current builder report when available. Fall back to meaningful commit subjects and changed files if absent, stale or uninformative. Test a branch that differs from the plan and report. Keep identifiers, hashes and logs out of the summary. Check existing model call counts through refresh.
   Verification names review and check outcomes separately. Exercise running, blocked, skipped and clean reviews, failed local tests, waiting or failed CI and a successful retry. Keep blockers and checks due after merge visible. A clean review, a builder claim or missing evidence cannot establish a pass. Replace stale results when the branch changes.
2. Publish one closed `<details>` with `<summary>Forge run details</summary>`. Include How it went, recorded wait and resume times, token counts, Proof list, Before coding, functional evidence and any folded findings. Keep current Why and Done when below the lead, including amendments. Refresh an old opening and repeat close, history refresh and merge without duplicating sections or changing handwritten notes. Include missing proof or functional evidence so history replacement cannot consume the closing tag.
   Compare board history and totals from equivalent old and new bodies. Preserve the Forge block markers and readable `forge:history` and `forge:time-record` comments when present. Respect missing-history recovery. Exercise the 65,536-byte limit with multibyte text and a merge trailer. Shorten prose without cutting tags, losing blockers or corrupting records.
3. Use the shared publisher and file-based UTF-8 GitHub writes. Forge and clients at init, adoption or upgrade get the format on their next publication without setup or record conversion. Run the new-repo command cases in Linux CI and on the current host. Check that non-ASCII text survives UTF-8 `--body-file` writes on create and edit. Leave execution on other systems to separate host checks. Run existing adoption and installed-release upgrade checks unchanged. Keep old-body coverage at the reader boundary.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| BODY | Publish a readable pull request | Drafts and updates explain actual changes and verified results. One expandable section keeps run evidence through merge. The board reads both formats in Forge and client repos. | 1, 2, 3 | `src/forge/close.py`, `src/forge/pr_block.py`, `src/forge/time_records.py`, `src/forge/worker.py`, `src/forge/native.py`, `src/forge/templates/brief.md`, `tests/test_close.py`, `tests/test_fix_forge_s_pull_requests_and_status_output.py`, `tests/test_close_refreshes_pull_request_contract.py`, `tests/test_review_block_reads_clean_or_lists_blockers.py`, `tests/test_runner_builds_a_started_fix.py`, `tests/test_handback_writes_proof_list.py`, `tests/test_stack_close.py`, `tests/test_pull_request_body_limit.py`, `tests/test_merge_history_preserves_notes.py`, `tests/test_pr_usage_summary.py` | Extend `test_close.py` and `test_fix_forge_s_pull_requests_and_status_output.py` for opening text, fallback and calls. In `test_handback_writes_proof_list.py`, follow `forge handback` through `forge close`. Verify What changed includes wording unique to the original report after the commit reminder and proof commit. In `test_stack_close.py`, check that What changed includes the child edits and excludes parent and merged default-branch edits. Check reported changes in `test_runner_builds_a_started_fix.py`, amendments and retries in `test_close_refreshes_pull_request_contract.py`, findings in `test_review_block_reads_clean_or_lists_blockers.py`, refresh and legacy notes in `test_merge_history_preserves_notes.py`, board totals in `test_pr_usage_summary.py` and oversized writes in `test_pull_request_body_limit.py`. Run existing wait, board, adoption and upgrade checks. | FORGE-ITEMTIME-1/CI, FORGE-DB-BOUNDARIES-1/DELIVERY | Yes | |

New moving parts: none

## Notes

Ruling: Keep one publisher change - draft creation immediately republishes the same body. Both writes need the same review, size and history rules. Estimate six hand-edited production files and about 400 changed lines, including about 160 new test lines using existing command fixtures.

Ruling: Wait for the edits to close.py and the shared builder brief - both paths have active owners. Correct the brief's reference to Before coding in the summary. No builder step changes. Leave check, review, merge, coordinator guide and upgrade test edits with their current owners.

Ruling: Reuse the existing worker handoff - worker completion and native handback see final text before close. Retain only relevant change wording tied to the reviewed work in existing local state if needed. Keep private conversations out of pull requests. No new report requirement.

Builder must prove that history-only edits preserve the fold. The history matcher can run to the end marker and the size limiter currently drops the history comment before shortening details. Keep formatting in pr_block.py to respect the module limit. Run both required rule checks each round.

### Choices made while answering notes

- Keep support for all three systems. Limit pull request checks to Linux and the current host because the three-system workflow covers other commands. UTF-8 create and edit checks exercise the shared publisher without changing that workflow.
- Reuse the native handback case because the background runner never handles the commit reminder in an interactive session. Wording unique to the report distinguishes it from the commit fallback.
- Reuse the stacked close case because it already separates the child's edits from two sources of inherited changes.
- Keep report handling within the 1,200-line module limit by sharing logic in `pr_block.py`. Replace the brief wording in place and run `tests/test_prompt_template_byte_limits.py` because the brief is near its 48,000-byte limit.
