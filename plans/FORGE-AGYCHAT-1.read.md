---
reader: antigravity (gemini-4-neon)
read_at: 2026-11-30T09:39:20.415982+00:00
seconds: 123.052
read_hash: 8a4161182dc96a4f20b087b7601ecefb0a9c94b5
round: 3
passed: yes
doc_seen: 8a4161182dc96a4f20b087b7601ecefb0a9c94b5
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 94bdd5e4df2c4a7262fd1d761d12259dc428f9ad
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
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

1. Blocking: Item 2's chat detection and `forge start` path break on `FORGE_WORKER=1`, on `agy` processes, and in `test_2_...`.
   Raise: Plan gap
   `src/forge/repo.py:851-857` (`coordinator()`) does not check `FORGE_WORKER`. Adding an Antigravity environment variable to its list with no new line (the plan's preferred marker) lets any `agy acp` worker spawned via `src/forge/antigravity.py:381` and `src/forge/machine.py:58-61` (`worker_env()` copies all of `os.environ` plus `FORGE_WORKER=1`) inherit the marker and still register as a coordinating chat, breaking Done-when 2 and `test_2_...`'s third case. In addition, `src/forge/intake.py:40` calls `native.session()` unconditionally, which walks `parent_ids()` (`src/forge/native.py:48-71`) requiring an ancestor process matching `name.startswith(tool)` (line 61) or `node`. The plan omits mapping `"antigravity"` to `"agy"` in `native.session()` on the preferred env-var path ("In that case" applies only to the fallback) and leaves `src/forge/native.py:69` reporting `"Codex"` on failure; even with `"agy"` mapped, `test_2_...` runs under `pytest` with only the env marker and no `agy` or `node` ancestor, so `native.session()` refuses before reaching the separate-process route. Check `FORGE_WORKER` in `coordinator()`, read `repo.coordinator()` in `intake.start` (calling `native.session()` only for Claude/Codex native offers), and map `"antigravity"` to `"agy"` and `"Antigravity"` in `src/forge/native.py:61,69`.
   Case: normal use - Running `forge start` from an Antigravity chat, from an `agy acp` worker spawned by that chat, or in `test_2_...` under pytest.
   Gain 5, Work 2, Harm 3
   Disposition: keep - fixed in the plan: `agychat.here()` answers antigravity only when the signal is present and `FORGE_WORKER` is unset, and `repo.coordinator()` asks it only when no Claude or Codex marker exists; `intake.start` asks `repo.coordinator()` first and calls `native.session()` only for claude or codex, so no `agy` or `node` ancestor is needed; `native.session()` refuses for other tools, so `session_id()` stays None; the test unsets `CODEX_THREAD_ID`, sets the observed marker and, if the marker is a parent process, runs through a wrapper named `agy` (item 2).

2. Blocking: Done-when 3 and its details contradict `nextstep.context_hook` (`src/forge/nextstep.py:201-211`) and `tests/test_next.py:54-58`.
   Raise: Plan gap
   Done-when 3 requires the start-of-chat hook to show the `forge next` report, and Details 3 requires both "Print the same lines as today; the report must name the story and the next command" and a `test_3_...` assertion for "the report's next-step line". Today `src/forge/nextstep.py:201-211` (`context_hook`) intentionally does not run `_report(top)`: it prints only `_hotspots`, `ideas.session_lines`, `handoff_hint` or `"Run forge next for the full picture."`, and `docs/handover.md` notes, and `tests/test_next.py:54-58` asserts that exact output. A builder cannot keep today's output and also include story names and `Next:` commands.
   Case: normal use - Every Antigravity chat `SessionStart` hook runs `forge hook context` and `test_3_...` asserts it contains the story and next-step line.
   Gain 4, Work 1, Harm 3
   Disposition: keep - fixed in the plan: Done-when 3 and item 3 now promise only the short start-up text that `context_hook` prints today, wrapped for Antigravity, and the test compares it with the plain output; `tests/test_next.py` stays as is (item 3).

3. Blocking: `CHAT` claims `tests/test_setup.py` and `tests/test_antigravity_setup.py` stay green, but both fail under Done-when 1 and are omitted from Scope.
   Raise: Plan gap
   `tests/test_setup.py:43-65` (`LISTED`) does not include `.agents/skills.json` or `.agents/hooks.json`; `test_28_sync` (`tests/test_setup.py:153`) asserts `assert changed == LISTED` and `test_29_doctor` (`tests/test_setup.py:384-385`) asserts the `forge init` commit equals `LISTED | SCAFFOLD`. `tests/test_antigravity_setup.py:198-200` (`test_6_...`) runs `forge sync` on a freshly initialized repo with `workers = "claude"` and no `reviews` and asserts `assert not (client / ".agents").exists()`. Both files will fail once `githooks.ships()` writes `.agents/skills.json` and `.agents/hooks.json` for every repo, so both must be added to `CHAT`'s Scope and updated.
   Case: normal use - Running the existing test suite after `CHAT` makes `forge init` and `forge sync` write `.agents/skills.json` and `.agents/hooks.json` in every repo.
   Gain 4, Work 1, Harm 2
   Disposition: keep - fixed in the plan: `tests/test_setup.py` (`LISTED`, test_28, test_29) and `tests/test_antigravity_setup.py` test_6 are updated and their scope and Tests entries now say so (item 1, Tasks).

4. Blocking: Item 1's `.agents/hooks.json` shape contradicts `antigravity.profile` (`src/forge/antigravity.py:81-83`) and leaves `SessionStart` unpinned and unprobed.
   Raise: Plan gap
   Item 1 instructs builders to give `PreToolUse` the matcher `"run_command|manage_task"` "as the profile does", but `src/forge/antigravity.py:81-83` writes two separate entries (`"matcher": "run_command"` and `"matcher": "manage_task"`), not a regex alternation (and `tests/stubs/agy:177` compares with `!=`). Item 1 also describes `SessionStart` only as "a plain list of handlers" without pinning whether Antigravity 1.5.17 expects `[{"type": "command", ...}]` (as item 4 writes for `PreInvocation`) or `[{"hooks": [{"type": "command", ...}]}]`, and `CHAT`'s hand probe does not verify `.agents/hooks.json` firing in Antigravity while `test_3_...` only runs the extracted command string through `sh -c`. Pin the exact `.agents/hooks.json` schema and matcher format in `CHAT`'s hand probe.
   Case: normal use - Antigravity 1.5.17 loading `.agents/hooks.json` to trigger Forge's `SessionStart` and `PreToolUse` command-check hooks in every chat.
   Gain 4, Work 1, Harm 3
   Disposition: keep - fixed in the plan: item 1 pins the shapes (plain list for `SessionStart`; two `PreToolUse` entries for `run_command` and `manage_task`, as `antigravity.profile` writes them), uses the group name `forge-chat`, and item 3's hand probe checks the file in a real chat with `/hooks`, the start hook, a refused command and exit code 2.

5. Blocking: `forge merge enable` (`src/forge/merge.py:368`) does not block Antigravity chats.
   Raise: Security
   `src/forge/merge.py:368` checks `any(os.environ.get(name) for name in ("CLAUDECODE", "CODEX_THREAD_ID"))` directly rather than calling `repo.coordinator()`, so it was missed when item 2 checked callers of `repo.coordinator()` and `src/forge/merge.py` is absent from `CHAT`'s Scope. Although item 1 updates `src/forge/templates/skill.md:135,452` to forbid running `forge merge enable` inside Antigravity, the command itself permits an Antigravity chat on the default branch to open the `merge = "agent"` fix. Add `src/forge/merge.py` to `CHAT`'s Scope and check `repo.coordinator() is not None` at line 368 (updating `REFUSALS["owner_only"]` at line 25).
   Case: normal use - An agent in an Antigravity coordinating chat running `forge merge enable` on the default branch.
   Gain 4, Work 1, Harm 4
   Disposition: keep - fixed in the plan: item 2 adds `or agychat.here()` to the check at `src/forge/merge.py` line 368, adds `src/forge/merge.py` to Scope, covers it in Done-when 2 and tests it in `test_2_...`; the refusal text is not changed, so no other test changes.

6. Blocking: `close._merge_default` (`src/forge/close.py:766`) will silently discard branch edits to `.agents/hooks.json` on a merge conflict.
   Raise: Data loss
   `src/forge/close.py:766-768` auto-resolves merge conflicts in generated files by running `git restore --source=origin/<default>` and re-running `sync.write`, explicitly excluding `githooks.ANTIGRAVITY_SKILLS` so branch client entries in `.agents/skills.json` are not lost. Because `CHAT` adds `.agents/hooks.json` as another merged file that keeps other top-level hook entries (Done-when 1) without excluding `githooks.ANTIGRAVITY_HOOKS` at `src/forge/close.py:766` (`src/forge/close.py` is not in Scope), a branch that adds a client hook to `.agents/hooks.json` and conflicts with a default-branch Forge sync change will lose its client hooks during `forge close`.
   Case: normal use - A branch edits a client entry in `.agents/hooks.json` and conflicts with a Forge sync change to `.agents/hooks.json` on the default branch during `forge close`.
   Gain 3, Work 1, Harm 4
   Disposition: keep - fixed in the plan: item 1 makes `src/forge/close.py` line 766 skip the automatic repair for `githooks.ANTIGRAVITY_HOOKS` as it does for the skills file, adds `src/forge/close.py` to Scope, and adds a hooks conflict case in `tests/test_close.py` beside `_antigravity_skills_conflict`.

7. Blocking: Item 4's `PreInvocation` approval path self-refuses on later model calls in the same turn and mixes plain text with JSON stdout.
   Raise: Plan gap
   `PreInvocation` fires before every model call while `lastUserInput` stays `"approve <KEY> <code>"` for the whole turn. After the first model call records the approval and the model runs `forge next` as `src/forge/templates/skill.md:1258` instructs, the second model call in the same turn runs `approval.hook` again with the same `lastUserInput`. Routing it through `_record_approval` (`src/forge/approval.py:170-224`) and `_typed`'s exception handler (`src/forge/approval.py:147-150`) raises `replay` (with a per-message event id) or `no_match` (with a per-invocation id), emitting a refusal immediately after a valid approval and writing a stale refusal to `last_refusal(top)`. Furthermore, `_record_approval` (`src/forge/approval.py:224,238`) and `_to_promoted` (`src/forge/approval.py:252,260`) print plain text directly to stdout, which produces invalid JSON if item 4 wraps output in `systemMessage` or `errorMessage.userMessage` without capturing stdout; the probe must also confirm that returning `errorMessage` on a successful approval does not abort the turn.
   Case: normal use - An owner types `approve <KEY> <code>` in an Antigravity chat and the model runs `forge next` in the same turn, triggering a second `PreInvocation`.
   Gain 4, Work 2, Harm 3
   Disposition: keep - fixed in the plan: item 4 makes the hook act on one model call per owner message (it needs the first-call signal from the live check, else the fallback), later calls end silently without touching the last-refusal note, and the recording runs with standard output captured and returns one JSON answer; the live check confirms where the owner sees it and that success does not end the turn.

8. Advisory: `tests/conftest.py:505-519` does not isolate the new Antigravity chat marker, which breaks tests run inside an Antigravity chat.
   Raise: Plan gap
   `tests/conftest.py:505-519` (`isolated_environment`) clears `CLAUDECODE` and sets `CODEX_THREAD_ID` so command tests run with Codex as the single coordinator (`src/forge/repo.py:855-857` returns `None` when two apps match). Without clearing the new Antigravity env marker (or keeping the parent-process fallback subordinate to `CODEX_THREAD_ID`/`CLAUDECODE` and `FORGE_WORKER`), running `pytest` from an Antigravity chat causes `repo.coordinator()` to return `None` across existing tests.
   Gain 3, Work 1, Harm 2
   Disposition: keep - fixed in the plan: the antigravity marker is asked only when no Claude or Codex marker exists, so `CODEX_THREAD_ID` set by `isolated_environment` wins in every test; if the marker is an environment variable, `isolated_environment` clears it, and `tests/conftest.py` is in Scope (item 2).

9. Advisory: In the "proven" outcome, `src/forge/approval.py:148` strips `agy_unproven`'s fallback next step before `forge next` reads `last_refusal(top)`.
   Raise: Plan gap
   `src/forge/approval.py:148-149` writes `str(refusal).partition("\nNext: ")[0]` to `last_refusal(top)`, dropping the `"approve it in Claude Code or Codex: forge next"` next step of `agy_unproven`. If the proof succeeds and a later payload lacks the proof field (Done-when 6 and Risks), `nextstep._approval` (`src/forge/nextstep.py:799-807`) shows only the problem sentence alongside `antigravity_guidance`'s approval line instead of telling the owner to approve in Claude Code or Codex, leaving `test_6_...` unable to observe the fallback instruction unless `agy_unproven`'s problem sentence or `antigravity_guidance` carries it.
   Gain 3, Work 1, Harm 2
   Disposition: keep - fixed in the plan: the new refusal `agy_unproven` carries the instruction to approve in Claude Code or Codex in its own sentence, since only the text before `Next:` is saved (item 6).

## Round 2

No findings.

## Round 3

10. Not fixed 1: Round 3 reverts the `intake.start` / `native.session()` fix, breaking `test_2_...` under an env-var marker and breaking `forge start` in `CHAT` and on `NATIVE`'s `agy acp` fallback.
    Raise: Plan gap
    Finding 1's Round 2 disposition changed `intake.start` to check `repo.coordinator()` first and call `native.session()` only for Claude/Codex, avoiding `native.session()`'s ancestor-process walk under an env-var marker. Round 3 reverts this (`plans/FORGE-AGYCHAT-1.md:44`), leaving `src/forge/intake.py:40` calling `native.session()` (`src/forge/native.py:48-71`), which always requires an `agy` or `node` ancestor process, while `test_2_...` runs through an `agy` wrapper only "If the marker is a parent process named `agy`": if the live probe finds an env var, `test_2_...` under `pytest` (parent `python`) fails in `native.session()`. In addition, because `src/forge/intake.py:47-50` sends `family == here` to `native.offer()`, `CHAT` immediately emits `native.offer_json()`'s Claude/Codex subagent prompt (`src/forge/native.py:290-301`) for `workers = "antigravity"` before `NATIVE` adds Antigravity hand-out support or runs its live probe (contradicting `plans/FORGE-AGYCHAT-1.md:66` that `CHAT` is useful on its own), and if `NATIVE`'s live probe `(a)` fails (`plans/FORGE-AGYCHAT-1.md:24,48`), `src/forge/intake.py` is absent from `NATIVE`'s Scope (`plans/FORGE-AGYCHAT-1.md:59`), so `forge start` still routes Antigravity ideas to `native.offer()` instead of `agy acp`.
    Case: normal use - Running `forge start` with `workers = "antigravity"` in `CHAT`, under an env-var marker in `test_2_...`, or after `NATIVE`'s live probe falls back to `agy acp`.
    Gain 5, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

11. Advisory: Antigravity plan reads in an Antigravity chat cannot run as native helpers because `roles.read_family` (`src/forge/roles.py:127-150`) never returns `"antigravity"` when `here == "antigravity"`.
    Raise: Plan gap
    Done-when 3, item 3, and `test_3_...` (`plans/FORGE-AGYCHAT-1.md:9,24,46,50`) state that an Antigravity chat runs Antigravity plan reads as helpers, assert that `src/forge/story.py:256` "already follow[s] the rule once the chat is recognized", and require `test_3_...` to prove a plan read in that chat prints the native offer and hands back. However, `src/forge/story.py:249` picks the reader with `roles.read_family(config, here, recorded)`. In `src/forge/roles.py:130-150`, setting `reviews = "antigravity"` when `here == "antigravity"` refuses at lines 131-134 (`"Antigravity wrote this plan, so Forge will not let Antigravity read it."`); when `reviews` is unset, `cfg["tools"]` accepts only `("both", "claude", "codex")` (`src/forge/repo.py:580`) and `roles.read_family` returns only `"codex"` or `"claude"`. `src/forge/roles.py` is not in `NATIVE`'s Scope (`plans/FORGE-AGYCHAT-1.md:59`), and relaxing lines 131-134 would drop the cross-family cold-read guard. Either narrow Done-when 3 and `test_3_...` so Antigravity plan reads stay cross-family, or specify the intended `roles.py` rule and add it to Scope.
    Gain 4, Work 1, Harm 3

12. Advisory: Adding `test_3_claude_chat_with_the_sdk_installed_still_builds_as_a_helper` to `tests/test_tools_native_work.py` fails `tests/test_rules.py::test_4_one_test_per_rule`.
    Raise: Plan gap
    `NATIVE`'s Tests column (`plans/FORGE-AGYCHAT-1.md:59`) keeps `tests/test_tools_native_work.py::test_3_build_rounds_run_as_session_subagents` and adds a second `test_3_...` function (`test_3_claude_chat_with_the_sdk_installed_still_builds_as_a_helper`) to the same file. Because `tests/test_tools_native_work.py:18,30` sets `STORY = "FORGE-TOOLS-1"` and already defines `test_3_build_rounds_run_as_session_subagents`, `tests/test_rules.py:45-53` (`test_4_one_test_per_rule`) fails on duplicate `(story, criterion)` key `("FORGE-TOOLS-1", 3)`. Fold the SDK-installed Claude check into `test_3_build_rounds_run_as_session_subagents` or into `tests/test_antigravity_native.py::test_3_...` instead.
    Gain 4, Work 1, Harm 2

13. Advisory: Item 3's Antigravity hand-out and `test_3_...` assertions mismatch `src/forge/worker.py:243`, `src/forge/native.py:290-301`, and `src/forge/native.py:505-506`.
    Raise: Plan gap
    Item 3 (`plans/FORGE-AGYCHAT-1.md:47,50`) says `native.offer_json` already takes `family`, requires Antigravity `forge work` to print no model line, and asserts in `test_3_...` that `"the run end event says family antigravity and outcome completed"`. In the code, `src/forge/worker.py:242-246` prints `Building {item} with Antigravity ({chosen['model']}, {chosen['effort']} requested) because {why}` before `native.hand_out` runs at line 344; `src/forge/native.py:290-301` (`offer_json`) reads `result["reader"]` (no `family` argument) and unconditionally unpacks `**models` (`model` and `effort`); and `src/forge/native.py:505-506` (`_work_result`) writes `run end` with `kind`, `round`, `run_id`, and `outcome` only (`family` is written only on `run start` at `src/forge/native.py:321-323`). Align `worker.py:243-246` and `native.py:290-301,505-506` (or the `test_3_...` event assertion) so the builder does not hit contradictory checks.
    Gain 3, Work 1, Harm 2
