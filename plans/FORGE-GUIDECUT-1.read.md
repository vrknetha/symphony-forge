---
reader: antigravity (gemini-4-neon)
read_at: 2026-11-29T06:11:59.568559+00:00
seconds: 50.873
read_hash: 92b92aa5a6d7bedebdf57544729edd4fa4316d9d
round: 2
passed: yes
doc_seen: 92b92aa5a6d7bedebdf57544729edd4fa4316d9d
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 86421d5e2d26fa93947b0bfbadb675304147405c
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice:
loop_reason:
---
# Cold read notes

Written by `forge read`. Under every blocking finding, write one disposition line, amend the
doc, then run `forge read <doc>` again until a round has no blocking notes. Notes marked
`Advisory:` are recorded without requiring a disposition or another round:

- `Disposition: cut` when the doc was edited to remove it;
- `Disposition: defer` when the item moved to the spec's Out of scope;
- `Disposition: keep <one-line reason>` otherwise.

A finding inside What counts is cut or deferred. Keep one only when it falls outside that boundary
or is factually wrong or not worth the change, and give as the reason the Leave out line, the
missing Raise line, the cited fact that disproves it, why it is not worth the change, or the
human's `Decided:` line.

Only a genuine trade-off goes to the human, as a question with options.

## Round 1

1. Blocking: `GUIDE` moves `## Prototype` out of `skill.md` while telling the builder to leave `src/forge/records.py` alone, breaking sign-off review's `$topics` table.
   Raise: Plan gap
   `src/forge/records.py:522-523` reads `src/forge/templates/skill.md` and matches `r"^\| Topic \|.*?(?=\n\n)"` to fill `$topics` in `src/forge/templates/review.md:661` and `:688`, which `tests/test_proto_signoff.py:350-351` asserts. That `| Topic |` table sits at `src/forge/templates/skill.md:1078-1092`, inside `## Prototype` (`skill.md:892-1358`), and nowhere else in `skill.md`. Done-when detail 1 moves `## Prototype` into `prototype-reference.md`, tells the builder to leave `src/forge/records.py` alone, and omits `src/forge/records.py` from `GUIDE`'s Scope; following it silently empties `$topics` in sign-off reviews and breaks `test_proto_signoff.py::test_7_review_guards_client_signoff`. Update `records.py:522` to read `prototype-reference.md` (and add `src/forge/records.py` to `GUIDE`'s Scope) or keep the `| Topic |` table in `skill.md`.
   Case: normal use - running `forge decision accept client-signoff` after moving `## Prototype` out of `skill.md`
   Gain 4, Work 1, Harm 3
   Disposition: keep - fixed in the plan: the `| Topic |` table and its lead line stay in skill.md, so records.py needs no change; tests/test_proto_signoff.py is named in GUIDE's tests and must keep passing

2. Blocking: `REVIEW` omits `app-rules` without splitting `## How to report` through `$rulings` (`review.md:441-524`) out of `<!-- app-rules -->`, and overstates the token saving.
   Raise: Plan gap
   `src/forge/review.py:296-297` splits `src/forge/templates/review.md` on `^<!-- ([a-z-]+) -->\r?\n`. Currently `<!-- app-rules -->` starts at `review.md:371` and has no following block marker until `<!-- added-work -->` at `review.md:525`, so `blocks["app-rules"]` includes both the app-only rules (`review.md:372-439`, ~5,300 chars) and the shared review footer (`review.md:441-524`, ~5,700 chars): `## How to report`, `## Known and accepted` (`$accepted`), `## Checks the plan owes` (`$owed`), `## Scores` (including the scoring table and Harm floor), the `.factory/`/`plans/` records exemption, `$previous`, `$rulings`, and read-only checkout guidance. Done-when detail 3 omits `app-rules` from `chosen` (`review.py:353`) for non-app changes and mentions only `review.md:366-440`, never splitting line 441 into its own unconditional block; following it drops scoring, `$previous`, `$rulings`, `$accepted`, and `$owed` from every docs-only and Forge-internal review. Keeping lines 441-524 unconditional also saves ~5,300 chars (~1,325 tokens), roughly half the "up to 2,780 tokens" promised in "What changes for you".
   Case: normal use - reviewing a Forge-internal or docs-only pull request when `review.instructions` omits `app-rules`
   Gain 4, Work 1, Harm 3
   Disposition: keep - fixed in the plan: the shared footer (How to report through $rulings) gets its own always-on marker, only the app-only text (about 5,300 characters) is skipped, and the saving is restated as about 1,300 tokens

3. Blocking: `REVIEW`'s path-only exclusion drops `app-rules` (including `Agents:`) on prompt-only Markdown edits read by client app code, contradicting `review.md:402-404` and `tests/test_agents_review.py`.
   Raise: Plan gap
   `src/forge/templates/review.md:399-404` (inside `<!-- app-rules -->`) requires checking prompt-only changes as agent code, and `tests/test_agents_review.py:25-26, 45-67` pins that rule by editing only `docs/booking.md` (read at runtime by `app.py`) and asserting `REVIEW_RULE` is in the review prompt. Done-when detail 3 suggests excluding all `docs/` and Markdown paths in client repos and allowing `tests/test_agents_review.py` to change to make an app change. That path-only rule drops `app-rules` on runtime-read prompt edits (violating Done-when 3 and 4), and changing `test_agents_review.py` to edit `app.py` weakens the regression it owns. `src/forge/review.py:189, 316, 618` already calls `docskip.only_docs` (`src/forge/docskip.py:116-181`), which checks whether production code reads changed docs/Markdown files; reusing it (extended with non-app config excludes) preserves `app-rules` for prompt-only edits and keeps `test_agents_review.py` unchanged.
   Case: normal use - editing a system prompt stored in a Markdown file under `docs/` that client app code reads
   Gain 4, Work 1, Harm 3
   Disposition: keep - fixed in the plan: app-rules is skipped only in a forge-source repo with no starter-template change; every client-repo review keeps it, so tests/test_agents_review.py stays unchanged

4. Blocking: `GUIDE` moves `## When CI is over 10 minutes` (`skill.md:9-91`) and `### Keep CI fast` (`skill.md:2770-2896`) wholesale into `slow-ci-reference.md`, hiding everyday non-CI coordinator rules.
   Raise: Plan gap
   In `src/forge/templates/skill.md`, `## When CI is over 10 minutes` ends with general startup and cleanup rules (`skill.md:77-90`: "Start with `forge next`", single coordinator chat, finished worktree cleanup), and `### Keep CI fast` (`skill.md:2770-2896`, ~10k chars) holds `forge land <item>...` and `forge land --all` / merge trains (`skill.md:2776-2831`), background runner / queue rules (`skill.md:2833-2842`), conflicted merge resolution (`skill.md:2844-2857`), start claims and tags (`skill.md:2859-2871`), `forge assign` (`skill.md:2873-2890`), and manual `forge task start` (`skill.md:2892-2895`). Moving all of those paragraphs into `slow-ci-reference.md` hides conflict resolution, `forge assign`, start claims, and `forge land --all` behind a slow-CI reference that the action table (`skill.md:181, 202`) does not link to for those tasks. Conversely, leaving the non-CI paragraphs in `skill.md` reduces the moved size by ~5.3k-10.4k characters and risks missing Done-when 1's 56,000-character threshold unless the plan pins the exact cut boundary (keeping lines 77-90 and 2833-2895 in `skill.md` or linking `run-reference.md` / adjusting the target).
   Case: normal use - a coordinator handling a conflicted merge, `forge assign`, or `forge land --all` after those paragraphs move into `slow-ci-reference.md`
   Gain 4, Work 1, Harm 2
   Disposition: keep - fixed in the plan: only the CI-speed text (lines 11-80) moves; `### Keep CI fast`, the lines on forge next, one chat and cleanup, and the Prototype Topic table stay in skill.md; the target is now 50,000 characters

5. Blocking: Unproven: item 2: `BRIEF`'s `browser` condition contradicts its plain-fix test and drops browser rules for non-UI fixes that touch Playwright or `checkScreen`.
   Raise: Plan gap
   In `src/forge/task.py:856-857`, a plain `forge fix start` without `--kind` writes `fix_kind = "mechanical"` and `fix_kind_explicit = False`, which `src/forge/worker.py:661, 681` treats as `untyped_fix = True` (keeping `inline_design` on because UI scope is unclear). Fixes also have no `Scope` or `Tests` cells (`worker.py:657-666`). Done-when detail 2 turns `browser` on only when "the part is user-facing or its Scope or Tests name a Playwright or browser test file" while also stating "When the rule is unclear the block stays on" and requiring a plain fix in `tests/test_brief_loads_by_topic.py` to omit `checkScreen`. If `untyped_fix` counts as unclear, a plain fix fails the test; if it does not, a fix started with plain `forge fix start` or `--kind mechanical` whose `why`/`done_when` names Playwright, `checkScreen`, or browser tests loses the browser rules with no test catching it. Additionally, `src/forge/templates/brief.md:334-360`, `386-391`, and `612-615` contain non-browser rules (Vitest one-group selection, `test_place`, `always_test`, pytest picker, universal end-to-end test rules, and motion/design rules); only `brief.md:361-363`, `392-393`, `617-637`, and `668` are browser-specific. Pin the fix rule (checking `why` and `done_when` for browser/Playwright/`checkScreen` terms in addition to `fix_kind == "ui"`) and cover that fix case in `tests/test_brief_loads_by_topic.py`.
   Case: normal use - starting a fix without `--kind ui` to update a Playwright or `checkScreen` browser test
   Gain 4, Work 1, Harm 2
   Disposition: keep - fixed in the plan: browser-only lines (361-363, 392-393, 617-637, 668) are off only for a typed non-UI fix or a part with known Scope; an untyped fix keeps them; tests cover an untyped fix and a typed fix naming Playwright

6. Advisory: `BRIEF`'s one-line pointer for an omitted API-types recipe directs workers to the coordinator guide, contradicting `START_HERE`.
   Raise: Plan gap
   `src/forge/worker.py:64-65` (`START_HERE`, included in every brief at `src/forge/templates/brief.md:52`) tells workers "Do not read the coordinator guide (the forge skill's `SKILL.md`): this brief has everything a worker needs." Done-when detail 2 leaves a one-line pointer saying "the recipe is in the guide" when `api-types-move` is off (note also `worker.py:754-755` only implements `<!-- if NAME -->` with no `else` branch). Pointing workers to `$conventions/python.md` (already referenced at `src/forge/templates/conventions/python.md:182-186`) avoids contradicting `START_HERE`.
   Gain 2, Work 1, Harm 1
   Disposition: keep - below the bar (live with)

7. Advisory: `GUIDE` adds a new `previous adoption` (`adopted-v1.2.2`) case in `tests/test_guide_loads_by_topic.py`, conflicting with this repo's `AGENTS.md` review rule.
   Raise: Gate
   This repo's `AGENTS.md` review rules state that each ordinary rule is tested on a new repo only ("do not add a second case on a repo adopted on an earlier release... Report a new earlier-adopted case of an ordinary rule as a deletion candidate"). Done-when details 1 and 4 reuse `tests/test_mod_guide.py:16-30`'s `guide_files` fixture specifically to add its `previous adoption` (`tests/fixtures/adopted-v1.2.2/client`) case. Testing `forge init` and `forge sync` on new repos (as `tests/test_setup.py:125` does for `sync`) proves Done-when 4 without adding a new earlier-adopted case.
   Gain 2, Work 1, Harm 1
   Disposition: keep - below the bar (live with)

## Round 2

No findings.
