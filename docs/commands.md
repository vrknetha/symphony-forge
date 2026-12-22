# Forge commands

| Command | What it does |
|---|---|
| `forge start "<idea>"` | Choose a fix, a plan, discovery or the idea list |
| `forge init` | Sets up a new repo. In an existing repo, run it without flags in a terminal to review defaults before adoption. Use `--tools antigravity` to select Antigravity. |
| `forge sync` | Writes the generated files for both hosts, the CI workflow and the git hooks |
| `forge ask "<question>" [--model <model>] [--effort <level>] [--new]` | Continues the last conversation in the same checkout and model family. Use `--new` or switch families to start fresh. Every turn is read-only, runs immediately on demand without joining the worker queue, and prints the answer. `--model` overrides `[models.ask]`. Without a model, Forge asks a family other than the session’s. `--effort` sets the thinking level for that question only. Gemini asks default to high. |
| `forge note <item> "<text>"` | Send a note to a local Codex builder, fixer or plan reader. Use `forge note ask "<text>"` for a question in this checkout. Forge never queues a refused note. |
| `forge doctor` | Checks tools, versions, hooks, generated-file drift and CI; one row per problem, each with a fix; `--fix` repairs what it safely can |
| `forge test` | Run fast_test (else test) in the machine test lane; `--round <base>` checks the committed round for up to 120 seconds; `--handback` checks committed proof, UI rules and standalone lint; `--change` runs the change's related tests and checks; `--pytest <base>` picks related pytest tests. |
| `forge handback <target>` | Records a session subagent result and frees its held place |
| `forge upgrade [release]` | Upgrades Forge to the release, or the newest: installs it, has it refresh Forge's files in a fix, and closes that fix |
| `forge next [--queue \| --wait \| --offline \| --watch]` | Shows current GitHub status and a queue preview, the full work queue, new stops, merges and failures as they happen, saved local status, or live runner progress in a terminal |
| `forge next --move ITEM --before OTHER` or `forge next --move ITEM --after OTHER` | Changes the order in this clone. Holds, dependencies and checks still apply. |
| `forge board` | Opens the live board page on this computer; stops after 30 minutes with no page open or Ctrl-C (`--out <path>` writes every item's facts as JSON instead) |
| `forge lanes --json` | Runs from every repo, with the host name for SSH runs, and items that wait for the person; `--box setup --host <name>` sets up your own Linux machine for supported rounds (see SSH setup), `--box off` turns it off; `--runners setup`, `--runners status` or `--runners off` manages the CI runners of the provider that forge.toml's `runners` names |
| `forge stop <item>` | Person only: stops the item's runs in this repo (`--repo <root>` or `--id <id>`) |
| `forge story new <KEY> "<title>"` | Starts a story's branch, worktree and doc (`--from-fix <fix>` promotes a fix) |
| `forge story approve <KEY>` | Read and approve the current story plan in your own terminal |
| `forge story drop <KEY> --because "<reason>"` | Drops a story, keeps its merged work and remote branches, and closes open pull requests for remaining parts |
| `forge story drop <KEY> --later` | Holds a story and its parts |
| `forge story drop <KEY> --undo` | Restores a held or dropped story |
| `forge story done <KEY> "<outcome>"` | Corrects a finished story's outcome on an existing work branch; opens no separate pull request |
| `forge read <KEY or spec or decision>` | Reads a story doc, spec or decision. At the round limit, open story notes become checks for the builders. Specs and decisions keep open notes as accepted risks. An earlier high-harm stop still takes `--resolve more`, `split` or `accept` with `--reason "<human's choice>"`. |
| `forge assign <KEY or KEY/TASK> <login>` | Gives a story or part to a developer and publishes the plan |
| `forge task start <KEY>/<TASK>` | Starts a task in its own branch and worktree; `--tool <family>` chooses its builder |
| `forge task withdraw <KEY>/<TASK>` | Saves a started part locally and removes its branch and worktree |
| `forge task feature <plural> --one <singular> --field '<name>:<kind>'` | Builds a feature from the starter |
| `forge task feature-check <plural>` | Checks that a removed feature left nothing behind |
| `forge fix start "<why>" --done "<done when>"` | Starts a fix from the freshly fetched remote default branch. `--parent <branch>` uses a local Forge work branch, `--slug <name>` names the fix, `--tool <family>` chooses its builder, and `--regression-of <origin>` (`--escape-kind`) links a confirmed regression |
| `forge fix drop <fix> --because "<reason>"` / `--undo` | Drops a fix with your reason, or brings it back, keeping its remote branch |
| `forge fix allow-large "<reason>"` | Records the human's permission for a fix to go over the fix limit |
| `forge fix amend <fix> --done "<done when>" --because "<why>"` | Shows the old and new Done-when before it writes, or links a confirmed regression with `--regression-of <origin>` (`--escape-kind`). Use --append "<text>" instead of --done to add text. The old text and reason stay in its record |
| `forge work <item>` | Runs the first build or a fix round; `--tool <family>` chooses the builder family and `--note "<text>"` guides the round |
| `forge close <item>` | Closes a task or fix; `--reviewer <family>` saves an eligible reviewer for the item; `--show` prints the latest saved review in full, with each finding's open, dismissed or follow-up state, and runs no tests or review; `--no-review --by "<name>" --reason "<why>"` skips only the model review when a person asks, unless an earlier review blocked the item; fixes get one full review; story parts use task_review_rounds, two by default; ordinary findings become named follow-ups at the limit; an open P0 or required finding after two reviews (two blocked reviews for a fix) waits for `--resolve more`, `split` or `accept` with `--reason "<human's choice>"`; use `--resolve switch --tool <family>` with `--reason` to choose a builder for a stuck item; docs-only changes skip local and generated CI tests, and the required tests check passes with a docs-only note |
| `forge merge <item>` | Merges a ready item when the default branch allows agent merges; the story's last task records it done (`--outcome <sentence>` overrides its title) |
| `forge merge enable` | Run by the repo owner in their own terminal: opens the change that lets the agent merge ready pull requests, for the owner to merge |
| `forge land <item>` / `forge land <item> <item> ...` / `forge land --all` | Builds, closes, runs at most one fix round and merges a task or fix where the repo allows agent merges; `--all` closes and merges every change in close, and several named items only those, oldest first, several at a time, with its own close and checks for each item; `--note "<text>"` guides one item's first round and `--tool <family>` chooses one item's builder; run it in the background |
| `forge release <tag>` | On the owner's instruction, atomically advances the release branch to the latest tested default commit and pushes the version tag |
| `forge spec save <slug>` | Saves a spec as a draft |
| `forge spec confirm <slug> --by "<name>"` | Marks a spec confirmed after the human confirms it in chat |
| `forge spec measure <slug> --result "<text>"` | Records the measured result in a confirmed spec's Success measure, dated today; the spec stays confirmed. `forge next` lists the check once every story from the spec is done and its check date has passed |
| `forge spec payback --build-days <n> --day-rate <n> <value>` | Says whether a build pays back: build (three months or less), smallest slice first (up to twelve), don't build, or find out first when no value can be estimated. The value is any of `--hours-per-month`, `--people` and `--hourly-rate`; `--revenue-per-month`; `--incident-cost` and `--incident-chance`, weighed by `--confidence measured`, `estimated` or `guessed` (the default). Use rounded rates, never real salaries. It changes nothing |
| `forge decision new <slug>` | Writes a decision record |
| `forge decision accept <slug> --by "<name>"` | Accepts a decision after the human confirms it in chat, and lists the spec lines that name a rule ID it names |
| `forge decision open` | Lists open decisions, highest first |
| `forge decision answer --from <file> --by "<name>"` or `forge decision answer --defaults` | Records client answers or past-due defaults and marks each source |
| `forge roadmap add <spec>` | Adds roadmap items from a confirmed spec |
| `forge roadmap retire <KEY> --by <spec>` | Marks a pending roadmap item superseded by the spec that replaces it; `forge next` and the board stop showing it |
| `forge hook context` | Session start: prints `forge next` and the story's state |
| `forge hook handoff` | Saves current state before context compaction |
| `forge hook approval` | After the plan and question tools: records approvals and counts human touches |
| `forge hook deny` | Before each shell command: blocks destructive commands, `--no-verify` and `gh pr merge` |
| `forge hook usage` | Records native Claude Code subagent usage in the background |
| `forge hook pre-commit` | The git pre-commit rules |
| `forge hook pre-push` | The git pre-push rules |
| `forge hook merge-roadmap` | Git's merge rule for the roadmap and spotted list |
| `forge hook pr-check` | The required `forge-pr-check`, run in CI from the base branch |
