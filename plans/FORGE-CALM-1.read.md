---
reader: codex (its own default model)
read_at: 2026-12-05T02:23:08.503448+00:00
seconds: 193.599
read_hash: 6037545dd0804db143e1e64f16d04d95d1a63036
round: 2
passed: yes
doc_seen: 6037545dd0804db143e1e64f16d04d95d1a63036
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: c666db6652d6d3af362407d52b1559354e1f83f0
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a243f8-ac5c-75e3-a379-9b1942b96b46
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

1. Blocking: Not done: item 4: the loading recipe applies the delay twice.
   Raise: Functional. [Plan line 80](/plans/FORGE-CALM-1.md:80) delays the hook by 200 ms, then mounts `LoadingState`, which waits another 200 ms. For loading that ends at 300 ms, the skeleton appears at 400 ms and disappears at 600 ms: only 200 ms visible. The separate tests on line 83 pass despite this failure. The current component renders its skeleton immediately (`src/forge/templates/starter/libs/shared/ui/src/components/states.tsx:16`); the plan introduces both timers.
   Case: normal use - a request takes 300 ms.
   Gain 4, Work 2, Harm 3

Disposition: keep the timing is in the plan's scope; one 200 ms timer now lives in LoadingState only, the hook only keeps it shown, and the web test runs a 300 ms load end to end

2. Blocking: Not done: item 6: close builds the screenshot list before its browser tests finish.
   Raise: Not done. [Plan line 93](/plans/FORGE-CALM-1.md:93) collects existing files while constructing the review prompt. But `src/forge/close.py:388` starts tests alongside review and waits for them only at line 412; `src/forge/review.py:814` constructs the prompt immediately. A first close therefore lists no screenshots, or an older run’s screenshots. The proposed test generates its PNG before close, so it misses this ordering defect.
   Case: normal use - close performs the branch’s first browser run.
   Gain 4, Work 2, Harm 2

Disposition: keep the screenshot step is a Done-when item; the review now uses only screenshots of the reviewed commit (the narrower option) and the test makes an older one that must not reach the reviewer

3. Blocking: Not done: items 3 and 6: absolute paths do not give a restricted reviewer access.
   Raise: Functional. [Plan lines 70 and 93](/plans/FORGE-CALM-1.md:70) point reviewers outside their separate checkout to the installed frontend convention and original screenshots. `src/forge/review_process.py:40–60` confines Claude’s file tools to the review checkout through `--restricted`. Neither resource is copied there. The stub-reviewer tests check prompt text, so they cannot prove either file opens.
   Case: normal use - a client repo uses Claude for review.
   Gain 4, Work 2, Harm 2

Disposition: keep both files must open for the reviewer; screenshots are copied into the review checkout, and the motion and design-skill rules move to the standards page that review already writes there; tests open both files from the stub reviewer's checkout

4. Blocking: Not done: items 2 and 3: mandatory instructions retain the full Emil checklist and another motion section.
   Raise: Not done. [The planned replacements](/plans/FORGE-CALM-1.md:58) omit `.codex/skills/app-baseline/SKILL.md:269`, which still requires Emil’s whole checklist. They also omit `src/forge/standards.md:227–240`, which requires that checklist and repeats the motion rules. Review embeds those standards (`src/forge/review.py:914–923`), and GUIDE does not own their file. Builders and reviewers therefore still receive instructions contradicting the narrowed rule.
   Case: normal use - an agent follows the baseline completion checklist or review standards.
   Gain 4, Work 2, Harm 2

Disposition: keep the narrowed rule must hold everywhere; the baseline's last checklist line and the standards page's Frontend section are now in GUIDE's Scope, and the standards page is the one home

5. Advisory: Split: PARTS → record/form parts and loading/save/presentation parts.
   Raise: Plan gap. [The PARTS scope](/plans/FORGE-CALM-1.md:102) combines two new components, persistence helpers, loading timers, button behavior, numeric cells, formatting, starter styling and a combined interaction test. This suggests more than the roughly 400 changed lines allowed for one task. Split these deliveries and give their tests separate owners.
   Gain 2, Work 2, Harm 1

6. Advisory: Give GUIDE sole ownership of the shared brief and review wiring.
   Raise: Plan gap. [The task rows](/plans/FORGE-CALM-1.md:102) share `brief.md` between PARTS and GUIDE, and `review.py`/`review.md` between SHOTS and GUIDE. These overlaps concern instruction sentences and prompt substitutions. Put those edits and their prompt integration checks in GUIDE, leaving PARTS to own the components and SHOTS the screenshot capture.
   Gain 2, Work 2, Harm 1

No runtime tests ran; repository status and both diffs remained clean.

## Round 2

7. Advisory: Disputed keep 2: modification time does not prove which commit a screenshot shows.
   Raise: Functional. `plans/FORGE-CALM-1.md:95` accepts any screenshot newer than HEAD’s commit time. A teammate can commit at 10:01, while this machine screenshots its older checkout at 10:02. Close then fetches and advances to the teammate’s commit (`src/forge/close_remote.py:111–118`), and the older screen passes the timestamp check. The proposed test only rejects a file deliberately dated before the commit.
   Case: normal use - close brings in published work from another machine.
   Gain 3, Work 2, Harm 2

8. Advisory: Disputed keep 3: Antigravity’s second review copy drops the screenshots.
   Raise: Functional. `plans/FORGE-CALM-1.md:95` copies PNGs into the first review checkout without tracking them. Antigravity creates another copy using only `git ls-files` (`src/forge/antigravity.py:218–225`, called through `src/forge/review_process.py:151–161`). The PNGs disappear before that reviewer starts. The proposed stub opens files in the first checkout, so it misses this path.
   Case: normal use - a client selects Antigravity for review.
   Gain 3, Work 2, Harm 2

9. Advisory: Gate: the new browser-test step lacks the required brief or guide update.
   Raise: Gate. `plans/FORGE-CALM-1.md:97` newly tells builders to run browser tests after committing, but puts that instruction only in `conventions/testing.md`. SHOTS owns neither the worker brief nor the coordinator guide (`plans/FORGE-CALM-1.md:105`); GUIDE’s planned brief edits do not include this step. `AGENTS.md:144–146` requires a brief or guide update in the same change.
   Gain 3, Work 1, Harm 2

No runtime tests ran; the pre-existing story-record edit remained unchanged.
