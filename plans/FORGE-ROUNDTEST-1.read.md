---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-06T17:48:44.172812+00:00
seconds: 515.393
read_hash: b946dc4981eba31ac87666ba42f435a6db161919
round: 3
passed: yes
doc_seen: b946dc4981eba31ac87666ba42f435a6db161919
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: f564c1fe623d7a9340c227034a3f7763959a0bc6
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

1. Blocking: In local-test repos, the plan swaps the builder's full-change test run for the 120-second round check, so the builder no longer checks earlier rounds or the incoming merge, and close cannot reuse a passed run.
   Raise: Plan gap. Today the local test step (`src/forge/worker.py:50-58`) has the builder run bare `forge test` over the whole change against the merge base, with no time limit, then rerun what failed and commit the fixes. That run writes a passed record (`src/forge/review.py:654-657`), and close's local run reuses it (`review.py:547-560`).
   The Note says the bounded check "replaces the worker's old end-of-round test instruction" for local-test and CI-test repos alike. Done when 1 and Done when 2 limit that check to this round's files and 120 seconds. Item 4 also keeps the round result out of the reusable records.
   The effect in local-test repos:
   - Failures from earlier rounds or from the default-branch merge now first show up at close, which adds a repair round.
   - A repo whose setup takes longer than 120 seconds gets no builder-side test run at all.
   - Close can no longer skip its test run, so the tests now run twice for each item.
   The Why figures come from Forge's own repo, which is a CI-test repo (`forge.toml:9`). The plan does not say whether local-test repos keep bare `forge test`, and Done when 4 covers only CI.
   Case: normal use - a builder in a local-test repo repairs round 2 after the default branch moved.
   Gain 4, Work 1, Harm 3
   Disposition: cut Limit the new builder check to CI-test repos. Local-test repos keep bare `forge test` across the whole change, and close can still reuse the passed result.

2. Blocking: When the default-branch merge conflicts, the round start point is recorded by the worker, but the plan never says where, so Forge's commit reminder cannot use the same start point.
   Raise: Plan gap. When the merge conflicts, `prepare` aborts it and tells the worker to do the merge itself (`src/forge/worker.py:159-166`). So the only start point Forge holds is the commit from before the merge.
   Done when 3 says "the worker records the base just after committing the resolution" and also says "the commit reminder uses this round's start point too". But `commit_nudge` (`worker.py:784-790`) is built by Forge, and the plan names no file, output line or format that Forge could read the worker's recorded base from.
   With the pre-merge start point, the reminder's `forge test --round` would select everything the default branch brought in. That breaks "keeps … the incoming merge out of selection" and makes a timeout likely. The test for Done when 3 covers an incoming change but not a conflict.
   Case: normal use - two parallel parts edit the same file, and the round's merge of origin/main stops on a conflict.
   Gain 3, Work 2, Harm 2
   Disposition: keep - below the bar (follow-up)

3. Advisory: The plan does not say what `forge test --round` does when the checkout has uncommitted changes.
   Raise: Plan gap. Done when 1 defines selection only "in a clean checkout". The existing picker counts uncommitted and untracked files as changed (`src/forge/fasttest.py:399-400`). Done when 1 does not say whether the round check should do the same, refuse, or ignore them, and no test covers it.
   This case is realistic: the commit reminder exists because builders end turns with work left uncommitted (`worker.py:75-77`).
   Gain 2, Work 1, Harm 1

4. Advisory: In repos with `test_select = "small"`, which includes Forge itself, the round check cannot catch the second failure type the Why names: existing tests broken by removed names or arguments.
   Raise: Plan gap. Small selection keeps only changed test files, Proof list tests and the basic tests (`src/forge/fasttest.py:415-417`, `fasttest.py:961-964`), and Forge's own `forge.toml:10` sets `small`. If a builder removes a name in `src/forge/x.py` and does not touch the test that uses it, the round selects nothing related, so the failure still first shows up in review or the nightly run.
   Done when 1 is met as written, but the Why's second sentence stays unaddressed for the repo the figures were measured on.
   Gain 2, Work 1, Harm 1

## Round 2

No findings.

## Round 3

5. Advisory: Not needed: `forge test --handback` and the `PRECHECK` task (proof list, UI rules and fast lint before handback).
   Raise: Not needed. The Round 3 edit adds a new second bullet under `## What changes for you` (`plans/FORGE-ROUNDTEST-1.md:9`), Done-when 4 and the handback clauses in Done-when 5–6 (`plans/FORGE-ROUNDTEST-1.md:24-26, 39-41`), a second new option `--handback` on `forge test` (`plans/FORGE-ROUNDTEST-1.md:51`), and a new `PRECHECK` task (`plans/FORGE-ROUNDTEST-1.md:49`). This is a large addition: about 400 changed lines plus a new CLI option.
   Sources checked and found silent: the only dated human request in the plan is on the first bullet (`plans/FORGE-ROUNDTEST-1.md:7`, `Source: your request, 4 Dec 2026`), which covers only the time-limited round test check in CI-test repos and works without `--handback` (the two-part story passed cold read and was approved on 4 Dec 2026 without it, `.factory/stories/FORGE-ROUNDTEST-1/story.json:2-10`). The second bullet (`plans/FORGE-ROUNDTEST-1.md:9`) has no dated source, `plans/FORGE-ROUNDTEST-1.md:17` cites only an audit metric, `docs/product/BRIEF.md:1-36` has no `## Answers` section and does not ask for pre-handback checks, `docs/product/DISCOVERY.md` and `docs/product/CONSTITUTION.md` do not exist, and `plans/roadmap.json:902-905` names only catching related test failures before handback.
   Two ways forward: name the dated human source (or the sourced item that cannot work without it) on the second bullet, or remove the second bullet, Done-when 4 / `--handback` and `PRECHECK`, and add one line for it to `plans/ideas.md`.
   Case: normal use - adding an unsourced ~400-line pre-handback check and CLI option to an approved story.
   Gain 4, Work 1, Harm 2

6. Advisory: `WORKER` requires editing non-existent `src/forge/box_rounds.py` and running non-existent `tests/test_ssh_round_recovery.py` for a transported-round path not in this repo.
   Raise: Plan gap. Done-when details 3 (`plans/FORGE-ROUNDTEST-1.md:38`) directs the builder to "use the recorded source commit for a transported round" and "Observe the command and base through the existing native and transported paths." `WORKER`'s Scope and Tests cells (`plans/FORGE-ROUNDTEST-1.md:48`) name `src/forge/box_rounds.py` and `tests/test_ssh_round_recovery.py`.
   Neither `src/forge/box_rounds.py` nor `tests/test_ssh_round_recovery.py` exists in this checkout. `src/forge/box.py:18` registers only `box_ssh` and `aws`; `src/forge/box_ssh.py:1-209` implements only `setup`, `_holds` and `off`; and `src/forge/worker.py:20` imports no box or SSH round-transport module. A builder assigned `WORKER` cannot act on those lines without asking whether to drop them.
   Gain 4, Work 1, Harm 2

7. Advisory: `forge test --handback` does not require a clean checkout even though its checks mix committed `HEAD` reads with working-tree reads.
   Raise: Plan gap. Done-when details 1 (`plans/FORGE-ROUNDTEST-1.md:36`) requires `--round` to refuse uncommitted changes, but Done-when details 4 (`plans/FORGE-ROUNDTEST-1.md:39`) only says "Run it against the committed change in the foreground" without a clean-checkout refusal or test.
   In the existing code, `proof.check(..., head="HEAD")` (`src/forge/proof.py:236`) and `ui_checks.theme` (`src/forge/ui_checks.py:56`) read committed `HEAD`, whereas `ui_checks.problems` (`src/forge/templates/design/ui-checks.js:22`) and any standalone lint step read working-tree files on disk. A builder who fixes a UI or lint failure and reruns `forge test --handback` before committing gets a passing UI/lint result from uncommitted edits while `HEAD` remains broken.
   Gain 3, Work 1, Harm 2

8. Advisory: Running the Forge starters' standalone `lint` script in `forge test --handback` has no rule for fresh CI-test worktrees without `node_modules`.
   Raise: Plan gap. Done-when details 5 (`plans/FORGE-ROUNDTEST-1.md:40`) requires `forge test --handback` to run "the Forge starters' existing standalone `lint` script through their configured package manager."
   In both starters, `node_modules/` is gitignored (`src/forge/templates/starter/.gitignore:1`), `package.json`'s `lint` script invokes workspace binaries directly (`src/forge/templates/starter/package.json:12`: `"nx show projects && oxlint"`; `src/forge/templates/starter-python/package.json:11`: `"corepack pnpm exec oxlint && uv --directory apps/api run ruff check && uv --directory apps/api run ruff format --check"`), and only `scripts/test.mjs` runs `pnpm install --frozen-lockfile` (`src/forge/templates/starter/scripts/test.mjs:95`; `src/forge/templates/starter-python/scripts/test.mjs:51-52`). In a fresh task or fix worktree of a CI-test starter repo where `scripts/test.mjs` has not run locally, `corepack pnpm run lint` fails on missing binaries rather than linting or deferring to CI, and the plan does not specify what `--handback` does there.
   Gain 3, Work 2, Harm 2

9. Advisory: `src/forge/templates/handover.md` contradicts the new CI-mode round test and handback lint instructions and is omitted from Scope.
   Raise: Plan gap. `src/forge/worker.py:628, 759` appends `src/forge/templates/handover.md` to every full and continued worker brief. `src/forge/templates/handover.md:7-11` states that CI-mode pre-handover checks are "not the related suite, lint or type checks that CI owns." Neither `WORKER` nor `PRECHECK` includes `src/forge/templates/handover.md` in Scope (`plans/FORGE-ROUNDTEST-1.md:48-49`), leaving the delivered brief with contradicting instructions on running round tests and standalone lint before handback.
   Gain 2, Work 1, Harm 1
