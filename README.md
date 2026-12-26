<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/hero-light.svg">
  <img alt="SymphonyForge — A software factory for your repository: Idea, Plan, Approve, Build and Review, Merge" src="docs/assets/hero-light.svg" width="100%">
</picture>

[![PyPI version](https://img.shields.io/pypi/v/symphony-forge?style=flat-square&color=1D4ED8)](https://pypi.org/project/symphony-forge/)
[![Python 3.11+](https://img.shields.io/pypi/pyversions/symphony-forge?style=flat-square&color=0F766E)](https://pypi.org/project/symphony-forge/)
[![License: MIT](https://img.shields.io/badge/license-MIT-59636E?style=flat-square)](LICENSE)

# SymphonyForge

**A software factory for your repository.**

Describe a change in Claude Code or Codex. For a feature, Forge drafts a plan, has a second agent read it, and asks you to approve it once. Its background runner then gives each ready part to a builder and takes it through review and tests to a pull request you can merge.

Install from PyPI with `uv`:

```sh
uv tool install --python 3.11 symphony-forge
```

Open your agent in a GitHub repo and say:

**“Set up Forge in this repo. My first idea is to let users export their search results as a CSV. Show me the plan.”**

SymphonyForge is inspired by OpenAI’s [Symphony specification](https://github.com/openai/symphony/blob/main/SPEC.md). OpenAI does not publish or endorse Forge.

## Results so far

Forge's own repository, 2026-12-16 to 2026-12-24 (UTC).
The counts include fixes and story parts that merged in these nine days.

| Work | Merged | Median start to merge | Merged in one round | Merged within two rounds |
| --- | ---: | ---: | ---: | ---: |
| Fixes | 95 | 29 min (95 of 95) | 41% (25 of 61) | 69% (42 of 61) |
| Story parts | 88 | 715 min (88 of 88) | 3% (1 of 31) | 19% (6 of 31) |
| Total | 183 | — | 28% (26 of 92) | 52% (48 of 92) |

Median human touches per story: 2 (15 of 17 stories).
A story counts when its last approved part merges in these nine days.
The median uses stories with complete touch counts.

Times use the recorded Forge start and the GitHub merge time. Round counts use Forge's pull request summaries.
Each result shows how many records it uses. A dash means there is no value to report.

## Follow one change

Here is a worked example of that CSV export request.

In a live app (or after prototype sign-off in a new project), you describe the feature in chat. Because it adds a new endpoint and a button, Forge starts a **story** (a planned change that touches an interface or more than five code files) and drafts a short plan in plain English.

Before you see the plan, Forge runs a **cold read**: a second agent that did not write the plan checks it for gaps. On this request, the cold reader asks: *Does the CSV export include every matching row from the search, or only the current page?*

The planner updates the plan to answer that question and adds a clear finish line (called a **Done-when** item):

> Clicking Export CSV downloads all rows matching the active search filter, up to 10,000 rows, with the same columns shown in the table.

Now Forge asks you to approve the plan once. You read the short summary and Done-when list, not the internal code steps, and approve it (in Claude Code you approve in Plan Mode; in a regular Codex chat you type the approval line Forge shows).

After approval, a builder writes the code and an end-to-end test that runs a filtered search across multiple pages, clicks Export CSV, and checks every returned row. That test and the code review appear on the **pull request** (the proposed change waiting to join the main branch).

## On the factory floor

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/factory-floor-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/factory-floor-light.svg">
  <img alt="The SymphonyForge factory floor: Idea, Plan, Cold Read, Approve, Build, Review and Test, and Merged, with the Background Runner managing free builder and test slots" src="docs/assets/factory-floor-light.svg" width="100%">
</picture>

Once you approve a story, Forge's background runner takes over. You can close the chat.

Each ready part of the plan runs in its own Git **branch** (a separate line of work) and its own folder, so builders do not overwrite each other. Depending on your repository settings, a builder on Codex, Claude, or Antigravity picks up the part. As one part finishes and its dependencies clear, the runner fills free builder and test slots with the next ready part.

Small changes take a shorter path called a **fix** (at most five code files and no interface change). A fix skips the story plan and approval, but still runs in its own branch with tests and a code review.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/family-pairing-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/family-pairing-light.svg">
  <img alt="Builder and reviewer grid: Codex, Claude, and Antigravity as builder rows and reviewer columns, with the three same-family cells crossed out. Caption: You choose the reviewer. It is always a different family than the builder." src="docs/assets/family-pairing-light.svg" width="100%">
</picture>

When a builder finishes, Forge runs an automatic code review and the repository's tests (in GitHub **CI** — continuous integration — or locally, depending on the repo). Documentation-only changes skip tests, and sample-data prototypes can skip tests and CI. With `reviews` unset, Codex reviews Claude and Antigravity work; Codex-built work is reviewed by Codex until Claude passes Forge's recorded review cases; set `reviews` in `forge.local.toml` to choose.

Every review finding gets three scores — Gain, Work, and Harm — so serious problems block the merge while minor findings stay recorded (and some become follow-ups). Full scoring rules and round limits are in the [Forge guide](docs/guide.md#how-forge-weighs-a-note).

For a stage-by-stage walkthrough from idea to release, see [How Forge works](docs/how-forge-works.md).

## Where you decide

Agents do the routine work. You step in at three points:

- **Plan approval:** Nothing in a story is built until you approve its summary and Done-when list once.
- **Questions that change scope:** If a builder or reviewer hits a choice that changes what users get, or a required check cannot pass within the review limit, Forge stops that item and asks you. Other unrelated ready work keeps moving (a shared test failure on the main branch can hold several affected items until one fix repairs it).
- **Merging:** By default (`merge = "human"`), Forge marks the pull request ready only after review and tests pass, and you click merge. Set `merge = "agent"` in `forge.toml` if you want Forge to merge ready pull requests for you.

Early prototypes have one exception: before client sign-off, Forge lets prototype work run as fixes and lets the agent merge ready prototype changes so you can reach a live demo faster (see [Start a prototype](docs/start-a-prototype.md) and [decision 0095](docs/decisions/0095-prototype-before-stories.md)).

## Try it in your repo

You need `git`, the GitHub CLI (`gh`, signed in with `gh auth login`), `uv` (from [docs.astral.sh/uv](https://docs.astral.sh/uv/)), Python 3.11 or later, and Claude Code or Codex (or both). Check your installation with `forge --version`.

Choose the entrance that matches your repository:

- **Empty GitHub repo:** Clone the empty repo and run `forge init --actions yes` or `forge init --actions no` (according to whether the repo uses GitHub Actions). Forge creates `forge.toml`, starter docs, and agent instructions, makes the first commit, and turns on branch protection for the main branch where the GitHub plan offers it.
- **Live app repo:** Ask your agent to adopt Forge. Forge opens a setup pull request so you can inspect the proposed rules, hooks, and checks before merging, while keeping your app code intact (see the [live-app adoption guide](src/forge/templates/adopt-reference.md)).

Every Forge repository pins its exact version in `forge.toml`, and Forge prints the matching install command if your installed version differs. On each new clone, run `forge sync` and `forge doctor` to install Git hooks and check your setup.

## When you come back

Close the chat whenever you want. When you return, run `forge next` (or ask your agent "what's next?"). It answers "What needs me?" in plain English: free builder and test slots, ready pull requests, any item waiting for your decision, and the exact next command.

Run `forge board` to open a local status page in your browser showing every story, task, and fix in progress, along with an **Insights** view for delivery pace, cycle time, review catches, and AI token spend.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/board-now-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/board-now-light.png">
  <img alt="SymphonyForge live board showing items needing human attention, stage columns from Planned through Merged, and active stories with progress bars" src="docs/assets/board-now-light.png" width="100%">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/board-insights-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/board-insights-light.png">
  <img alt="SymphonyForge Insights view showing executive summary metrics, AI spend and token usage by stage and model, and quality and rework breakdown" src="docs/assets/board-insights-light.png" width="100%">
</picture>

Run `forge ask "<question>" [--model <model>] [--effort <level>]` for a read-only answer from Codex, Claude or Gemini. Use `--effort` to set the thinking level for that question only. Gemini asks default to high.

Use `forge note <item> "<text>"` to reach a local Codex builder, fixer or plan reader during its turn. For a question in this checkout, use `forge note ask "<text>"`. If Forge refuses the note, it shows the next step and leaves the text with you.

Forge tracks ideas recorded through `forge start` from Git history and the local ideas file, so an idea stays visible until it ships in a release or you drop it — including the gap between a merged pull request and the release tag (see the [v1.2.54 release notes](src/forge/release-notes/v1.2.54.md)).

See the [v1.2.71 release notes](src/forge/release-notes/v1.2.71.md) for the latest changes.

## Security and trust model

SymphonyForge runs coding agents locally in isolated Git worktrees with broad file and command access so they can build and test changes unattended. Human approval gates every story plan, scope question, and (by default) every merge (`merge = "human"`).

- **Worker environment isolation:** Workers receive an allowlisted shell environment — host cloud credentials, PyPI/publish tokens, GitHub tokens, and Slack tokens are stripped, and provider API keys are scoped to their own worker family.
- **Explicit Slack trust:** `forge-slack listen` accepts wakes only from explicitly configured users and bots; unlisted channel members and Slack guests are ignored.
- **Loopback-only board:** `forge board` listens only on `127.0.0.1` with a per-run random token and strict Content Security Policy.
- **Command guard scope:** Forge's hook guard blocks common accidental destructive commands (`rm -rf`, `--no-verify`, force-push to default branch); it is a guardrail against mistakes, not a security sandbox.

Read [SECURITY.md](SECURITY.md) for the full trust model and vulnerability reporting instructions.

## Inspect a real change

Forge builds itself with this same process. To see a real pull request with its proof list, automatic code review, and CI checks alongside its plan, inspect [PR #105](https://github.com/knacklabs/symphonyforge/pull/105) and its [story plan](plans/FORGE-IDEATRACK-1.md) (*Track every idea until it ships or the owner drops it*).

### Learn more

- [Architecture](ARCHITECTURE.md): package layers, Git-backed state, runner recovery, and intentional tradeoffs.
- [Security](SECURITY.md): trust boundaries, worker environment isolation, and reporting vulnerabilities.
- [Contributing](CONTRIBUTING.md): local setup, fast targeted test commands, and fork PR workflow.
- [Forge guide](docs/guide.md): commands, scoring tables, review round rules, upgrading, and releasing.
- [Start a prototype](docs/start-a-prototype.md): checklist from an empty repo to a live demo.
- [Release notes](src/forge/release-notes/): what changed in each Forge release.
- [Standards](src/forge/standards.md): engineering rules every worker follows.

### Run the contributor tests offline

With network access, run this once from the checkout. Use a directory outside
the checkout and your pytest cache and temporary directories.

```sh
python3 scripts/prepare_test_tools.py "$HOME/.cache/forge-test-tools"
```

The setup command needs Git, uv 0.9 or later, Node.js, npm, Corepack and Go on
your path. It reuses a complete directory when the pinned inputs match.
Run it again after an interrupted setup or when the pins change.

Select that directory and pass its cache paths to uv before pytest starts.

```sh
export FORGE_TEST_TOOLS_DIR="$HOME/.cache/forge-test-tools"
export UV_CACHE_DIR="$FORGE_TEST_TOOLS_DIR/uv"
export UV_PYTHON_INSTALL_DIR="$FORGE_TEST_TOOLS_DIR/python"
export UV_OFFLINE=1
uv run --frozen --python 3.11 pytest tests -q -n auto -o faulthandler_timeout=120 --timeout=150 --timeout-method=thread
```

In PowerShell, set the same values with `$env:NAME = "value"`. The test
installers use the prepared inputs and still install into their private
test directories. Run without these environment variables for the normal
online setup.

If uv reports a missing package or interpreter before pytest starts, check
that the two cache paths point into the prepared directory and that you are
using the same uv as during setup. If the cache was cleared, prepare a new
directory with network access and select it before running the suite again.
