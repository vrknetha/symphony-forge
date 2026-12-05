# Settings and command recipes

Use the [coordinator guide](SKILL.md) for the main flow.
In a prototype repo, `--kind <kind>` means `--kind ui`, `--kind backend`, or `--kind mechanical`.

## Choose a command for the work

| The human says | Run |
|---|---|
| "Ask Codex, Claude or Gemini" | `forge ask "<question>" [--model <model>] [--effort <level>]` runs one read-only turn in an agent place. `--model` overrides `[models.ask]`. Without a model, Forge asks a family other than the session’s. Effort applies to this turn. Gemini defaults to high. |
| "Read the plan cold by hand" | `forge read <KEY>`; a started story is read and updated by the runner. Use `forge read <slug>` for a spec or decision |
| "I've amended a plan" | Commit the story plan and record for the runner. For a spec or decision, use `forge read <slug>` |
| "Name this fix" | `forge fix start "<why>" --done "<done when>" --kind <kind> --slug <name>` |
| "Change this fix's Done-when" | `forge fix amend <fix> --done "<done when>" --because "<why>"` |
| "Add to this fix's Done-when" | `forge fix amend <fix> --append "<text>" --because "<why>"` |
| "This fix is too big" | `forge story new <KEY> --from-fix <fix>` |
| "Make it a story" (a fix) | Add the key to the fix's roadmap and commit it, then `forge story new <KEY> --from-fix <fix>` |
| "Make it a fix" or "Just fix it" (a plan with no merged part) | `forge fix start "<its Problem>" --done "<its first Done-when>" --kind <kind>`, then `forge story drop <KEY> --because "Moved to the fix <fix>"` |
| "Stop the remaining parts" (even after a part merges) | `forge story drop <KEY> --because "<reason>"` keeps merged work, closes open part pull requests, frees their files and blocks starts and restarts. |
| "Do it later" (a fix) | `forge fix drop <fix> --because "The owner wants it later"`, then `forge start "Do this later: <its why> (kept on fix <fix>)"`. `fix drop --undo` brings it back |
| "Do it later" (a story) | `forge story drop <KEY> --later`. This keeps the branches, closes open pull requests and pauses the story's parts |
| "Bring it back" (a held or dropped story) | `forge story drop <KEY> --undo` restores the plan, approval and started parts, and reopens pull requests Forge closed. Finish other work using their files first. For old drops, Forge lists pull requests to reopen by hand. |
| "Do it now" (an idea-list entry) | Use the owner’s new words and the idea without its deferral, as in `forge start "Do it now: add dark mode"`. Remove the entry from the main checkout while it waits, or from the new item’s branch once it starts. |
| "Remove this feature" or "We do not need X any more" (in a client app) | `forge start "Remove the <feature> feature"`; the removal is the part's work |
| "Let this fix go over the limit" | `forge fix allow-large "<reason>"` |
| "Run one build round" | `forge work <item>` when land prints it as the next step or a person asks for one round |
| "Choose a builder for one item" | Add `--tool claude`, `--tool codex` or `--tool antigravity` to `forge work <item>`, `forge land <item>`, `forge task start <KEY>/<TASK>` or `forge fix start` |
| "Tell the worker this round" | Resume with `forge land <item> --note "<text>"`. For one round, use `forge work <item> --note "<text>"` |
| "Ask about this code" | For a read across many files, hand the question to the session's `explorer` subagent role. Do a small lookup yourself. |
| "Close it" or "Is it ready?" | Use `forge next` to check readiness. Run `forge close <item>` for an explicit manual close or when a stop gives that step |
| "What were the review findings?" | In the item checkout, `forge close <item> --show` reads the full latest saved review and all finding states without running close. |
| "A person asks to skip the model review" | For a task or fix, run `forge close <item> --no-review --by "<name>" --reason "<why>"` only when a person asks |
| "Land it" | Let the runner move the work to merge. Run `forge land <item>` by hand when the runner cannot continue and the stop gives that step |
| "Land everything that's ready" | `forge land --all`, run in the background; never a hand-made merge lane |
| "Let the agent merge" | The owner runs `forge merge enable` in a terminal outside Claude Code or Codex; never you |
| "Release this version" | Run `forge release <tag>` only on the owner's explicit release instruction, when the default branch's `forge.toml` sets `release_branch` |
| "Is it worth building?" | `forge spec payback --build-days <days> --day-rate <rate>` plus a value group |
| "Save this spec" | `forge spec save <slug>` |
| "The spec is confirmed" | `forge spec confirm <slug> --by "<name>"` |
| "Record the check-back result" | In a fix: `forge spec measure <slug> --result "<result>"` |
| "Record a decision" | `forge decision new <slug>` |
| "The decision is accepted" | `forge decision accept <slug> --by "<name>"` |
| "What does the client still need to decide?" | `forge decision open` |
| "Record the client's answers" | In a fix: `forge decision answer --from <file> --by "<name>"` |
| "Add it to the roadmap" | `forge roadmap add <spec>` |
| "The new spec replaces this roadmap item" | In a fix: `forge roadmap retire <KEY> --by <spec>` |
| "Change a finished story's outcome" | On an existing work branch: `forge story done <KEY> "<outcome>"` |

## Set up or repair Forge

| The human says | Run |
|---|---|
| "Is my setup healthy?" or "Fix my setup" | `forge doctor`, then `forge doctor --fix` for what it can repair. On the default branch, repairs to Forge's files need a clean checkout at `origin/<default>` and use a dated fix `forge-files-<YYYYMMDD-HHMM>`: `forge close <name>`, then merge it like any other. An existing `fix/forge-files-*` branch with no merged or closed pull request blocks another repair, record or not; follow doctor's finish-or-remove step. Finished-work cleanup skips only the open doctor fix. If a repair already used this minute's name, run `forge doctor --fix` in the next minute. A file it holds back as changed by hand: move that change out of the file, then `forge doctor --fix` again. In AGENTS.md, only hand edits inside the `forge:begin` and `forge:end` lines hold the file; your rules outside them stay as written when doctor refreshes Forge's block |
| "Set up a new repo" | Before `forge init`, answer "Does this repo run GitHub Actions?" from the repo's settings: `gh api repos/{owner}/{repo}/actions/permissions` gives `enabled`. Ask the human only if the settings do not answer it. Pass `--actions yes` or `--actions no`; yes uses CI checks, while no selects laptop tests with `checks = []`. Then use `forge init --starter` for a new React app, `forge init --starter python` for a new app whose owner asks for a Python backend, or `forge init` for another stack. Propose a `fast_test` as in step 9 of [Adopt a live app](adopt-reference.md) |

## Change tests, tools or reviewers

| The human says | Run |
|---|---|
| "Change the test command" | Ask, then start a settings fix with `--done` naming `forge.toml` (never its `merge` setting) |
| "Use fewer cold-read or task-review rounds" | Ask the owner which limit to change; then start a settings fix with `--done` naming `forge.toml` to set `cold_read_rounds` or `task_review_rounds` to `1` |
| "Run everything in Claude" | Ask, then start a settings fix with `--done` naming `forge.toml` to set `tools = "claude"`, `workers = "claude"`, and run `forge sync` |
| "Run everything in Codex" | Ask, then start a settings fix with `--done` naming `forge.toml` to set `tools = "codex"`, `workers = "codex"`, and run `forge sync` |
| "Build with Antigravity" | Ask, then start a settings fix with `--done` naming `forge.toml` to set `workers = "antigravity"`. Install Antigravity CLI 1.5.12 or newer and run `agy` to sign in. |
| "Use both" | Ask, then start a settings fix with `--done` naming `forge.toml` to set `tools = "both"` |
| "Change who builds just for me" | Edit `forge.local.toml` beside `forge.toml` in the main checkout. Git ignores it. Every worktree of that clone uses it. |
| "Close takes too long running every test" | In a local-test repo, ask, then start a settings fix with `--done` naming `forge.toml` to set `fast_test`, a command close runs instead of `test`, with `{base}` replaced by the merge base with the default branch (for example `npx vitest run --changed {base}` plus the app's lint command, such as `oxlint` or `eslint`). In a CI-test repo, its pull request check runs the tests that import the changed source files, not only the changed test files (see step 9 of [Adopt a live app](adopt-reference.md)); the nightly full run covers the rest. For browser tests, parallel groups and small pytest selections, see [Slow CI](slow-ci-reference.md) |
| "Change who reviews or cold reads just for me" | Set `reviews` to `codex`, `claude` or `antigravity` in that clone's `forge.local.toml`. Choose a family that did not build the change or write the plan. |
| "Choose a reviewer for this task or fix" | Run `forge close <item> --reviewer <family>`. Forge saves the choice for this item. |
| "Upgrade Forge" | Ask which release, then `forge upgrade <release>`. See [Upgrade Forge](SKILL.md#upgrade-forge). |
