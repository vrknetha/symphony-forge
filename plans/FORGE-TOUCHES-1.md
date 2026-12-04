# Measure how often work needs the owner

2 parts · Risks: none · New moving parts: none

## What changes for you

- Each pull request’s How it went section shows how many times a person stepped in and how long the item waited for the owner.
- The README results show the median number of human touches per story.

Design: none (the existing pull request and README summaries gain text, and the steps you follow stay the same)

## Why

Forge already records some owner waits and touches, but the records are incomplete. In Forge’s own results from 25 November to 3 December, owner waiting time was unknown for 137 of 181 merged pull requests.

## Done when

1. **Extend the existing item time record so each approval, owner answer, owner stop and human merge adds exactly one touch to the item.**
2. **How it went shows the touch count and time spent waiting for the owner, with missing historical data shown as unknown.**
3. **The README results script totals touches across each story and its parts and reports the median across stories with complete counts.**
4. **New client repos get this at setup and existing client repos get it on upgrade to the next release.**

## Risks

Risks: none

## For the builders

### Done-when details

1. **Record the touch where Forge accepts the action.** Count a valid plan approval on the story. Count answers accepted through the question hooks, the plan runner's committed owner reply, a cold-read or review decision, and an answer that resolves an open worker question through `forge work --note` or its named answer command. Count `forge stop` once per item it stops, including `--id`, and count a confirmed human merge once on the merged part or fix. Keep stable action identities from the hook, question, stop or pull request so a replay, repeated poll or overlapping answer path cannot add another touch. Treat an approval submitted through a question tool as one approval. Unanswered questions, refused actions, repeated stops with no new stop, and automated answers, pauses and merges add zero. Use actual merge evidence and the existing `Forge-merged` marker on the merge commit to identify Forge merges, including when the owner and Forge use the same GitHub account. A merge with insufficient evidence stays unknown. Save story-level touches with the existing story record carried with the approved plan. Carry fix history on promotion to a story part and count each event once. Keep the existing `forge next` touch reporting working.

2. **Publish counts and waits through the existing pull request history.** Put `Human touches: <count>` or `Human touches: unknown` in the managed `How it went` section. A count covers the pull request's own item. Story planning touches belong to the story record. Keep `waiting for the owner` with the duration derived from the recorded waits. Use the confirmed merge time to end a wait for the owner to merge. Report unknown when history cannot establish the value, and use zero when the record establishes zero. Preserve touch evidence in the existing history through handoff, publication and compaction. Replaying local events or refreshing a published summary from another checkout must preserve its count.

   When a person merges on GitHub, reuse the merged pull request detection in `doctor.tidy_finished`, which the background runner calls after it sees a merge and `forge next` calls during its usual scan. Fetch `number`, `body` and `mergedAt` in the existing `_cleanup_prs` query and carry them with the state and head through `_finished`. For a tracked part or fix, give `close._refresh_record` the current body, number and merge time for the `MERGED` pull request whose branch and head match the worktree. Refresh before removing the worktree, including when local changes already keep it in place. If any required field is missing, skip the edit. Keep the worktree for the next cleanup pass if a field is missing or publication fails. Use the same refresh that `forge merge` uses, so the merge time closes the wait and the pull request identity prevents a second touch on a replay.

   Prove the default GitHub merge path in the runner's existing human-merge test using a pull request with text outside the managed `How it went` section. Compare the description before and after the edit and check that all text outside that section stays the same. Check the published body for exactly one additional touch and a wait ending at the GitHub merge time. Check that a missing body skips the edit and that both missing data and a failed update keep the worktree for retry through `forge next`. Check that repeated refreshes preserve the final count. Prove the Forge merge and historical unknown through the existing close and merge history tests. Use an actual published summary as the input example for the README parser.

3. **Report the story median for the existing nine-day UTC window.** Use stories whose last approved part merged in the window. Resolve each part from the landed plan and exact task branch, including keys and part names with hyphens. Use the story record for planning touches and the managed pull request summaries for part touches. Treat a part's count as unknown unless the summary's `Merged:` time matches GitHub's `mergedAt`, so a summary saved before the merge cannot enter the median. Look up any required part that merged before the window. Sum the story count once plus one count per merged part. Include a story in the median only when all approved parts are matched to their merged pull requests and every count is known. Include valid zeros. Keep fixes, open parts and fork pull requests out of the story sample. If a completed story has an unknown, missing or ambiguous count, exclude it from the median and show the sample size so readers can see the coverage. Use a dash when there is no median. Exercise the existing script entry point with multiple complete stories, a cross-window part, an incomplete count, a numeric count from a summary saved before the merge and an empty sample. Keep the script's existing cycle-time and review-round results and its rewrite limited to `Results so far`.

4. **Ship with the normal setup and upgrade.** Freshly started items in a new client repo and in an existing repo after the next release upgrade record touches from the start. Work that started before tracking keeps any measured wait evidence and shows unknown for an unproven count. Use the existing setup and release paths, with no new option or historical data conversion. Document what both groups get in the shipped Forge guide. Exercise a new client repo through setup and an actual item start. Run the existing installed-release upgrade journey and prove the older-record display through the pull request history test.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RECORD | Show touches and owner wait in pull requests | Record accepted actions in the existing history and show them in `How it went` after setup or upgrade. | 1, 2, 4 | `src/forge/approval.py`, `src/forge/story.py`, `src/forge/planrun.py`, `src/forge/task.py`, `src/forge/worker.py`, `src/forge/owner_choices.py`, `src/forge/machine.py`, `src/forge/stops.py`, `src/forge/close.py`, `src/forge/doctor.py`, `src/forge/time_records.py`, `src/forge/owner_touches.py`, `src/forge/templates/skill.md`, `tests/test_next.py`, `tests/test_runner_plans_a_story_to_approval.py`, `tests/test_owner_decides_at_the_round_limit.py`, `tests/test_recorded_wait_and_resume_times.py`, `tests/test_runner_answers_builder_questions.py`, `tests/test_runner_builds_a_started_fix.py`, `tests/test_runner_moves_approved_work_to_merge.py`, `tests/test_fresh_clone_preserves_time_history.py`, `tests/test_folded_history_keeps_review_count.py` | Extend the hook, plan runner and cold-read command checks for accepted decisions and retries. Extend the pull request history journeys for an owner answer, stop, Forge merge and unknown history. Extend `test_runner_builds_a_started_fix.py` and its shared GitHub fixture to check publication after a GitHub merge, preservation of the rest of the description, no edit when the body is missing, and replay through `forge next`. Check that an automatic answer adds zero, and that a fresh clone and folded history retain the published count. Run `test_upgrade_to_installed_release.py` and the two required `test_rules.py` checks. | none | yes | |
| RESULTS | Show the median in the README | Refresh `Results so far` from complete story and part counts using the release script. | 3 | `scripts/refresh_readme_results.py`, `README.md`, `tests/test_readme_results_refresh.py` | Extend `test_readme_results_refresh.py` through the script entry point with the RECORD output, story counts, older parts, missing data, a count saved before the merge and an empty sample. Run the two required `test_rules.py` checks. | RECORD | yes | |

New moving parts: none

## Notes

- `src/forge/time_records.py` already reconstructs owner waits and carries history in the pull request. Extend that record. The old `touches` field used by `forge next` does not establish complete coverage for historical items. Keep the existing 1,200-line limit when adding capture and publication code.
- RECORD owns the shared output line and the persisted story count contract. Use a nonnegative integer when the story count is complete and a missing count when it is unknown. Prove that a story's count reaches the landed plan record so RESULTS can read it from the default branch after the story worktree is gone.
- The default branch already contains `scripts/refresh_readme_results.py`, its test and the README results section from commit `8c637e4ba`. Start RESULTS from a base that includes that refresh. `README.md` is a checked-in output of that script and belongs only to RESULTS.

### Choices made while answering notes

- Refresh the pull request when the existing cleanup path sees a GitHub merge. The runner and `forge next` already use this path, so the owner can keep merging on GitHub.
- Refresh before worktree removal and keep the worktree if the update fails. This gives the next cleanup pass the same history to retry from.
- Require the summary's merge time to match GitHub's before using its count in the README. A count published before the merge can still be a number while missing the final touch.
- Fetch the pull request number, body and merge time in the existing cleanup query. Using the same result keeps the edit tied to the confirmed branch and head without another GitHub request.
- Skip the edit and keep the worktree when required pull request data is missing. A later cleanup can retry with the full description and the same local history.
