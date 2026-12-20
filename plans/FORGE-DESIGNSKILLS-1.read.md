---
reader: claude (claude-sonnet-5-5)
read_at: 2026-12-04T14:14:27.987700+00:00
seconds: 5.88
read_hash: bc7ad0d08680a19efacd360becd18d3cb2798252
round: 2
passed: yes
doc_seen: bc7ad0d08680a19efacd360becd18d3cb2798252
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: d5691d7ceaf77008f3094b6e312070036b88ca09
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session: f4d97f58-285a-4f07-a878-7fa73afda913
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

1. Blocking: Choosing companion skills from nested `package.json` files, `.swift` files and "tracked or nonignored" files breaks `sync.synced()`. It renders `ships()` inside a temporary snapshot that has none of those inputs and no Git repository.
   Raise: Plan gap. Known trap for item 1 and item 2. `sync.synced()` (`src/forge/sync.py:491-564`) copies only a fixed list of input files from the base commit into a plain temporary folder. That list is root `package.json`, `.gitignore`, the lockfiles, and a nested `package.json` only where a nested `pnpm-lock.yaml` sits beside it. It then calls `files(snapshot, cfg)` at line 563, which will call `design_skills.ships` → `required(top)`. In that folder, `apps/web/package.json`, `apps/mobile/package.json` (Expo) and `.swift` sources are missing. Running `git ls-files` there fails with "not a git repository". Four callers depend on this function:
   - `review_skip.py:118` decides whether the upgrade fix skips the model review. It catches errors and falls back to a normal review.
   - `prcheck.py:714` (the PR check) has no try.
   - `githooks.py:350` (the commit and push size check) has no try.
   - `fullrun.py:53` and `records.py:354`.

   Two outcomes follow:
   - If `required()` raises outside a repo, every fix that changes more than 5 code files crashes the PR check and the git hook.
   - If it quietly returns no companions, the companion files in an upgrade fix no longer count as sync output. The release that installs these skills then gets a full model review instead of the review skip, in every web client whose app sits in `apps/web` or `web/` with no React in the root manifest, and in every Expo or Swift client. Later upgrades that touch these files get the same.

   BUNDLE's Scope does not include `src/forge/sync.py`, so the builder cannot widen the snapshot inputs. The extended `test_upgrade_to_installed_release` `new` case uses a fake reviewer, so it would pass with the skip lost.

   Case: normal use - upgrading an adopted monorepo client with `apps/web/package.json`, or an Expo app in `apps/mobile`, to the release that ships this story.

   What the plan must state:
   - Either `required()` reads only inputs that `synced()` puts in its snapshot, or `sync.py` (added to BUNDLE's Scope) adds those inputs.
   - `required()` must work without Git.
   - The upgrade test must assert that the upgrade fix takes the review skip.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove BUNDLE: Keep detection for nested apps so they receive the right skills. Prove that the installed-release upgrade ships the frontend, Expo and Swift skills from the base snapshot and reaches Ready without invoking the model reviewer.

2. Advisory: Item 3 asks the builder to "exercise the actual pinned engine" but does not say whether this is a pytest case or a recorded manual run. Fetching engine `0.1.35` needs the network.
   Raise: Plan gap. Known trap for item 3: no network in CI. The existing detector tests use a stub engine through `IMPECCABLE_BIN` and an offline `IMPECCABLE_HOME` (`tests/test_uistandards_close.py:42-118`, `:258-260`). If a builder puts the real-engine run in `test_design_skills` or `test_uistandards_close`, it fails or gets skipped in CI. The phrase "Record the OS and which run used the actual engine" suggests a manual proof run, but the Tests cells do not say so. One line saying "manual proof run, not a CI test" settles it.
   Gain 2, Work 1, Harm 1

## Round 2

No findings.
