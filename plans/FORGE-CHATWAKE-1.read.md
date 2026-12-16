---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-03T02:46:01.699318+00:00
seconds: 39.11
read_hash: 7f534248c598b45af76c6c1ac9c9c7f9070c1583
round: 2
passed: yes
doc_seen: 7f534248c598b45af76c6c1ac9c9c7f9070c1583
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: d1888ec11fc13b6ad86c1ed24d1cb03aa7b9ba07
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

1. Blocking: Permanent repo-wide stop-reason deduplication suppresses later per-item owner stops and stalls `forge next --wait`
   Raise: Functional
   Done-when 1 and its builder details store reported stop reasons repo-wide in `runner.json` without the item label, test that "the same reason on another item" leaves `forge next --wait` waiting, and specify no clearing rule when stops resolve or any exception for per-item owner gates. In the current code, multiple normal-use stops produce identical reason text across separate items and rounds: every story ready for approval emits `"The plan is ready for your approval."` (`src/forge/planrun.py:108-109`, extracted without the story key in `src/forge/stops.py:249-253`), every story missing a screen design emits `"Can you add the screen design and link it in the plan?"` (`src/forge/planrun.py:119`), every manual stop emits `"You stopped this item."` (`src/forge/stops.py:224-225`), and every local test failure emits the same command string (`src/forge/close.py:61-62`). For human-merge PRs (`src/forge/repo.py:575`, `src/forge/land.py:290`, `src/forge/stops.py:268-269`), the plan also leaves unclear whether the PR URL is stripped (silencing every later ready PR) or kept (accumulating entries in `runner.json` without bound). Once Story 1's approval is reported, Story 2 finishing planning (or Story 1 after an amendment) matches the stored fingerprint, so the hook hides its details and `forge next --wait` never returns—and because Story 2 remains in `open_stops`, `wait_for_stop` (`src/forge/stops.py:204-213`) never reaches `"No work is left."` and waits indefinitely. Pin the lifecycle and scoping rule (for example, keep per-item approval/merge stops scoped to the item or clear reported fingerprints once no open stop still carries them).
   Case: normal use - a repo approves a second story, re-approves an amended story, or hits a previously resolved stop reason on a later item
   Gain 5, Work 2, Harm 3
   Disposition: keep Stops are now keyed by item and reason, approvals by story and plan content, and an item's keys clear when its stop clears.

2. Blocking: Runner failure recording does not pin which hold/retry paths emit failure notices or how they deduplicate with `stops.ended`
   Raise: Plan gap
   Done-when detail 1 asks `WAKE` to "record failed checks that hold an item and failures the runner has finished retrying" while keeping "Routine retry attempts and internal waits" quiet and reporting each failure once. In `src/forge/runner.py`, two separate paths hold an item on failed checks without calling `stops.ended`: `_held(lines)` for a failed default-branch full run (`src/forge/runner.py:602-604`, which does not start a repair fix) and `mainred.hold` for a failing default-branch test (`src/forge/runner.py:577-582`, `src/forge/mainred.py:91-128`, which does start a repair fix), while `schedule_repo_retry` (`src/forge/runner.py:497-504`) exhausts retries at the repo level with no item. A builder cannot tell which of those record a failure notice versus stay quiet as internal waits. Separately, `schedule_resource_retry` (`src/forge/runner.py:474-480`) and `schedule_item_retry` (`src/forge/runner.py:486-495`) already call `stops.ended`, which writes `data["told"][item]` (`src/forge/stops.py:414`). The plan does not state how a pending failure notice recorded on those same paths coordinates with `data["told"]` and reported-reason tracking so `forge next --wait` does not wake twice for one terminal failure (once for the failure notice and once for the open stop).
   Case: normal use - the runner exhausts retries on a failing item or hits a failed full run / default-branch test hold while a coordinator waits
   Gain 4, Work 1, Harm 2
   Disposition: keep The plan now names the three terminal failure paths and says retry stops report once through stops.ended.

3. Blocking: Task `WAKE` changes `forge next --wait` and the `Forge needs you` hook without updating `src/forge/templates/skill.md` in the same change
   Raise: Plan gap
   This repo's AGENTS.md Review rules require any change to a coordinator command or flow to update `src/forge/templates/skill.md` in the same change (P1 if missing). Task `WAKE` changes `forge next --wait` (returning on new stop reasons, merges, and failures), changes the `Forge needs you` hook (count plus new-stop details only), and updates `docs/commands.md`, but omits `src/forge/templates/skill.md` and its synced `.claude/skills/forge/SKILL.md` and `.codex/skills/forge/SKILL.md` copies, leaving all guide updates to `RUNNER`. Until `RUNNER` merges, `WAKE`'s pull request will leave `src/forge/templates/skill.md:197-206` contradicting the shipped hook and `--wait` behavior (still claiming the hook shows the full list and `--wait` "returns on the first new stop", which `tests/test_runner_wait_for_stop.py:129-130` asserts) and will be blocked at close under that review rule. Include `src/forge/templates/skill.md` and the synced `SKILL.md` files (already in `COORDINATOR_GUIDES` in `src/forge/task.py:18-21`) in `WAKE`'s Scope for items 1–2's wait and hook changes.
   Case: normal use - `WAKE` runs `forge close` as its own pull request before `RUNNER` starts and triggers the repo's P1 missing-guide review rule
   Gain 4, Work 1, Harm 2

   Disposition: keep WAKE's scope now includes skill.md and its two generated copies with the matching guide assertions.

## Round 2

No findings.
