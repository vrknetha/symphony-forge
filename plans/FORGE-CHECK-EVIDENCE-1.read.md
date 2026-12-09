---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-09T06:25:20.697116+00:00
seconds: 68.897
read_hash: 96e57ec80a3217f95b9b04a17751398efb5d6e4e
round: 2
passed: yes
doc_seen: 96e57ec80a3217f95b9b04a17751398efb5d6e4e
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: d87c12ea78c7df7340fedd1cb94af3a51d6bceea
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice:
loop_reason:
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

1. Blocking: Unproven: item 1: `forge close` never retries a single-job workerd crash, `land._rerun` rejects logs naming a changed file, and existing land tests still open a builder round on exhausted runner loss
   Raise: Plan gap
   `src/forge/checks.py:607-622` (`_rerun_cancelled`) only retries `cancelled` runs and failed jobs named `test group \d+ of \d+`; on a single-group repo (`tests`, the default from `forge init`), a workerd pool crash finishes with `conclusion == "failure"`, so `forge close` skips `_rerun_cancelled` and fails immediately with `Next: forge work <item>` (`src/forge/checks.py:682`). Only `forge land` calls `land._rerun` (`src/forge/land.py:290, 396-436`), and RETRY's Tests cell only extends `tests/test_land_checks.py::test_4_unrelated_failed_check_rerun_once`, which runs `forge land` and never `forge close`. Inside `land._rerun`, `src/forge/land.py:420-421` (`_names(logs, changed)`) blocks the retry whenever the CI log mentions any changed file path (which Vitest/pytest normally prints before a workerd crash, while `test_4` uses a synthetic log naming no changed file). In addition, `tests/test_land_checks.py:183-209` (`_fails_again`, `_attempt_never_rises`) and `src/forge/land.py:403, 414` still expect a builder `FIX_ROUND` after a second runner-loss failure or slow restart, contradicting Done-when 1 ("without opening a builder round") and RETRY's pending-recovery updates to `test_close_reruns_cancelled_ci.py::test_3` and `test_land_recovers_routine_stops.py::test_1`.
   Case: normal use - A client repo with a single `tests` check hits a workerd pool crash during `forge close` or hits a second interrupted attempt during `forge land`; `close` directs the user to `forge work` and `land` opens a builder round while `test_4_unrelated_failed_check_rerun_once` passes.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove RETRY: Close retries a single `tests` job after a confirmed workerd crash with a changed file in its log, and land leaves a slow restart or exhausted interruption pending without opening a builder round.

2. Blocking: Plan gap: Reviewer unavailability fallback and pending-stop runner retries contradict existing tests and leave `stops.py` outside Scope
   Raise: Plan gap
   `src/forge/autoreview.py:140-155` retries `at capacity|overloaded` only when `retry_capacity=True`, which `src/forge/review_retry.py:265` sets only for Codex (not Claude or Antigravity), and `src/forge/review_retry.py:290-297` switches to `fallback_family` or `review_backup` only when `"invalid body"` is in `reason` (and in `first_reason` for `review_backup`). Two existing tests pin this restriction: `tests/test_land_recovers_routine_stops.py:129-136` (`test_3_review_fallback_requires_the_helpers_invalid_body_reason`) asserts `"output could not be read"` does not switch, and `tests/test_close_backup_reviewer.py:37-76` (`test_1_close_uses_the_named_backup_once`, `"mixed"` and `"capacity"`) asserts mixed errors do not switch and backup capacity failure stops with `"Backup reviewer Codex did not finish"`. The plan does not pin which unavailability markers trigger retry/fallback (versus permanent failures or sign-in refusals in `src/forge/autoreview.py:207-210`) or whether `review_backup` switches on unavailability. Moreover, the Notes say RETRY reuses the runner's retry schedule, yet `src/forge/land.py:346` prints `Stopped: {item} needs you.` for every refusal except `checks.REFUSALS["wait_ended"]`, causing `src/forge/runner.py:606-632` to park the item for the owner when stderr does not match `runner._transient` (`src/forge/runner.py:284-286`), `src/forge/stops.py:100` (outside RETRY's Scope) still records any refusal other than `wait_ended` and questions in `runner.json`, and `forge land --all` (`src/forge/land.py:798`) only retries `cannot lock ref` and `repo.NETWORK`/`no_github`.
   Case: normal use - A reviewer or model outage exhausts retries during a background runner `land` run or under `review_backup`; either existing fallback tests fail or the runner parks the item for the human instead of retrying.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove RETRY: A confirmed reviewer outage retries the selected reviewer under the existing limits and stays pending through the runner and `land --all`. The unreadable-body rules still govern fallback and backup selection.

3. Blocking: Unproven: item 1: Check-before-retry for `pr create` and `gh run rerun` conflicts with `test_4_read_retries_do_not_replay_a_pull_request_write` and has no named test
   Raise: Plan gap
   Done-when details 1 require reading the pull request or run before repeating pull request creation, a body update, or a CI rerun after a broken connection, and reporting pending recovery if the read is unavailable or immediate retries run out. Currently `src/forge/close.py:1020-1022` (`pr create`) and `src/forge/close.py:511, 1034` (`pr ready`) raise raw `CalledProcessError` on network loss (and `src/forge/close.py:977` calls `_gh(..., "pr", "edit", ...)` outside `_publish`), while `tests/test_github_reads_survive_bad_answers.py:129-135` (`test_4_read_retries_do_not_replay_a_pull_request_write`) fails `pr create` with `HTTP 502: Bad Gateway` and asserts `len(client.gh_calls("pr", "create")) == 1` and `"HTTP 502: Bad Gateway" in done.stderr`; the plan does not settle whether `pr create` check-before-retry matches only `repo.NETWORK` or also HTTP 5xx. For CI reruns, `src/forge/land.py:426` touches the per-head rerun marker before calling `_restart`, and `src/forge/land.py:568-570` returns `"gh"` on any `gh run rerun` failure without checking whether the rerun started; both `src/forge/land.py:432` and `src/forge/checks.py:647` handle `"gh"` by falling through to `Checks failed -> forge work` (opening a builder round). RETRY's Tests cell only extends `tests/test_mainonce_clash.py::test_3_close_stops_after_github_refuses_one_pull_request_body_update` (which exercises `pr edit` on an already-open PR), leaving broken connections on `pr create` and `gh run rerun` unproven.
   Case: normal use - DNS drops after GitHub accepts `pr create` or `gh run rerun`; `close` fails without checking `pr list` (or breaks `test_4` on HTTP 502), and `land._restart` returns `"gh"` after marking the head so `land` opens a builder round while `test_mainonce_clash.py::test_3` passes.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove RETRY: A fresh read after a network interruption reuses accepted GitHub writes, including pull request creation and CI reruns. An unavailable read leaves the step pending and HTTP 502 alone keeps the existing refusal.

4. Blocking: Gate: Delivered coordinator guides contradict the new retry rules because `skill.md` and `settings-reference.md` are omitted from RETRY's Scope
   Raise: Gate
   `src/forge/templates/settings-reference.md:218-222` states that fallback applies only after `"an unreadable finding body on its second attempt"` and that `"A second failure sends the item to forge work."` `src/forge/templates/skill.md:130-132` similarly states that Forge tries another reviewer family or `review_backup` only after `"two unreadable reviews"` / `"two unreadable replies"`. Both directly contradict Done-when 1 and the updated `close-reference.md`. RETRY's Notes omit shared coordinator guides, yet `src/forge/task.py:18-21, 731` already exempts `COORDINATOR_GUIDES` (`src/forge/templates/skill.md` and its synced host copies) from Scope overlaps, and this repo's Review rules mark a missing matching update in `src/forge/templates/skill.md` as P1.
   Case: normal use - After RETRY merges, coordinators reading `skill.md:130-132` and `settings-reference.md:218-222` still see that a second CI failure sends the item to `forge work` and fallback applies only to unreadable finding bodies, contradicting `close-reference.md` and tripping the repo's P1 guide rule.
   Gain 4, Work 1, Harm 2
   Disposition: keep - must prove RETRY: The close, coordinator and settings guides delivered by the installed build agree on the pending CI outcome, reviewer retry and existing fallback rules.

5. Blocking: Unproven: item 2: LIVE reuses `test_1_new_and_existing_repos_get_the_agents_skill` unchanged, leaving items 2–4 untested and conflicting with its hardcoded 60-rule count
   Raise: Test
   `tests/test_agents_skill.py:60-84` (`test_1_new_and_existing_repos_get_the_agents_skill`) only verifies byte equality between `src/forge/templates/skills/agents/SKILL.md` and both host copies plus six existing terms, and hardcodes `assert len(rules) == 60`, `assert sum(... "**Must.**") == 55`, and `assert sum(... "**Should.**") == 5` (`tests/test_agents_skill.py:76-78`). LIVE omits `tests/test_agents_skill.py` from Scope and reuses `test_1` unchanged, so the named test already passes on `main` even if none of the rules for Done-when items 2–4 exist in the delivered guide. In addition, `src/forge/templates/review.md:409-411` tells reviewers to report broken Must rules as `Agents: <the rule's heading>`, so adding dedicated `###` rules under `## Testing and prompt changes` (`src/forge/templates/skills/agents/SKILL.md:414-445`) breaks `test_1`'s hardcoded counts unless `tests/test_agents_skill.py` is in LIVE's Scope and extended to assert the delivered rules for items 2–4.
   Case: normal use - LIVE ships `agents/SKILL.md`; reusing `test_1` unchanged passes even if items 2–4 are omitted or incomplete, and fails on the hardcoded 60-rule assertion if LIVE adds dedicated rule headings under Testing and prompt changes.
   Gain 4, Work 1, Harm 2
   Disposition: keep - must prove LIVE: The delivery test verifies the required live-case rules in both host copies under the existing headings, which preserves the rule counts.

## Round 2

No findings.
