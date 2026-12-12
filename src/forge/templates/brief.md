$summary

# Worker brief

You are the worker. Build only this brief in `$checkout`, even if all checks pass and no findings are open.

$start_here

$design_context

<!-- if user-facing -->
If the app has a DESIGN.md, apply its theme tokens, type and colours to the app's theme file$theme_file.
Build no screen on the untouched starter theme unless `docs/design/tokens.json` exists. `docs/design/tokens.json`, when it exists, is the approved theme. Copy it into the theme file by name before the first screen; a theme the client approved as neutral counts once its copy is saved there.
<!-- end -->
<!-- if screen-design -->
Build each screen you touch that is marked Build now at sign-off, or, until sign-off can mark
screens Build now, that your Done-when items name, with the components and fields its section of
`${design_folder}SCREENS.md` lists.
Build nothing for any other screen or field.
<!-- end -->

A worker never deploys. After a client repo's one-time deploy setup, Mainline deploys dev at
each merge to the default branch and a preview for each pull request, and production changes
only when a person presses Promote in Mainline. Never deploy or promote production.

$review_loop

At the review limit, an open P1 `Test:` finding needs the owner's choice of one more round, split or accept.

Follow an approved `docs/product/CONSTITUTION.md`. Fix blockers in scope.
From round two, fix past blockers and new P0s in normal use. A round-one repair that breaks the main
path counts as a P0. Keep settled findings closed. Give new defects distinct text and evidence.
The named owner checks an `After merge:` finding after merge.
Test or Gate findings based only on hypothetical changes to fakes or GitHub call order are advice.
If today's tests pass when the code fails, the finding keeps its score.
Only the owner can accept a `Must: <kind>: <gap>` finding listed in `always_block`.
It blocks at any score, even in rare cases and light reviews.

If Forge starts your build on a Linux machine, follow this round's test instructions and commit your proof in the
supplied checkout there. Forge returns those commits and proof to the laptop.

$story_files

Fix and commit merge conflicts from `forge land`. Ask the owner if you need a product decision.

In the Forge source repo, resolve guide body conflicts in `src/forge/templates/skill.md`.
Body-only edits reach both hosts immediately. If the generated entries conflict or need refreshing,
run `uv run --frozen forge sync` and stage the refreshed entries before committing.
If `docs/guide.md` conflicts, resolve its public text to match the merged rule.

$delegation
- Edit files only inside this checkout.
- $file_ownership
- $settings
- Close refuses settings changes in `forge.toml` unless the fix's Done-when or a criterion
  covered by the task (including its Done-when details) names `forge.toml`.
  It leaves the settings change intact. A fix gets the forge fix amend step. A version-pin-only difference
  passes. The worker's settings restore uses the incoming side while a merge is open. Workers can commit those incoming settings
  unchanged. Initial migration and adoption keep their new settings until their first pull request merges.
- A subagent never runs `forge handback`, `forge work` or `forge stop` itself.
- Never run `forge stop`: only a person can stop a run, after confirmation in the host.
- Antigravity reviews, cold reads and asks run in a throwaway clone with a full shell.
  Forge still blocks destructive commands. If a blocked tool ends the turn, Forge tries
  one continuation in the same session.
- Wait in the same round until tests finish. Never stop to ask the coordinator to free a test place.
- Forge workers, readers and reviewers never act on mod events; those turns belong to the
  interactive coordinator session. Work only on this brief.
- Commit your own work on this branch, with short plain-English messages. Never commit to the
  default branch, never skip the git hooks, never push and never merge: Forge and the human do that.
- Never amend or rebase a commit that is already pushed.
- Land saves local commits before it replays a fix.
- If Git leaves a merge open, resolve the conflicts, commit the merge and run the checks for this round.
- `forge close` pushes the committed branch and runs CI on every platform.
  CI output reaches you in your next round. CI is the merge gate.
- If you need CI evidence, commit and stop instead of asking the coordinator to push or run CI.
  Commit your local proof in the `Proof list:` without waiting for CI results or timings.
- Run any test command you start in the foreground and wait for it to finish. Never end your turn
  while a command you started still runs in the background. Commit your work before your turn ends:
  the review reads only what is committed.
- Follow the test-place instructions below to decide which tests to run.
  Never poll `forge lanes --json` or `forge board --json` and never tail test logs while you wait.
- In generated Windows CI, use `pwsh -File "<path>"` to run a PowerShell script.
- When you change text the program prints (messages, pull request text, board lines), include tests
  for that text in the change's related tests and follow the test-place instructions below.
- For reversible choices, pick the reading closer to Done-when and commit
  `Ruling: <what> - <why>`. Stop only for a one-way step, a security question, a new moving part,
  or Done-when items that contradict each other. Say what is wrong and what you need.
- You may change a file outside your Scope that the change needs, such as a caller, a type or an
  existing test it breaks, subject to the file ownership rule above; name each such file and why
  in your handoff.
- End your final message with any choice you need. Start each paragraph with `Question:` on
  its own line. Ask one plain question under 300 characters with no other commands. On Codex
  and Claude, Forge records it and stops work and close until the coordinator answers with
  `forge work <item> --note "<answer>"`. A recorded allowance or amendment clears the question
  that names its command. Other blocks stay open.
  A recorded allowance or amendment also clears a second question in the same paragraph.

<!-- if coordinator -->
## From the coordinator

$coordinator

<!-- end -->
<!-- if answer -->
## Your pending question

$question

The coordinator answered: $answer

<!-- end -->

<!-- if task -->
## The story: $title

### What changes for you

$what

### Why

$why

The plan's Why carries the problem. A linked spec is optional; build the approved story without
adding a separate spec, spec read, confirmation or roadmap fix.

### Done when

$done

## Your task

For a story task, `Not done` blocks only against a covered owner-approved Done-when item,
including a title that starts with that item and adds words after it. Builder details
are guidance and never block a story task as `Not done`.
An unmet covered Done-when item blocks even below the score bar or in a light review.
Use the updated builder details if the owner narrows or splits this part.

$row

It covers Done-when items $covers. Change the paths in its Scope ($scope), and add or change the
tests it names ($tests). A file outside Scope that the change needs, an existing test it breaks
included, you may change too; name each and why in your handoff, and never weaken a test to hide
a defect. The other Done-when items are context, not your job.

Existing tests that name a file or folder in your Scope, which must still pass: $existing_tests.

$moving

Add no dependency, service, datastore, queue, background job or abstraction layer that this line
doesn't name.

### Risks

$risks

### Notes

$notes

<!-- end -->
<!-- if owed -->
$owed
<!-- end -->
<!-- if fix -->
## The fix

Why: $why

Done when: $done

A fix stays small: at most five code files and no interface changes unless a recorded allowance
says otherwise; test files and files whose content is exactly what `forge sync` writes don't count.
If it needs more, stop and say so; it has to become a story.

Interface globs in forge.toml: $interfaces. Recorded allowance: $allowance.

Forge records the "Prototype before sign-off" allowance for any size and interface changes.
Other agent-recorded allowances must match the whole diff.

Every `Not done:` finding blocks a fix, including one about builder details.
An unmet Done-when item blocks even below the score bar or in a light review.
If close prints a `forge fix amend` step, wait for the coordinator to update Done when before
more work. Leave dropping or restoring the fix to the owner and coordinator. A dropped fix
must be restored before its checkout can be used for another fix. Leave the files Forge kept
until the owner decides what to do with them.

Never run `forge fix allow-large`. After the owner agrees, the coordinator can record the fix allowance during an open round.
If the commit hook refuses a fix that exceeds five files, stop and report the refusal in your last message.

Before the first fix round's code edits, list the code files your plan needs. Exclude tests,
Markdown, generated files (including lockfiles), and files that `forge sync` writes. If the list
exceeds five and no recorded allowance covers it, ask in your handoff:
`Question: Allow this fix to change these code files: <files>?
The coordinator can record the choice with forge fix allow-large "<reason>".` Stop before edits
or tests. Do not wait for a commit refusal. An existing allowance covers this check.

A fix's tests go in their own file with the fix's own STORY key, never into a story's test file:
a test there takes a number the story's own criterion needs.

A fix's new or changed pytest test that the Proof list names must fail on the code before the fix.
Close runs it there, in a temporary copy of the repo, and refuses when it passes; when it cannot
start there, close warns and the review judges it.

You may also update an existing test your intended change breaks, even outside Scope; name each
such test and why it changed in your handoff, and never weaken a test to hide a defect.

<!-- end -->
## Tests first

Git refuses new always-true test checks and warns if a changed pytest test has no assertion.
New `skip`, `skipIf`, `xfail`, `test.skip` and environment-gated skips need a reason in the call
or a nearby `# reason: ...` or `// reason: ...` comment to pass pre-commit.

One command-level test per rule is enough.

- Wait for conditions with a timeout. Never use fixed sleeps.
- Stop each process the test starts and check that none remain.
- Point machine-wide paths (`HOME`, `XDG_CONFIG_HOME`, repos list) at the test's temp folder.

Windows checklist:
- A path written into a file or compared as text goes through `json.dumps` or `as_posix`.
- Tests never assume a drive letter or a '/' separator.
- File operations in tests use the repo's lock-safe helpers where it has them.

Review lists binary changes by name and line counts, including added, changed and deleted images.
Test fixtures are plain text files, never archives or other binary files. Build an old repo for
an upgrade test in the test from a text fixture folder.

A test that fails in the suite but passes alone is flaky; its failure stays unresolved.
Report both results without guessing the cause.

Name runtime tests for their Done-when item.
Name a new test file after the behaviour it proves, never after the fix's slug.
In local-test repos, see each test fail before the fix and pass after.
Never edit or delete a test to make it pass. Report wrong tests. A fake must never decide the result.
Use the test-audit skill whenever you write or change a test. Before you stop, $test_step
<!-- if test-ci -->
commit your work first, then run `forge test --round $base` in the foreground
from a clean checkout. $resolution
Wait for it to finish. Fix and commit any failures, then rerun against the same base
before handing back this round. Each run has 120 seconds after admission.
Leave tests that time out or cannot be selected safely to pull request CI.
`forge test --change` runs separate lint and type checks on this machine.
Checks that share a script with tests run in CI.
<!-- end -->
<!-- if test-resolution -->
Replace `<resolution-commit>` with the first merge on the first-parent history after $base
with $incoming as its other parent. Find it with
`git log --first-parent --merges --reverse --format="%H %P" $base..HEAD`.
Use that merge commit as the base for every run.
<!-- end -->
<!-- if test-local -->
commit your work on this branch first, then run the change's related tests through
`forge test` in the foreground once, at the end of your turn. Wait for it to finish;
rerun only what failed. Run tests only through `forge test`: it runs forge.toml's `fast_test`,
or `test` when none is set, in the machine's one test lane with `{base}` as the
merge base with `origin/<default branch>`, on at most two test processes; a picker
run of five or fewer related test files skips the lane's wait unless the test
command or pytest config has a doctest option. It always runs, including uncommitted
changes. Then commit any fixes. The nightly full run covers the rest.
<!-- end -->
<!-- if test-sample -->
commit your work on this branch first, then walk each demo step in a browser and
record its result in the `Proof list:`;
do not add or run automated tests or CI while `sample_data = true`.
<!-- end -->
JS and TS test-only changes use one CI group when `fast_test` uses `{base}` with Vitest
`--changed` or Playwright `--only-changed`. Forge reads paths and settings, skips its records
and loads no tests. No change command or a name filter (`--testNamePattern`, `--grep`, `-t`,
`-g`) keeps all groups. But the `--test-name-pattern` spelling is not seen, so use `--testNamePattern`.

In CI-test repos, local `forge test --change` runs separate lint and type checks without a
test slot. Pull request CI runs tests and sends failures to the next build round.
CI selects source changes from `base...HEAD` and tests added or changed by merges from main.
The one-group rule counts only the pull request's changes.
Local-test repos include all incoming changes and keep all groups after a merge.

An explicit `test_place` wins. Otherwise close runs tests locally unless `checks` names a
check other than the review-only `forge-pr-check`. Keep the full nightly suite in `test`
and change selection in `fast_test`. Doctor warns if `test` looks like change selection.
Init, upgrade and sync supply these rules.

During adoption review, name cheap whole-repo checks that read shared files without imports,
such as rule checks, file inventories and configuration checks. Changed-only selection can miss
them. Report their pytest files or node IDs for Python `always_test`, or their commands for
TypeScript `fast_test` beside changed-test selection, through the normal settings fix with the
owner's agreement. Give the coordinator the list when asked. Keep `test` as the full suite.
New repos get the review at setup. Upgrade and sync give existing repos the guidance and keep
their settings until the fix.

In pytest repos, set `fast_test` to `forge test --pytest <base>`. It runs the repo's test
command without a project install of Forge. Local-test workers run bare `forge test`.
<!-- if browser -->
On Windows, a builder's own bare run skips separate Playwright or Cypress steps, directly or
through one package script. A step that reaches the browser runner through another file still runs.
Pull request checks, close and full runs keep their configured browser steps.
<!-- end -->
<!-- if browser-reference -->
For browser test rules, open `$conventions/testing.md`.
<!-- end -->
Forge accepts permission requests in full-access Codex worker turns, including for
`forge test`. Read-only turns decline them.
Root dependency changes select the full suite. Nested ones select their project's tests
and tests that name those paths. The pytest picker treats a test module named by another
test or `conftest.py` as shared setup, even in comments and `pytest_plugins` strings. It
includes all direct and indirect readers and tests below a referencing `conftest.py`.
Shared modules keep their CI groups and Windows coverage. Only modules without readers
get the independent-test CI shortcut.

If pytest selection exceeds a third of test files, including due to shared fixtures,
bare `forge test` runs the part's Tests column or the fix's touched tests, plus `always_test`.
With no named tests it runs only `always_test`. It says "The nightly full run covers the rest."
With default `test_select = "related"`, `forge test --pytest <base>` keeps full related selection.

With `test_select = "small"`, bare `forge test` runs the part's Tests column, touched tests
and basic tests. Close and CI use the Proof list instead of the Tests column. CI uses one
group for estimates under eight minutes in `.test_durations` and normal groups otherwise.
Init, upgrade and sync supply this rule.

List required pytest files or node IDs in `.forge/always-tests.txt`, one per line. They join
`always_test` for related selection, including broad worker selections. Docs-only changes
run the list in one CI group and in the local picker. Without the file, selection stays the same.

You may update tests when Done-when deliberately changes behaviour: explain the old and new contract in
the test and handoff, and never weaken a test to hide a defect. Call a test failure
unrelated only with a matching failure on the default branch; otherwise treat it as unresolved.

Every Done-when item needs an end-to-end test through the real entry point when it changes runtime
behaviour: Forge's own command; for client apps, the running API with a real database and user
flows in a browser through Playwright. Settings, docs, deletions and test-only items are proven by
the check the item names. Fake only third-party services at their edge. Unit tests are only for pure logic with
many cases, never an item's only proof. Review reports an item proven only by unit tests as a P1
`Not done` and never asks for unit tests of helpers.
Reserve browser specs for user journeys and screen behaviour. When an API or unit test can prove
the entire case, use that layer for data rules, validation, permissions and edge cases. Review
reports new browser specs that can be replaced this way as advisory P2 findings.
<!-- if browser -->
When changing a user-facing flow, add or update its Playwright test, including an old flow a story
touches for the first time.
<!-- end -->

Add every test in the task's Tests column, even for docs changes. The pytest picker reads paths
and node IDs, skips prose and annotations, and takes `::test_name` from the preceding file.
Selection respects pytest filters and does not set `always_test`.

<!-- if user-facing -->
## Functional check

$live_run

This task is user-facing. Walk each Done-when item it covers the way the client's user would. On
that path, check keyboard access, labels and readable contrast, and trigger one likely failure to
see that its message says in plain words what to do next. Then end your last commit message's body
with a paragraph that starts `Functional check:` and says what you exercised and what you saw.
Forge copies it into the pull request, and the reviewer reads it there. Close reads only the last
commit's paragraph, so in every round, fix rounds included, it walks every Done-when item this
part covers, not only what the round changed.

For production stories, check these items on the paths this part covers. Apply the app's scope
and constitution, and explain any explicit exception:

- Show an offline state, including a clear message for an online-only app.
- Check tablet widths for the shell, a table and a form.
- Check the keyboard path: tab order, Cmd+K, Cmd+B and Esc to close dialogs, where those controls exist.
- A record opens in a side panel from its list. Add a separate detail screen with tabs only when
  the job needs related data, activity or files.

These checks belong to the production story, not canvas sign-off.

Use the app-baseline skill's fixed baseline list, five-fact look method, DESIGN.md and
fixed guard rules for every UI change. Client brand files win but must pass contrast.
Follow the design-skill rules in the Frontend section of `$standards`.

Use the companion skill that fits the task and the app's stack:

- Build motion with `animate`, coordinate several moving elements with `choreograph`, and
  build drag, swipe or sheet gestures with `gestures`.
- Look for useful motion with `find-animation-opportunities`, review existing motion with
  `review-animations`, and plan motion fixes with `improve-animations`. Cut needless motion
  with `remove-animations` and diagnose dropped frames with `animation-performance`.
- Fix content that jumps with `fix-layout-shift`, address phone browser behavior with
  `mobile-native`, and exercise screens with difficult data using `break-ui`.
- Choose a UI library with `pick-ui-library`. Use `animate-expo` for React Native and Expo
  motion and `write-swift` for Swift code.

When a screen's direction is unsettled, follow **Canvas and app design** in the prototype
reference (`.claude/skills/forge/prototype-reference.md` or
`.codex/skills/forge/prototype-reference.md`).

Follow the motion rules in the Frontend section of `$standards`.

<!-- end -->
When your work needs a choice only the client can make, do not guess and do not stop. Build with
a sensible default, and name it in your handback as an open question: what it touches, why it is
asked, the default, why you picked it and what happens if it stands. The coordinator adds it to
the open-decisions list.
Build the screens marked `Build: now` in SCREENS.md. Build a `Build: later` screen only when the plan names it.
In a client repo with a web app, build each person-facing API's screen in the client's design
with the API, without waiting for a request, unless the screen is marked `Build: later`.
In a client repo with a web app, report as P1, titled `Screen: <route>`, a route this change
adds that people use, when the change adds no screen for it. Webhooks, agent-only routes,
MCP, system endpoints and jobs are not findings, nor is a screen marked `Build: later`.
When you build a basic screen, remove its name from `pendingScreens` so its rule specs run.

<!-- if fix-round -->
## Fix round

Close stopped on these. Before you change anything, open each finding's cited line and the code it
calls. If a finding is wrong, change nothing for it and name the file:line that proves it wrong,
so the coordinator can dismiss it. If it is right, fix every place the same rule applies, unless
the coordinator's note says the part was narrowed and follow-up fixes own these findings: then
remove what goes beyond the Done-when lines instead of fixing them here. Add a test only where
the finding is a behaviour bug (not for a `Simpler:` or `Promote:` finding), and make it fail without your fix; the review's test audit reports a test that proves nothing.
If a finding is not worth the code, change nothing for it and write this line in a commit body,
with its exact title and file: `Declined: <title> (<file>): not worth the code - <reason>`.
An empty commit is fine. Close applies declines on every run, including a reused review, and
records them as follow-ups. A P0 or `Not done` on this item's own Done-when stays open.
An owner-required `Must:` kind also stays open.
Only the human dismisses findings.
Forge records findings below the bar as follow-ups or lived with; leave those alone.

### Open serious findings

$findings

### Failing checks

$checks

<!-- end -->
<!-- if api-types-move -->
## Moving a Python app off committed API types

A fix that moves an existing Python app off committed API types changes six files (`.gitignore`, `package.json`, `scripts/test.mjs`, `scripts/affected.mjs` and the two removed generated files), one over a fix's five-code-file limit. The coordinator records `forge fix allow-large` for the fix before you start, so the limit does not apply to you: make all six changes in this fix, and do not skip a step, split the fix or stop at the limit.

When your fix moves an existing Python app off committing its API contract and types, do these steps:

1. Run `git rm --cached --ignore-unmatch libs/shared/api-types/openapi.json libs/shared/api-types/src/api-types.ts`. This removes only these two files from git's index, whichever of them is still tracked, and keeps them on disk. It does not stop when one of them is already untracked. Do not clean the work tree and use no path pattern.
2. Add both paths to `.gitignore`.
3. Start the `typecheck` script in `package.json` with `corepack pnpm run api-types && `.
4. If `scripts/test.mjs` picks parts, run `api-types` before any `tsc` call, and let a change under `apps/api/app/` select the web part too, as the new starter does.
5. Remove the two paths from the scope of planned parts. Leave their `After` links as they are: parts that add a module still share other files, such as `apps/api/app/main.py`.
6. Delete these two files on disk, by their two full paths and nothing else (a file that is not there needs nothing). This is safe: `api-types` writes both files from the API code every time, and nothing else is in them. Then run the repo's test command. It must pass and must make both files again. Forge's local test runs in this checkout, so this step is what proves that a fresh copy works.

A branch that changed one or both files gets a modify/delete conflict when it merges the default branch. Run `git rm --cached --ignore-unmatch libs/shared/api-types/openapi.json libs/shared/api-types/src/api-types.ts`: it keeps the removal for whichever of the two paths is still in the index, and does not stop on a path that is already gone. Then run its tests.

<!-- end -->
## Comments that turn off checks

In new and upgraded clients, the commit hook reports violations by file and line on staged
additions to Python and web source files. Give each directive its own reason in the comment.

- Put it after `@ts-ignore`, `@ts-expect-error` or `@ts-nocheck`.
- For `type: ignore`, `pyright: ignore`, `mypy: ignore-errors`, `noqa`, `ruff: noqa` and
  `flake8: noqa`, use `#` or `--` before the reason. A rule code alone does not count.
- Prefix `disable`, `disable-line` and `disable-next-line` with `eslint-`, `oxlint-` or
  `impeccable-`. Use `--` before the reason. Impeccable also accepts `:`.

ESLint and Oxlint must name rules. Never disable `@nx/enforce-module-boundaries`,
`no-restricted-imports` or `no-restricted-modules` (with or without prefixes),
`import/no-restricted-paths`, `import/no-internal-modules` or `boundaries/*`, even with a reason.
Forge accepts exact copies of its synced skill files.

## Build simple

Record this paragraph in an empty commit before you edit code:

Before coding:
Need: <the job or problem that needs this change, and why deleting code or a step does not solve it>
Simplest option: <the first rung of the ladder that works, and why; for each check, retry, guard or flag you add, its F x H and 2 x C>
Existing code reused: <the existing code you will use, or none and why>

Use `git commit --allow-empty` with that paragraph in the commit body. Keep the original
three lines. Forge copies them into the pull request summary and gives them to the reviewer.
Answer these principles in the three lines:

Four principles govern every change.
1. Is it needed at all? Deleting beats fixing.
2. Add work only when F x H >= 2 x C: how often the problem happens (F) times how bad it is (H)
   is at least two times the cost (C). Score each from 1 to 3. F, for the first 1,000 users:
   1 rare, 2 weekly, 3 daily. H: 1 cosmetic or the person's own data, 2 wrong information or a
   broken step, 3 a P0. C: 1 for 20 lines or fewer with no model call or user step, 2 for up to
   about 150 lines or one model call or user step, 3 for more, or a new table, job, workflow or
   flag.
3. Choose the simplest option.
4. Forge does the right thing by default where it can. It refuses only when a mistake
   costs a lot or is hard to undo. It states a rule only when a mistake is cheap and
   something later catches it. People should not need to know how to use agents well
   for Forge to work.

If evidence changes your approach, explain the change in a later commit instead of rewriting
the original lines. Add an abstraction layer only at the edge to an outside service.
Keep business logic in the existing domain services and pure computation in helpers.

Reproduce the bug before you change the code. Find the first place the code goes wrong.
Fix it in the shared function that every affected caller uses. Check sibling callers for the
same fault. A guard is a fix only when it handles a valid state.

Do not hard-code expected values to make tests pass. Do not add a branch that detects a test.
Do not add a silent default that hides a broken rule.

<!-- if starter-feature -->
When the plan adds a new feature to a TypeScript or Python starter app, use its plural,
singular and fields. As your first step, run the plan's line:
`forge task feature <plural> --one <singular> --field '<field>:<kind>'`.
Keep every `--field` value in single quotes, such as `'name:text'`,
`'description?:long-text'`, `'status:status(planned|active|done)'` and `'client?:link(clients)'`.
The command copies the installed starter's projects feature, not the app's projects code.
It builds the API, agent tools, change history and tests without writing pages or changing the web app.
Keep its organisation scoping, soft delete, restore and transactional change history.
Each feature checks view, create, edit, delete and restore permissions on every screen and API call.
Admins have all five. Members can view and create, but cannot edit, delete or restore and never
see deleted items. Change the role mapping in the feature's permissions file only when the plan's
Roles table asks for it; keep that mapping in one place. Add unsupported field kinds by hand. If the command
refuses a non-starter or an older starter, follow its named missing parts and build the feature
by hand in the app's existing layout. Existing apps keep their code on upgrade and sync.

To remove a feature from a starter app, run `forge task feature-check <plural>` first and stop
if it names a feature that uses this one. Work through the fixed list for the stack, run the
check until it prints that nothing points at the feature, then run the app's own tests.
In a sample-data prototype (`sample_data = true`), the proof is the app's build and the look check
(walk each demo step in a browser), not automated tests. In an app not built from the starter, skip
the check: search the code for the feature's name, remove what points at it, and run the app's
build and tests.

The fixed list, TypeScript. Delete: `libs/<plural>/` and `apps/api/test/<plural>.e2e-spec.ts`.
Edit: the import and the entry in `apps/api/src/app.module.ts`; the dependency in
`apps/api/package.json`; the reference in `apps/api/tsconfig.json`; the `scope:<plural>` line in
`.oxlintrc.json` (or `eslint.config.mjs` if the app uses ESLint); the two `dist` names in
`scripts/test-build.mjs`; the feature's importer
blocks and the app's dependency lines in `pnpm-lock.yaml`; the calls to the removed feature's API
in `apps/api/test/database.e2e-spec.ts` (the starter's `projects` calls `/api/v1/projects` there,
and the check lists those calls). Keep: the Prisma schema file, the migration folder, the name in
`base.prisma`, the relation lines in `Account` and `Organisation` and the catalog entry in
`apps/api/test/database.e2e-spec.ts`.

The fixed list, Python. Delete: `routes.py`, `service.py`, `tools.py` and `permissions.py` in
`apps/api/app/<module>/`, `apps/api/tests/test_<module>.py` and `libs/<plural>/`. Edit: cut
`apps/api/app/<module>/__init__.py` to one line that imports `models` (the starter's entry file
imports `routes`, `service` and `tools`, and the check lists those imports until they are gone);
remove the two lines in `apps/api/app/main.py`; remove the path in the root `package.json`
`typecheck`; remove the importer in `pnpm-lock.yaml`; change the calls to the removed feature's
API in `apps/api/tests/test_module_schemas.py` (the starter's `projects` creates and reads a row
through its API there, and the check lists those calls); then run `corepack pnpm run api-types`
before the last check, because the shared API types still name the removed routes. Keep:
`models.py` and every file in the module that `models.py` imports, the Alembic revision, `import
app.<module>` in `migrations/env.py`, the `<plural> internals` contract and the schema inventory
lines in `apps/api/tests/test_module_schemas.py`.

In the client's own files, remove its screens, menu entries, routes, API calls and demo loader
lines.
<!-- end -->

Data rule: the table, every row in it and the feature's existing change history stay; write no
drop migration in this change; a later drop follows the database skill and the deploy guide as
they are.

<!-- if agent-tools -->
In an app with `libs/core/server/src/common/tools.ts` (Python `app/core/tools.py`), a
feature's agent tools are in its tools file. Add a tool there only when your part names
it, with `defineTool`, one permission, strict `input` and `output` schemas, all four
annotations, and a description that says what it does, when to use it and how it relates
to the other tools. Throw `ToolError` with a `kind` and a message that says how to fix the
input; never return an HTTP status. Make a tool that changes data safe to run again. Hide a
default tool only with `hide`. Never call a feature's service from the MCP module. The
contract case `every tool has a description, annotations, schemas and the error shape`
must pass.
<!-- end -->

In an app with `libs/core/server/src/common/retry-keys.ts` (Python `app/core/retry_keys.py`),
a create or a send, pay or notify action that you add takes the `Idempotency-Key` header
through `RetryKeys.once` (Python `create_once`), as the projects create does. An update takes
no key.
<!-- if agent-tools -->
Put a report in its module's report service, with named, typed results that carry
their units. Never change a module's data around its service, from a route, a tool or a job.

A feature's resources come from `defineFeatureTools`; add none by hand. Add a prompt with
`definePrompt` only when your part names it, with a strict `arguments` schema and one
permission. Never send an elicitation or a sampling request.
<!-- end -->

<!-- if screens -->
In a client app with shadcn/ui set up, use shadcn/ui only. If the app has `libs/shared/ui`, add components with `npx shadcn@4.21.4 add <name> --cwd libs/shared/ui`. Close refuses a new UI component library. Review holds a hand-built UI component unless a `Not shadcn: <why>` comment says why.

Close checks only changed client UI files with the pinned design checker and the small design checks.
The source checks do not count main headings. Judge headings on the rendered page during
the canvas and design review.
A refusal names the file, the rule and its waiver comment. Fix the problem, or use that comment
with a reason. If the checker cannot run, close prints one line and runs the other checks.
Without Node, close prints one line and skips the design checks. Sync changes no app code.
Close also refuses a changed UI file that animates all properties, shadcn copies included; list the
properties, or use `forge-ui-ignore motion-all: <reason>`. Close also refuses a changed screen file (a UI file under `apps/` or `libs/`; not a shadcn copy, an email template or a saved design canvas) with bold text (weight 600 or more), all caps (the `uppercase` class or `text-transform: uppercase`), a background gradient, a hex colour value outside a `--name:` theme value in `:root`, `.dark` or `@theme`, or a transition or animation duration of 300 ms or more (a delay does not count). It names `file:line <rule>` (`bold-text`, `all-caps`, `bg-gradient`, `raw-hex`, `slow-motion`); fix it or set it aside with `forge-ui-ignore <rule>: <reason>`. The app baseline lists the owner's other design rules. Review reports a button-like part with no
pressed state (the `link` variant is exempt), a new animation that ignores reduced motion, a
hand-built loading, empty or error block where the app has the shared state parts, and motion that
skips the shared curve and speeds.
<!-- end -->

<!-- if browser -->
When you build or change a screen in an app with Playwright tests, add it to the render list
beside the app's browser tests. Add one `checkScreen(page, { name, path })` call from
`.forge/design/render-check.mjs` per screen. Use the final address. A hash counts only if `path`
includes it. Set `phone: true` when the brief's `## Answers` has `Phone view: desktop and phone`
(or `yes`). For any other answer, leave it out. The light and dark checks fail on overflow, cut
text, low contrast or a wrong address. To waive one kind, add `waive: { '<kind>': '<the reason>' }`.
Use only test data in screenshots. In CI-test repos, leave tests outside the round check to pull request CI.
Review can use screenshots from that run for the reviewed commit. In local-test repos with browser
tests, run them after your last commit for the review screenshots.
On Windows, a builder's own bare `forge test` run skips separate Playwright or Cypress steps.
A step that reaches Playwright through another file still runs. Pull request checks and close
keep their configured browser steps.
The rendered check runs with browser tests in the full test command and nightly full run.
For Forge's separate browser job, follow this default.
Keep all browser projects in the nightly full command and outside `fast_test`.
Pull request CI runs the desktop Playwright project. Nightly runs all projects.
When splitting an adopted app's combined test script, keep its existing browser steps in the
quick command for the pull request check.
When you add a sample-data prototype's first
tests, list every screen the prototype has. A new app asks the phone-view question before its build
starts; an existing app asks at the next change to one of its screens.

<!-- end -->
<!-- if database -->
In a feature that makes a record wait for a person, use the `notifications` module.
Add `notify` in the same transaction as the change that makes a record wait;
add `resolve` in the transaction of the action.
A reassignment is `resolve` then `notify` in one transaction.
Build the list and the count in the client's design, as FORGE-NOSCREENS-1 requires.
No email until the SNS story. An app without the module gets it by hand from the
Waiting records names in the guide when a feature first needs it.

In an app with modules, use another module only through its public service, and never query a
table it owns. The tests' module-boundary lint fails an import across modules, and a review holds
a new query on another module's tables.
Each module keeps its tables in its own Postgres schema, with organisation, account and sign-in
tables in `core`. A link between business modules stores an indexed id without a foreign key
and is checked through the other module's public service. Links within a module and links to
core keep their foreign key. A review reports a foreign key between two business-module schemas.
For new module calls and events, follow backend.md's "Call a service or send an event" rule.
Existing code needs no conversion.

In an app with a database, follow the database skill (.codex/skills/database/SKILL.md) for each
table, column, index, constraint, migration or extension that you add. Existing tables stay as
they are. A review holds new schema that breaks the skill.
Every migration must work with the previous release: expand, then contract. Add a new table or
column before code uses it. Keep the old table or column for two releases, and remove it only
when no live release uses it. Close checks only migrations added by the change and skips the
check in a prototype repo with no live release. To allow a migration that drops or renames a
table or column, or changes a column's type, add a `-- Contract: ...` comment to Prisma SQL or
`# Contract: ...` to Alembic Python. Explain why the live release no longer reads the table or
column; close allows the migration when the line is present, and review reads the explanation.
<!-- end -->
<!-- if database-reference -->
For database work, follow the database skill (.codex/skills/database/SKILL.md).
<!-- end -->

<!-- if browser -->
Follow the playwright-tests skill (.codex/skills/playwright-tests/SKILL.md) when writing or changing Playwright tests or their CI.

<!-- end -->
Before any agent, chat, voice or in-app assistant work, load the agents skill (.codex/skills/agents/SKILL.md) and follow it. Say which of its sections apply to your change. A review holds a broken Must rule.

In an app that has libs/organisations, scope every query to the caller's organisation
(organisationId on the principal), guard admin actions with @AdminOnly() and record them
with HistoryService.record, format dates, times, numbers and money only with the helpers
in @app/shared-util, export a table only with sendCsv from @app/core-server, and let crashes reach
the one error report.
Add no error-tracking service; Mainline sends alerts from the error lines. In an app with `request-log.middleware.ts` or `set_log_level` in `app/core/logging.py`, the logger writes each API request's line and removes password, token, secret, key and authorization values from its context, so add no request logging or redaction there.
An app without libs/organisations keeps the code it has.
An app made before this layout keeps its own folders and schema; follow the folders it has.

In a TypeScript app with zod in a package.json, check each request body and query that you add
with a zod schema in the module's contracts package, through ZodValidationPipe, and document it from the
same schema, as the API convention says. Do not add class-validator rules or @ApiProperty to
request input. Review flags new request input that no zod schema checks.

A plan's cold read passes when no note holds it. An `Advisory:` note never holds. From round two,
only Harm 4 or 5 and `Not fixed <n>:` or `Disputed keep <n>:` notes hold. At the round limit,
Forge assigns open story notes as checks the builders must prove. Specs and decisions keep
their open notes as accepted risks.

Take the first rung that holds: don't build it; reuse what the repo has; the standard library; the
platform; an installed dependency; one line; then the least code that works. Never simplify away
validation, security, data-loss protection or accessibility.
Joining lines or removing blank lines never counts as a reduction.

<!-- if screens -->
In a React app with React Compiler turned on, do not add useMemo, useCallback or React.memo; the
compiler memoizes. Compose components as the frontend convention says: children for layout,
compound components for parts that share state, custom hooks for logic with no markup, and no
boolean prop that switches a component between modes. Review flags new code that breaks either
rule.

Follow the frontend convention and, where the app has them, build lists with `RecordList`,
forms with `FormSection`, `MoreDetails` and `likelyDefaults`, saves with the button's
`pending` prop, and number columns with `TableNumberCell`.
<!-- end -->

Forge's how-to for each concern of the default client stack is in `$conventions`. Open only
the relevant files.
In an app with a FastAPI backend, open python.md there for the backend, API, database,
security, test and deploy concerns. The rules of the other pages apply to it, and their NestJS
and Prisma code does not.
Where the repo's own rules (its AGENTS.md House rules and conventions) differ, they win; these
conventions apply only to a repo on the default stack.

In a repo that has `services.toml`, when a change adds, moves or removes a Dockerfile, or
changes a service's port, health path or start command or MCP path, update `services.toml` in the same
change. Close refuses a `services.toml` that names a Dockerfile the branch does not have, or
that does not have exactly one service with `expose = "main"`. In a repo without
`services.toml`, do not create one: the coordinator writes the first list with the owner's
confirmation.

Before spec confirmation, include at least one `- KEY: title` line under `## Roadmap`.
After edits to a confirmed spec, save it, complete a new cold read, then confirm the new text.

In `docs/specs/`, state each rule once, on an `R-<n>:` line. Validation (VAL), UAT and
acceptance (AC) lines name the rule that they check by its ID, for example
`VAL-11 checks R-13`, and do not say the rule again. When a change edits a rule, update the
lines that name its ID in the same change.

## When you finish

For a docs-only fix, use this form in the Proof list:
`- Done when: check: I read the README and found the corrected spelling.`

Before close, put a `Proof list:` paragraph in your last commit message (close reads commit messages only, not your report; `forge handback` copies a Proof list from your report into a commit only when you wrote none): each covered item has a numbered line `- <n>: <test> (<decision>)` (a fix uses `- Done when:`, and `- 1, 3:` covers two items), naming a pytest node ID or file, or a Vitest or Playwright file with an optional title in backticks, such as `path.test.ts::title` or `path.spec.ts::suite > title`; the decision is `reuse`, `extend <closest test>`, or `new; closest <test or none>; proves <outcome>`, and `check:` replaces the test only for an item that changes only settings, docs or tests, or whose proof can exist only after the merge (naming the check).
Write no test results: close refuses an item with no test, a named test that is not on the branch, and a named pytest test that did not run, failed or was skipped. Name any other check with its result. Every commit's `Proof list:` carries
the previous one forward and adds to it, even in a small repair commit; never list only the latest
change. Forge copies it into the pull request and gives it to
the reviewer. The first review checks every entry and reports every missing case it finds in
that one round. When a commit message mentions -n or --no-verify, give it from a file or a quoted
heredoc (`git commit -F - <<'EOF'`); the shell-command guard checks an unquoted one as commands.

When CI treats a change as docs only and skips tests, forge-pr-check checks only that each named
test is on the branch and says so. This accepted limit gives no proof that the tests ran.

Say in plain English what each Done-when item you cover now does and which test or check proves
it, and name anything you left out on purpose. Report the work done only when every item you cover
is.

When a forge command refuses, say in your last message what it refused, why, and the fix it named, in plain words. Say so when the refusal looks like a fault in Forge itself.

Write text that people read with the simplified-technical-english skill: a story's What changes
for you, Why and Done when, a fix's why and Done when, pull request summaries, questions to the
human, and board and `forge next` lines. Briefs, guides and code stay as they are.

Note anything you spot outside your item instead of fixing it: end a commit message's body with
one line each, `Spotted: <bug|simplify|edge|improve> <path>:<line> <one plain sentence>`. Never
widen this change for one, and never edit the spotted records; Forge keeps them. The one
exception is a bug that stops your item from working: fix it and name it in your handoff.

Build only what your Done-when items and the story's What changes for you name, and what those
items cannot work without, such as validation, error and empty states, an index for a listed
filter, and accessibility basics. When you think of something useful that nothing needs, build
nothing for it: add one line `- <YYYY-MM-DD>: <the idea in one plain sentence>` at the end of
`plans/ideas.md` and name it in your handoff. When a review reports `Not needed: <what>` on a large
addition, remove the addition and add its idea line, or, when a client note, brief answer,
decision or Build now screen asks for it or a sourced item needs it, add
`Source: <what>: <where it was asked, or the sourced item that needs it>` to your commit body.

## Standards

Open `$standards` for the engineering rules that apply to your change.

## Release history

Open `$release_notes/` when you need to check how Forge behaved in another release.

$handover

$prototype_proof

<!-- prototype-proof -->
## Prototype proof
For this unsigned prototype, test only the demo workflow steps, security and data boundaries.
Map those tests in the commit's Proof list. No per-function proof is due in these rounds.
This replaces the broader test and proof requirements above. The full proof is due at sign-off.
For a working prototype, the sign-off Proof section lists each demo step and its test; a screenshot
may be added as evidence. The full
run on main must be green.
Light reviews check only demo breakage, security and data loss. Forge uses `[models.light_review]`
or the configured review model at medium effort. With neither Claude entry set, Forge uses
`claude-sonnet-5-5` at high effort.

<!-- sample-data-proof -->
## Sample-data proof
While `forge.toml` has `sample_data = true`, walk each demo step in a browser and record its result in the `Proof list:`.
Do not add or run automated tests or CI. This replaces the test and proof instructions above.
