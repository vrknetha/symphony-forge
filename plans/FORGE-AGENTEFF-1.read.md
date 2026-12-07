---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-07T02:17:59.972607+00:00
seconds: 111.348
read_hash: 87a437471904b260fd6cecb6cc48cbc5b50a9330
round: 2
passed: yes
doc_seen: 87a437471904b260fd6cecb6cc48cbc5b50a9330
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: f323bdaf4cd475ba181c5545bffe4280a81e566a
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

1. Blocking: `DOCS` makes root `README.md` edits skip model review without accounting for existing tests that use `README.md` to assert a model review ran.
   Raise: Functional
   Case: normal use - running `DOCS`'s own `Tests` cell (`tests/test_reviewchoice_skip.py`) and `SETUP`'s `Tests` cell (`tests/test_antigravity_setup.py`) fails on the unchanged root `README.md` fixtures.
   `plans/FORGE-AGENTEFF-1.md:34` makes ordinary root `README.md` edits eligible for zero-reviewer mechanical review. Both `tests/test_reviewchoice_skip.py:370-395` (`_ready_and_board`, creating `clean-readme` with `{"README.md": "Ready\n"}` and asserting `len(env.review_calls()) == 1` at line 395) and `tests/test_antigravity_setup.py:206-217` (committing only `README.md` and asserting `[call] = fixture.review_calls()` at line 216) expect a model review on a root `README.md` fix. Pin in `DOCS` that those two test fixtures switch to a code file so builders know it is an intended fixture adjustment rather than a regression.
   Gain 4, Work 1, Harm 4
   Disposition: cut Root README stays on the model-review path, preserving the behavior those fixtures cover.

2. Blocking: `DOCS` puts `src/forge/docskip.py` in Scope without `.forge/review-tests.py` or its standalone `python -I -S` constraint.
   Raise: Known trap
   Case: normal use - editing `src/forge/docskip.py` drifts committed `.forge/review-tests.py`, and importing `forge.repo` inside `docskip.py` crashes the standalone CI select fallback.
   `src/forge/prcheck.py:589-590` embeds `src/forge/docskip.py` verbatim into `.forge/review-tests.py` (committed at `.forge/review-tests.py:16-196`), and `src/forge/prcheck.py:572-574` runs `.forge/review-tests.py` with fallback `python -I -S .forge/review-tests.py` (stdlib only; top-level imports sit outside `.forge/review-tests.py:450-507`, which also does not catch `ImportError`). `plans/FORGE-AGENTEFF-1.md:34` says to reuse `docskip` and `repo.generated_files` with `src/forge/docskip.py` in `DOCS` Scope (line 49) but omits `.forge/review-tests.py`. Pin that `src/forge/docskip.py` stays stdlib-only (compose `docskip` and `repo.generated_files` in `src/forge/review_skip.py`) and add `.forge/review-tests.py` to `DOCS`'s Scope whenever `docskip.py` changes.
   Gain 4, Work 1, Harm 4
   Disposition: keep The selector embeds `docskip.py`, so DOCS owns the generated script update and preserves its standard-library-only fallback.

3. Blocking: `DOCS` leaves `prcheck.py`'s trusted verification and `merge.py`'s merge-retest refusal unpinned, and `review.fingerprint` with `_review_base` will not catch default-branch drift or forged mechanical docs records.
   Raise: Security
   Case: normal use - `forge hook pr-check` runs from the trusted base branch with the PR head as untrusted data; without re-verifying mechanical docs eligibility against `base` and `head`, an untrusted PR can bypass model review or retain stale proof after the default branch moves.
   `src/forge/prcheck.py:648-670` never inspects `result.get("mechanical")` and checks `result["changed"]` via `review.fingerprint(..., diff_base=_review_base(top, head, base))` (`prcheck.py:660-661`), where `_review_base` (`prcheck.py:673-679`) returns `merge-base(head, origin/default)` (the old base) and `review.fingerprint` (`src/forge/review.py:155-213`) hashes only `diff(ancestor, commit)` and `ls-tree(commit)`—not `base`'s `.gitattributes`, new code consumers on `base`, or `src/forge/` changes on `base`. Meanwhile `src/forge/close.py:392-399` writes `"mechanical": True` with no reason field for four existing paths, `src/forge/close.py:340-352` / `src/forge/merge_review.py:22-32` reuse a prior mechanical result without rechecking docs eligibility, and `src/forge/merge.py:187-194` rebinds `state["review"]` after merging `origin/<default>`. Pin the review-record reason field, require `prcheck.py` to independently re-verify mechanical docs eligibility (including release-note cut check and prior-block history) against `base` and `head`, and require `merge.py` to refuse and send back to `forge close` when a merge retest invalidates mechanical eligibility.
   Gain 4, Work 2, Harm 4
   Disposition: keep The reason field identifies the rule to verify. Close, the trusted pull-request check, and merge check eligibility against the commits they use, and merge returns invalid proof to close.

4. Blocking: `READ` omits read-only and review callers `src/forge/intake.py` and `src/forge/review_retry.py` from Scope, and `intake.py` calls private `story._sdk_read`.
   Raise: Plan gap
   Case: normal use - moving `story._sdk_read` behind `agent_tools.py` in `READ` breaks `forge start` (`intake.py:78`) or leaves duplicated readiness and dispatch logic outside the shared contract.
   `plans/FORGE-AGENTEFF-1.md:39` states "Move the other read-only callers in READ", yet `READ`'s Scope (line 51) covers only `story.py`, `roles.py`, `review.py`, and `review_process.py`. `src/forge/intake.py:56-91` duplicates readiness (`antigravity.ready` vs `worker.ready`, lines 59-62) and three-way read-only dispatch (`codex.run`, `story._sdk_read`, `antigravity.read`, lines 66-86, calling `story._sdk_read` directly at line 78). `src/forge/review_retry.py:16-97` duplicates review fallback readiness (`fallback_family`, lines 16-32) and engine command/launcher branching (`command` and `_launcher`, lines 35-97), called from `src/forge/review.py:924, 961, 968`. Add both files (or explicitly state how `intake.py` and `review_retry.py` use `agent_tools.py`) to `READ`'s Scope.
   Gain 4, Work 2, Harm 4
   Disposition: keep READ owns intake and review retry because their dispatch and readiness decisions depend on the code READ moves to the shared contract.

5. Blocking: `SETUP`'s "fresh Claude repo" scenario is ambiguous between `tools = "both", workers = "claude"` (which breaks `forge read` and `test_tools_reviews.py`) and `tools = "claude", workers = "claude"` (whose Codex SDK checks already pass unchanged).
   Raise: Plan contradiction
   Case: normal use - a builder implementing `SETUP` must guess what `tools` setting defines "a fresh Claude repo" and what SDK-install rule actually changes in `sync.py` and `doctor.py`.
   In `src/forge/init.py:191-193`, `forge init` writes `workers = "claude"` (with default `tools = "both"`) when both CLIs are signed in (what `_fresh_client` produces) and `tools = "claude"\nworkers = "claude"` only when Codex is signed out. On `tools = "both", workers = "claude"`, `src/forge/roles.py:140, 149-151` requires the Codex SDK for Claude-session `forge read`, and `tests/test_tools_reviews.py:78-82` asserts `forge sync` prepares it. On `tools = "claude", workers = "claude"`, `src/forge/sync.py:753-756`, `src/forge/doctor.py:628-635`, and `src/forge/roles.py:120` already leave the Codex SDK absent until `reviews = "codex"` is set (`tests/test_personal_reader_sdk.py:36, 38`), while `src/forge/sync.py:758` and `src/forge/doctor.py:662` still install `claude_sdk` solely because `codex` CLI is on PATH. Pin the exact `tools`/`workers` config for the Done-when 4 scenario and the exact route-health SDK matrix so `SETUP` neither breaks `tools = "both"` cold reads nor proves behavior that already exists.
   Gain 4, Work 1, Harm 4
   Disposition: keep The Claude-only native case proves the unused Claude SDK stays absent. Separate checks preserve the SDKs needed for background work, the two-tool setup, and a configured Codex reader.

6. Blocking: `DOCS` leaves two normal-use eligibility rules unpinned: whether a failing `release_notes.check` refuses `forge close` or falls back to model review, and whether newly added regular Markdown files are eligible.
   Raise: Plan ambiguity
   Case: normal use - adding a new release-notes file or `docs/` page, or closing a release-notes edit when `release_notes.check` fails, forces the builder to guess between opposite outcomes.
   First, `plans/FORGE-AGENTEFF-1.md:32` says "Use the existing release-note check on the reviewed commit ... This check can verify the release-note file and enforce the release rule." When `src/forge/release_notes.py:60-75` returns an error string, falling back to model review does not enforce the release rule because normal `forge close` does not run `release_notes.check`; pin whether failure refuses `forge close` or falls back to model review. Second, line 34 says "Allow only regular UTF-8 content edits ... Treat failed inspection, mode changes, deletes and renames as ineligible." In Git (`git diff --raw`, cf. `src/forge/review_skip.py:84-90`), a newly added regular file has status `A` and mode `000000 -> 100644` (and interacts with `src/forge/docskip.py:170-179`'s recursive scanner check); pin whether status `A` regular `100644` files are eligible or ineligible.
   Gain 4, Work 1, Harm 3
   Disposition: keep New files retain model review. A failed cut check on an otherwise eligible release-note edit refuses close because a review cannot satisfy the release rule.

7. Blocking: `SETUP`'s requirement to rerun the baseline count is placed in `Done-when details 1`, which Forge omits from `SETUP`'s worker brief and reviewer prompt.
   Raise: Plan gap
   Case: normal use - `SETUP` covers only Done-when `4`, so Forge never sends `Done-when details 1` to `SETUP`'s builder or reviewer.
   `plans/FORGE-AGENTEFF-1.md:31` (`Done-when details 1`) instructs: "Rerun the same count with SETUP and put the before and after totals and the duplicated decisions removed in its proof." `SETUP`'s row (line 52) has `Covers = 4`, and `Done-when details 4` (line 42) does not mention rerunning the count. Both `src/forge/worker.py:657` (`story.item(parsed, n, n in covers)`) and `src/forge/review.py:409` (`parsed["details"][n] for n in covers`) include only the details for covered items. Move or repeat the rerun-count requirement in `Done-when details 4`.
   Gain 4, Work 1, Harm 3
   Disposition: keep Detail 4 carries the count rerun because SETUP's worker brief and reviewer prompt include only that detail.

8. Advisory: `DOCS` does not state whether a story task with owed cold-read checks (`read_notes.owed`) still requires model review.
   Raise: Plan gap
   Case: rare - a story task that changes only eligible Markdown while carrying a non-owner `must prove` plan note with a `check:` entry would skip model verification of that check.
   `plans/FORGE-AGENTEFF-1.md:36` keeps model review for a pending finding (`score.pending`), whereas `src/forge/proof.py:254-280` only verifies that a `note <n>: check:` proof line is non-empty and leaves judging non-owner `read_notes.owed(top, item)` checks to the model reviewer (`src/forge/review.py:380`). Requiring model review when non-owner `read_notes.owed` notes are present keeps that gate intact.
   Gain 3, Work 1, Harm 3

9. Advisory: Split `DOCS` along its own two-step sequence to keep each part near the 400-line target and 1,200-line module ceiling.
   Raise: Simplify / Split
   `DOCS` (`plans/FORGE-AGENTEFF-1.md:49`) currently spans 10 files (7 production Python files including 1,191-line `src/forge/close.py`, plus `.forge/review-tests.py` and the two existing test fixtures) across two sequential increments already described in lines 32 and 34. Splitting into `DOCS-NOTES` (release-note mechanical check, v1.2.58 replay, and shared `close.py`/`roles.py`/`prcheck.py`/`merge.py`/`review_skip.py`/`release_notes.py` plumbing) and `DOCS` (ordinary `docs/` + `README.md`, `docskip` code-input/generated checks, Decision 0108, `brief.md`, and fixture updates) keeps both PRs smaller and easier to verify.
   Gain 3, Work 2, Harm 3

## Round 2

No findings.
