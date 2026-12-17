# Forge guide

Forge takes each change to a client's app from an approved story to a merged pull request, and
Claude Code and Codex drive it the same way. This guide covers installing it, its commands, the
two lanes, upgrading and releasing. The engineering rules live on the standards page, which ships
inside Forge and goes into every worker's brief. How Forge behaves is set by its spec,
`docs/specs/lean-forge-v1.md`.

## Install

You need git, the GitHub CLI (`gh`, signed in with `gh auth login`), `uv`, and the agent your
repo uses: Claude Code, Codex, or both (new repos: Claude builds, and code reviews use Codex). Either agent can coordinate the work;
an explicit `reviews` choice takes priority for plan reviews. Set it in `forge.toml` or override
it for this clone in `forge.local.toml`. When `reviews` is unset and one tool is selected, that
tool reads plans. With both selected, the first read uses the other
installed tool, or the coordinator's tool if the other is unavailable. Later reads keep that
reader while available. A native read uses a separate `reader` subagent.
`forge.toml` chooses which one builds tasks and fixes.
Install the release a repo pins (uv brings Python 3.11 or later if you don't have it):

```
uv tool install symphony-forge==1.2.65
```

`forge --version` prints the installed version. Each repo pins its release in `forge.toml`, and
every command that changes something refuses to run when the installed version differs, printing
the install line to fix it.

- **A new repo:** create it on GitHub with an `origin` remote and no commits, then run `forge init`.
  It writes `forge.toml`, the docs skeleton and the files for both hosts in one first commit,
  pushes it, installs the git hooks and switches on branch protection for the default branch.
- **CI runners:** `runner = "ubuntu-latest"` is the default in `forge.toml`. For an organisation
  using self-hosted Linux runners, use `forge init --runner self-hosted`, or set
  `runner = "self-hosted"` in an existing repo's settings in a fix and run `forge sync`.
  A custom runner label works too. Sync writes that label into every generated job in
  `.github/workflows/forge.yml`; new repos get it at init and earlier adopted repos get it after
  upgrading Forge and syncing. The jobs install uv and select Python themselves; Node tests
  install Node from the repo's version file or engines, defaulting to the client stack's Node 22.
  Close and land keep waiting for queued checks, showing minutes observed queued during the
  wait: shared runners may be busy or no runner may match the setting. Only `forge doctor`
  reports a likely missing runner when a current check has been queued at least five minutes
  and no matching job started in its sample of this repo's runs created in the last seven days.
  Doctor reads at most 100 newest runs, skips successful runs, and reads one page of latest
  jobs per remaining run. It does not inspect earlier attempts or older runs.
  Make a matching runner available or correct the setting; run `forge sync` only after changing
  the runner setting. Keep the required checks enabled.
- **Rules for agents:** a repo keeps them in AGENTS.md only, outside Forge's block. Claude Code
  reads AGENTS.md itself, so `forge sync` moves any lines a CLAUDE.md has that AGENTS.md lacks into
  AGENTS.md, in their order, and deletes CLAUDE.md.
- **Every clone:** run `forge sync` once, because the git hooks are installed, not committed.
  Then `forge doctor` checks the tools, the pin, the hooks and CI, and prints a fix for each
  problem it finds. With Codex workers, it also checks the pinned Codex SDK, project trust and
  hook health; `forge doctor --fix` installs the SDK when needed.

## Sharing this machine

Forge gives half this machine's available cores to agents and half to tests, with at least one
core in each budget. Work rounds, plan reads and close reviews across every repo share the agent
line, first come first served; waiting agents say their place. The test lane holds one run at a
time. `forge doctor` shows the split.

`forge board --json` shows both machine-wide lanes and OS load and memory. Only a person can run
`forge stop <item>` to stop all that item's runs in this repo, add `--repo <root>` for another repo,
or use `forge stop --id <id>` for one board entry. The host's stop key asks first. Running process
trees end before a place is freed; waiting runs leave the line and never start. If Forge cannot
verify the recorded process, it refuses and terminates nothing. Workers never run this command.

## Where to start

Run `forge next` whenever you're unsure. It says where things stand in one sentence and prints the
exact next command. The same text appears when a Claude Code or Codex session starts.

### A new client project

New clients get this flow at init; existing clients get the same guide after upgrade and sync.

Start with FDE discovery: ask about the customer's job, current workaround, its cost and the
evidence. Write one prototype plan with the record types and fields in the brief, a Roles table
and architecture choices with one plain reason each in the constitution, one design link in the
brief, and the demo steps. The default Roles table gives admins all five actions and members view
and create. Ask for the `Personal data` answer at plan approval after sign-off, unless the app is
marked as made-up data only. An app already past sign-off with no constitution approval gets this approval
next, with no design or demo steps. Accepted canvas, build and constitution approvals stay valid.
A salesperson can lead at first; a developer can take over from `docs/product/DISCOVERY.md` and
the answers in `docs/product/BRIEF.md`. Ask each build-changing question when it first matters,
one at a time, and record the answer and who gave it. If a requested feature does not help test
the problem, say why and offer to note it for after sign-off.

A Sales person who does not know what the prototype should show gives the agent the company's
name and website, plus any notes. The agent researches the company once on the public web (at
most 12 web searches and 20 page reads) and writes `docs/context/prospect-research.md` with a link
for each finding. It then proposes one prototype with a source on every feature line, and two
other options. The Sales person says yes, picks another or changes it in plain words; nothing is
built before that choice. A later pass or choice is added to the page and never replaces an
earlier one.

Keep one `## Answers` section in the brief and update it during the talks. Record an open question
as `ask the client`, and record a current unknown as `not known yet`. These answers are accepted:
no missing answer or open client question blocks planning, review, close, merge or sign-off. A repo
that never declared sample data keeps today's refusal for an open `Personal data` answer when
approving the app's rules page. A sample-data repo can approve its rules page and start stories with
that answer open, but close waits for a settled answer on a fix that turns off sample data.

Before the first canvas, write a short brief from the industry, who uses the app and how
often, the screen's job (work, read or persuade), two or three brand words and existing
brand files; map them to font pairing, one accent, radius, density and tone, then record
DESIGN.md through impeccable's document step using the app-baseline list and fixed guard
rules, and use impeccable's Operate mode for app screens and prototypes. `support.js`
checks each canvas and renders it at 1440 and 375 pixels before it is shown; the plan's
read refuses a failing design folder or one with no DESIGN.md.
The source checks do not count main headings. Judge headings on the rendered page during
the canvas and design review.

Close shows what a changed screen looks like. Every client repo gets `.forge/design/render-check.mjs`.
The agent calls it from the app's own Playwright tests, once for each screen on the render list, and adds
a screen when it builds or changes it. The check opens each screen in its loaded state, in light and dark,
at 1440 pixels, and also at 375 pixels when the brief's `Phone view` answer is `desktop and phone`. With
no answer it uses desktop width only and refuses nothing. It reports sideways overflow, cut text and low
contrast, each with the screen, width and theme, and reports a page that is not the listed screen. A hash
counts as part of the screen's address only when the listed address has one. A problem fails the test and
so stops close; one screen can set one kind aside with a written reason. The check makes no model call.
It adds about 1 to 3 seconds for each screen; nobody has measured this yet. It runs wherever the app's
browser tests run. Close runs those tests only when the repo's close command (`fast_test`, else `test`)
includes them; a new starter's command does for web changes. When an app's command does not, the check
runs only in the full test run. The worker says so, and the coordinator can ask the owner to add the
browser tests to `fast_test`. A prototype with `sample_data = true` has no tests before sign-off,
so it runs no rendered check then; the first tests after sign-off list the prototype's screens, and the
check starts with them. The light review of an unsigned prototype does not report a screen that is
missing from the list. An app with no browser tests keeps today's rules.

Client repos get pinned copies of impeccable and emil-design-eng with their licences at init and sync, with or without a web app; both laptop installers install them too.
Make each app's design from the whole brief: its purpose, users, records, fields, choice-list
options and key flows. Run impeccable's init when PRODUCT.md is missing. Use impeccable and
emil-design-eng to shape and review the design when making it through Forge.
Make the design through Forge or separately. Keep one link in `## Design` in the brief; it need
not be saved in the repo. A UI fix needs no saved design images.
When using Forge, use a shadcn design system and named shadcn components.
Before the demo, read the linked design when the host can and compare its screen list with the app.
If the link cannot be read, use saved design pages, or ask the person for the screen list.
Say plainly that the design was not read; missing access or saved pages never refuses sign-off.
Keep the design available to show the customer at the demo. New clients
get this process at init; existing clients can use the brief and design they have after upgrade and
sync. Client sign-off does not require a root DESIGN.md, SCREENS.md or CHECKS.md, or a specific
`Things it keeps track of` heading.
Before approval, run impeccable's critique and polish and the emil-design-eng checklist. Create
the plan record with `forge decision new prototype-plan`, then run
`forge decision accept prototype-plan --by "<name>"` once, then build. Right after approval, build
every record type in the plan with `forge task feature`, with the Roles table and without more
questions. For each record type whose row differs from the command's default (member view, create),
edit that feature's one `definePermissions` call. Build and demo the prototype through
`forge fix start`, `forge work` and `forge close`.

Close refuses a changed UI file that animates all properties (`transition-all`), including a shadcn
copy. List the properties, or set the rule aside with `forge-ui-ignore motion-all: <reason>`. Review
reports a button-like part with no pressed state and a new animation that ignores reduced motion.
An app made before this release gets the check and these rules on sync, and keeps every app file;
the agent copies Forge's finished parts when a change needs them or the person asks.
A prototype fix started before sign-off can exceed the usual fix size and change an interface; it
still gets tests, review and a pull request. Save and confirm specs as the work reveals them. Before sign-off,
`forge next` shows open answers, but they do not block work. Its light rounds prove the demo steps,
security and data boundaries, with `[models.light_review]`; they hold only P0 problems. A full
review after sign-off holds work that goes against the Roles table or architecture choices. Demo
proof is due at sign-off.
If the prototype holds only made-up data and has no back end, ask the person, then have the
coordinator set `sample_data = true` in `forge.toml`. An existing sign-off record's
`sample_data: true` still works until this setting is present. Forge skips tests and CI while the
setting is on; walk the demo steps in a browser. Real data or a back end keeps tests from day one.
After sign-off, `forge next` shows setting up tests as the first step. In a coordinator-owned fix,
set the test command and CI checks as needed, then turn off the setting. In the same fix, list the
prototype's screens in the app's browser tests with `checkScreen` from `.forge/design/render-check.mjs`,
so the rendered check starts with the first tests. Close blocks that fix until
the `Personal data` answer is settled.
After sign-off, `forge next` also lists `Before production` gaps. The agent starts one normal change for each light-review and "Demo only" line and does not promote while a line is open. Forge cannot see the release and refuses nothing.
The design comes first. Before any screen, use the app's existing design. If it has none, draft
one from the client's brand; use a neutral design when there is no brand. Every
API a person uses gets its screen in the client's design, built by the agent when it builds the API, with no
need to ask. Webhooks, endpoints only agents or other systems call, and background jobs get no
screen. Build the basic screens first, then the business screens. The demo opens on the client's
business task, and the basic screens are shown last.

Write the sign-off record with `forge decision new client-signoff`, and leave `approved_via` and
`approved_on` empty. Forge copies the current `## Answers` section into the sign-off record, so nobody copies it
by hand. The plan supplies the demo steps, with one Done-when item for each step. Put the client's
business task first and the sign-in, members and settings screens last. Run each step in a browser
and write its `## Proof` line unticked. Tick a step only when the client says yes during the demo,
and record how and when the client replied. Forge refuses sign-off while a step has no tick.
You can save `docs/product/demo/<n>.png` as evidence; no screenshot is required.
A screenshot-only change skips code review. For a prototype without the sample-data mark, also
name the passing test for each step. A
marked sample-data prototype has no test requirement before sign-off. Put settled choices under
`## Decisions`. Run
`forge decision accept client-signoff --by "<name>"` before asking the customer to
sign off. After the check passes and the customer replies, set `approved_via` to the reply and, if
known, `approved_on` to its date. Run `forge decision accept client-signoff --by "<name>"` to
record the signer's name.

A prototype marked `sample_data = true` in `forge.toml` gets one gap check before the demo, with no
full test run or whole-source review. The check reads the brief, answers, design and app routes.
All other findings go to Known issues without a repair request. A P0, Gain 5 or Harm 4 or higher
stops for the owner's choice at once. The owner may accept a held finding with a reason
or ask for a repair. A prototype without the setting keeps the current full-run and whole-source
review rules. An existing sign-off record with `sample_data: true` keeps working for an
earlier-adopted repo.

Only the coordinator writes `sample_data = true` in `forge.toml`, after asking the person. A worker
cannot change the setting. Existing clients get the new sign-off behaviour after the setting is
written, and get the brief rules after upgrade and sync. No prototype design files are required for
sign-off. A canvas-only sign-off needs no working build. Reviewers get earlier findings and answers;
settled findings stay settled. New and earlier-adopted clients get the brief rules on upgrade.
Forge reuses each passed result while what it checked stays unchanged.

Only after accepted client sign-off, create stories with `forge story new`. Specs are optional;
use `forge roadmap add` when planning from a confirmed spec. Promotion from a fix keeps its
existing route: its roadmap entry must already be committed in the fix's branch. In a client
repo, trying either command early tells you to build and demo the prototype and run `forge next`.
Every new story carries forward the available canvas, Proof and Decisions into
`## Proven by the prototype`. The plan and cold read treat this as settled evidence and cover
only new work or production risks. Start from the prototype canvas or a newer design approved with the plan.
Forge's own repo keeps its existing story flow. For the first production release, follow the
[production checklist](start-a-prototype.md#prepare-the-first-production-release).
For the sign-off history, see the
[prototype sign-off spec](specs/prototype-signoff.md) and
[decision 0095](decisions/0095-prototype-before-stories.md).

The agent's guide explains how features add and clear each person's waiting records, how demo notes become one list of changes with one FDE OK before work starts, and how Mainline owns the backup at Promote for a release that adds a migration file and one test restore before launch.

## Commands

Your agent runs Forge commands for you. You'll see them in its messages.
See the [command list](commands.md) for every Forge command.

You never run the hook commands yourself: git, the host hooks and CI call them.

`forge board` opens the board as a live page on this computer. It serves the page on 127.0.0.1
with a per-run token in the address, so only this computer can open it, and the page refreshes by
itself when the work changes. Press Ctrl-C to stop it. `forge board --json` prints the current
work as JSON, and `--out <path>` writes every item's facts, finished ones included, as JSON.

## How Forge weighs a note

Two checks read your work before Forge ships it. The **cold read** reads the plan of a story
before you approve it. The **code review** reads each change before it merges. Both checks use
the same three scores. The cold read has its own rules for when a note holds the plan.

### Three scores

The reader gives each note three scores from 1 to 5. The scores are a judgement. They are not a
measurement.

| Score | 1 | 3 | 5 |
|---|---|---|---|
| **Gain**: how much the fix helps | the words of a sentence, or a rare case that no one named | one case that the "Done when" names does not work | security, data loss, or the main case of a "Done when" does not work |
| **Work**: how much the fix costs | one line, no new test | one file and one test, less than one hour | a new module, a different platform, or a migration |
| **Harm**: what breaks if the problem stays | no part breaks, and a revert removes the change | a change that people can see, and a revert removes it | a change that you cannot reverse: data, a migration, or a release that clients install |

A note about security, data loss or a migration always gets Harm 4 or more. Forge sets this
floor if the reader gave a lower Harm. Forge shows the reason, for example
`Harm 4 (floor: security)`.

### The code review bar

| When | What occurs |
|---|---|
| Harm 4 or 5, or Gain 5 | The note stops the work. The worker fixes it now. |
| Gain 4, or Gain 3 with Harm 3, and Work 1 or 2 | The worker fixes it in this round. |
| Gain 4, or Gain 3 with Harm 3, and Work 3 or more | The note becomes a follow-up fix. The work continues. |
| Other Gain 3 notes | The note becomes a follow-up fix, even at Work 1 or 2. The work continues. |
| Gain 1 or 2 | Forge keeps the note in its record and does not fix it. |
| Harm 3, and the note adds new scope or reverses your decision | The agent asks you. |

A Gain 1 or 2 note never stops the work. This is true also when the reader calls the note
serious. Only Harm 4 or more can stop the work for such a note.
The Harm 4 or 5 and Gain 5 stop rule comes first. Below that rule, Gain 3 holds work only at
Harm 3 with Work 1 or 2.

A note with `Case: rare` never stops the work, whatever its scores. A note that stops work
must name a case in normal use. A security hole or data loss that any user can reach is normal use.

From code review round two, the review checks each earlier finding and raises new findings only for P0s in normal use.
A fix that breaks the main path is a P0. At the round limit, ordinary findings become named follow-ups.
Accept puts them in Known issues as follow-ups with your reason.

A worker can decline a finding as "not worth the code" with a reason in a commit message.
Forge records it as a follow-up, even if no code changed. A P0 stays open.
Review rules and recorded owner decisions settle a question for later readers and reviewers.

### The cold read bar

Advisory notes never hold a plan. In round one, Harm 4 or 5, Gain 5, or Gain 4 with Work 1 or 2
holds the plan. Gain 3 with Harm 3 and rare cases below Harm 4 are follow-ups. From round two,
notes at Harm 4 or 5 and notes marked `Not fixed` or `Disputed keep` hold the plan.

### Who decides

- **The reader gives the scores.** The worker and the agent do not change a score.
- **Forge applies the bar.** A plan passes its read when no note holds it or when Forge assigns
  its open notes at the limit. A code review must settle blocking findings before the change merges.
- **The agent decides small items.** The agent decides each note with Harm 1 or 2 that a revert
  can remove. Then the agent tells you.
- **You decide the other items.** The agent asks you about Harm 3 or more, about new scope
  outside the approved "Done when", about your approval and merge steps, and about a change to a
  decision that you made.

### Forge keeps each note, and a settled note does not come back

- **Forge keeps each note below the bar.** The read notes, the pull request and the record of
  the item on the default branch show each note with its scores. Thus you can find a known
  problem when a bug occurs later.
- **A settled note stays settled.** You, the agent or Forge can settle a note. Each later read
  and review gets the settled note as known and accepted. A reader can show the note again only
  with new evidence of harm.
- **The cold read gives its decisions to the code review.** If you accepted a plan note, the
  code review does not show that note again.

### When a loop stops

A fix gets one full review. A story part uses `task_review_rounds`, two by default. After two reviews, an open P0 or unmet approved requirement stops for your choice, unless your standing policy grants another round for a lower required finding. For a fix, only blocked reviews count toward this stop.
A fix with open P1 `Test:` or `Simpler:` findings gets a repair round after the first blocked
review. Forge asks you to choose after the second blocked review if the findings stay open.
Close, land and work show the same question until you answer.

One more round gives the worker one more attempt. Split moves the open findings to a follow-up fix.
If a fix came from a split of review or sign-off findings, you can choose one more round or accept.
Accept puts them in Known issues as follow-ups with your reason.
A merge of the default branch or a clean review does not clear an unanswered stop.

An open P0 returns to the worker. A P0 is a security hole, data loss or a broken main path.

`forge land` runs at most one fix round, including across session handbacks. If findings, tests
or checks still need a worker, land stops. A review stop exits with status 3 and prints the
question. Record the choice with `forge close <item> --resolve <more|split|accept> --reason
"<human's choice>"`, then run land again.

At the cold-read limit, Forge gives the builders the open story notes as checks they must prove.
The plan is ready for approval. Specs and decisions keep these notes as accepted risks. An open
Harm 4 or 5 note gets one more read if the previous round had no blocking note at Harm 4 or 5.
A high-harm read that stopped before the upgrade still waits for your choice. Record it with
`forge read <KEY or spec or decision> --resolve <accept|more|split> --reason "<human's choice>"`.

A note from an earlier release of Forge has no scores. Forge judges that note as before, until
the next read or review gives new scores.

### Three examples

1. **"The default test selection of close breaks Go repos."** Gain 3, Work 4, Harm 2. The fix
   helps, but it needs the tools of a different language. The note becomes a follow-up fix, and
   the change merges.

2. **"The migration removes a column that contains data."** The reader gave Harm 2. Forge sets
   Harm 4 (floor: migration). The note stops the merge until the worker fixes it.

3. **"This sentence in the plan is not clear."** Gain 1, Work 1, Harm 1. Forge keeps the note in
   the read notes and does not fix it. The plan goes to you for approval.

## From idea to production

This is the path for a new client project, from the first conversation to running in production.
The agent starts as a forward deployed engineer (FDE): it learns the customer's problem and
builds the smallest working prototype that tests it. A salesperson can start this work; a
developer can take over using the discovery notes and answers page. To start one, follow the
[prototype checklist](start-a-prototype.md).

1. **Ideas and client notes.** You give the agent the client notes or an idea, and it saves each note in `docs/context/` and reads them all before it asks anything. You can say: "Here are the client notes" or "I have an idea: <idea>".
2. **Brief.** The agent writes `docs/product/BRIEF.md` from your notes and asks only about a point that changes a screen, a field or a flow. You can say: "The brief looks right" or "Change this in the brief: <change>".
3. **Canvas design.** The agent makes the screens on a design canvas for the client to click through in Play mode, and you or the FDE approve the canvas. You can say: "Show me the screens" or "Change this screen: <change>".
4. **Sign-off.** The agent runs the sign-off checks, then the client's named person approves the canvas and answers. A Build now or Later command is planned, not available. Tell the agent what work to start or defer. You can say: "Record the client approval, then plan the first change".
5. **Build.** The agent plans stories and fixes, builds each one with its tests and a review, and merges it. You can say: "Build this next: <idea>" or "What is ready to merge?".
6. **Deploy on Mainline.** When you ask, the agent sets up Mainline and deploys dev, and a person presses Promote in Mainline for production. You can say: "Deploy this on Mainline".
7. **Run and improve.** People use the app, and each new request or problem goes back to step 5. You can say: "Users asked for <request>" or "This is broken: <problem>".

**The cold read loop.** A reader who did not write the plan reads it cold and lists its gaps. The agent answers blocking notes, and the reader reads the plan again. At the round limit, Forge turns open story notes into checks the builders must prove and sends the plan for your approval. It exists because a gap found in the plan costs minutes, but the same gap found in the code costs a build round.

**The build and review loop.** A worker builds the part and its tests, then a separate review checks the change. A serious problem goes back to the worker for another round. A fix gets one full review and a story part gets up to two. Ordinary findings become named follow-ups at the limit. An open P0 or unmet requirement after two reviews can stop the change for your choice. It exists because a reviewer sees problems that the worker cannot see in its own work.

**The CI checks.** GitHub runs the repo's checks on the pull request. Close waits while they are queued or running, and a red check goes back to the worker. They exist because the checks run the tests on a clean machine, the same way for every change.

Before sign-off, the prototype uses fixes even when the work is larger than an ordinary fix.
Each still goes through tests, review and a pull request. The agent confirms specs during this
work, then adds them to the roadmap after sign-off.
See [decision 0095](decisions/0095-prototype-before-stories.md) for why this order replaces
the earlier roadmap-before-sign-off order.

## How a story runs

When a plan adds a feature to a TypeScript or Python starter app, the planner names its plural,
singular and fields. The worker's first step runs `forge task feature`; you never type it or
make technical choices. Every `--field` value is single-quoted, for example:

```sh
forge task feature clients --one client --field 'name:text'
forge task feature jobs --one job --field 'name:text' --field 'description?:long-text' --field 'status:status(planned|active|done)' --field 'client?:link(clients)' --field 'hoursBudget?:number' --field 'budget?:money' --field 'dueDate?:date' --field 'contactEmail?:email' --field 'billable:yes-no'
```

The command copies the installed starter's projects API, tools, history and tests with the plan's
fields. It writes no pages. Build each person-facing API's screen in the client's design with that
API; webhooks, agent-only and system-only endpoints, and background jobs get no screen. The feature
keeps its organisation checks, change history and permissions. Admins can view, create, edit, delete
and restore; members can view, create and edit and never see deleted items. The plan can change
the roles in one permission mapping per feature. Fields can be text, long text, number, money,
date, yes or no, email, a status list or a link to one other feature's item; `?` makes one
optional, and a text field is required for the name. Workers add other kinds by hand. New repos
get this guidance at init; existing repos get it on upgrade and sync, with no app code changes.
An existing app from the current starter can use the command. A non-starter or an older starter
missing required parts gets a refusal naming what is missing and no file changes; the worker
builds the feature by hand in that app's layout.

To remove a feature, tell the agent, for example "we do not need invoices any more". It runs
`forge task feature-check` before and after it works through a fixed list of places to clean,
then runs the app's own tests. No customer data is deleted: the table and its rows stay for a
later, separate step.

Only starter apps get an MCP server inside the API at `/mcp`, marked with `mcp = "/mcp"`
in `services.toml`. Each feature has six tools: `<feature>_search`, `<feature>_get`,
`<feature>_create`, `<feature>_update`, `<feature>_delete` and `<feature>_restore`.
Admins remove members on the Members screen.
An admin adds an agent account with a role on the Members screen, creates its key (shown
once), and can revoke it at once. An agent account acts as itself, with its role's permissions,
and writes change history as that account. An agent that a person signs in acts as that
person, and the change history records the person and the agent. Delete and restore stay
off until an admin turns on the feature's
Agent access switch; the role still applies. Each key has a limit of 120 calls a minute per
running API copy, and each call has a 10-second time limit. The feature command writes the
one tools file, `libs/<plural>/server/src/<plural>.tools.ts` (Python
`apps/api/app/<plural>/tools.py`), where developers can add tools or hide defaults with `hide`.
Each feature also offers its items, its field guide and its allowed values as MCP resources;
prompts come only from `## Agent tasks` in the constitution, and the server never uses
elicitation or sampling.

Every create and every action with a side effect (send, pay, notify) takes a retry key:
`Idempotency-Key` in the API and `idempotency_key` in an MCP create tool. A repeat from the
same account with the same key returns the first result and makes no second record. The
new-item form keeps its key until create succeeds; an update that sets values takes no key.
Screens, the API and agents use the same feature service and permission check. Each report
is a named, typed read in its feature's report service, with plain result names that carry
their units. Start with a live query; use a summary table only after measuring it as slow,
without changing callers. New repos get these rules at init; existing repos get the text
with `forge sync` and keep their app code.

Following [Anthropic's tool guidance](https://www.anthropic.com/research/writing-tools-for-agents)
and the [MCP tools specification, 2025-06-18](https://modelcontextprotocol.io/specification/2025-06-18/server/tools),
every tool has a feature-prefixed name, a description of what it does, when to use it and
related tools, clear snake-case arguments such as `project_id`, strict input and output
schemas from the feature's schemas, one permission, and all four annotations (`readOnlyHint`,
`destructiveHint`, `idempotentHint`, `openWorldHint`). Search takes `query`, filters, `limit`
(20 by default, up to 100) and `cursor`, returns `next_cursor`, the total matching count and
how to narrow. Results give useful fields with names beside ids, `response_format` `concise`
by default or `detailed` on request, `structuredContent` with an `outputSchema`, and a short
summary. Tool failures use `isError`, a message with a fix and an example where useful,
`kind`, `retryable` and `retry_after_seconds`, never HTTP statuses or traces. Unknown tools
and malformed requests are protocol errors; missing or revoked keys are HTTP 401 before a
tool call. A timeout is retryable `unavailable`, and timeout and rate-limit errors say how
many seconds to wait. A create accepts `idempotency_key`; update, delete and restore are
safe to repeat. One contract case in each starter checks every tool, including hand-made
tools. New repos get the guide text at init; existing repos get it on upgrade and sync,
with no MCP server, `services.toml` change or app files. In an older starter without MCP
support, the feature command builds the feature without tools and says so.

In a client repo, finish the sign-off checks and customer sign-off above before starting here.
A prototype without the sample-data mark also needs its strict whole-product review.

1. Start from the problem you want to solve. A spec is optional; if using a confirmed spec,
   add its stories with `forge roadmap add <spec>` as before.
2. `forge story new <KEY> "<title>"` makes the story's branch, worktree and doc. The doc says what
   changes for the client, why, when it's done, the tasks, any new moving parts and the risks.
   Its own branch adds a missing roadmap entry. The title seeds Why; write the problem,
   today's workaround and its cost there, without a separate spec read or confirmation.
   Before the cold read, design each added screen or changed flow with the process above. Build
   each screen with its person-facing API; APIs used only by agents or other systems and background
   jobs get no screen.
   Save the artboards, images, SCREENS.md and CHECKS.md in `docs/design/<KEY>/`.
   End `## What changes for you` with `Design: docs/design/<KEY>/ (<tree id>)`.
   Get the tree id with `git rev-parse HEAD:docs/design/<KEY>` after committing the folder.
   One plan approval covers that exact design. A folder change needs a new tree id and approval.
   Small changes to existing screens that add no screen and change no flow use `Design: none (<why>)`.
   Backend-only stories need no canvas. Earlier approved stories keep working.
   The build applies any app theme already in place and follows the approved story design, including its components and fields.
   Before writing each task's Scope, search the code for the files it needs. The plan check
   refuses two tasks whose Scope paths share a prefix up to the first wildcard unless one waits
   for the other through After, directly or through another task. It names both tasks and says to
   put shared files, names and stubs in the first task, then make tasks that need them wait through
   After and own only their files. Parts can share the exact paths of the coordinator guide
   template, the Claude and Codex copies, and the generated `docs/commands.md` without a Scope
   overlap or a `Shared file:` note. Keep any required After links.
   New client repos use this rule when you initialize them or adopt an existing app. Existing client
   repos use it after upgrading to this release. The upgrade runs `forge sync` to refresh their
   coordinator guides. Forge generates `docs/commands.md` only in its own repo.
   Paths with a segment named `tests`, `test`, `__tests__` or `spec`
   do not cause Scope overlaps. Parts can share these test paths without an After link. Explicit
   After links still apply. An in-flight story gets the same check at its next plan check;
   follow the refusal's step to amend the plan.
   Keep a file that a script can make at build time (a generated API contract or the types made from
   it) out of the repo and out of every Scope, when nobody needs it stored. When the repo keeps such a
   file on purpose, give its change to one first part that the other parts wait for. Three or more
   parts that list the same file make the plan read print a `Shared file:` note. The `Shared file:` note
   is advice: it does not stop the read or the approval, and it looks only at the plan being read.
3. `forge read <KEY>` runs an independent cold read. Answer blocking notes (cut, defer or keep),
   amend the doc, then run `forge read <KEY>` again. The same reader reads the whole doc again.
   At the round limit, Forge turns open story notes into checks the builders must prove and
   sends the plan for approval.
4. The human approves once, and sees only the top of the story doc: from its title down to
   `## For the builders`, or the whole doc when it has no such heading. From Antigravity,
   Claude Code or Codex, the agent can give the owner the `forge story approve <KEY>` command
   printed by `forge next`. The owner runs it in a separate terminal in the same repo,
   reads the current plan and confirms. If the plan changes during confirmation, run the
   command again to read and confirm the new text. In Claude Code, exit
   Plan Mode with that part as the plan. In Codex, show it and ask the owner to type the
   `approve <KEY> <code>` line from `forge next`. In Codex Plan Mode, you can use the question
   from `forge next`. The approval binds "What changes for you" and "Done when", so tightening
   the details, tasks or notes below needs no new approval. Do this from one main chat for
   stories in every Forge repo this machine has used, including its worktrees. Forge remembers
   those repos automatically for native approvals. Forge records the approval in the story's repo.
5. For each task `forge next` lists as ready: `forge task start <KEY>/<TASK>`, then
   `forge work <KEY>/<TASK>`. Tasks with separate Scopes run at
   the same time, but one machine runs agents on half its available cores (at least one; work rounds, plan reads and
   close reviews, across all its repos): the rest wait in line, first come, first served, and print
   their place when they start waiting and each time it changes; a run that dies frees its place
   once its agent ends.
6. Run `forge land --all` in the background in place of closing and merging by hand. It takes
   every task and fix in close, starts them oldest first, several at a time up to the machine's
   agent places, and merges each one when it passes, where the repo allows agent merges. A change
   not yet ready that changes a file an older change in the run also changes waits for it. Where
   the agent merges and CI runs the tests (`tests` is a required check), two to five ready changes
   are tested together once on a temporary draft pull request, then merge in order with no new run
   of their own; a change that clashes, builds on an unmerged change, changes `forge.toml`, was ready
   before the default branch changed it or has no ready record of its own stays out and merges one
   at a time.
   Only one run works in a repo at a time. A change that needs a worker or you stops alone; the run
   ends with `Merged (n): ... · Ready to merge (n): ... · Needs you (n): ...` and each stopped
   change's reason and next step. A failed check whose log names none of the change's files
   runs again once. Where a human merges, the run merges nothing and lists the ready changes
   oldest first with their links, in the order to merge them. The last task's merge records the
   story done, using its title.

Only the human approves a story and chooses between options. The agent does the rest, including
merging when the repo allows agent merges.

## Workers and conversations

To use Antigravity for builds, plan reads and reviews, add `--tools antigravity` to your
`forge init` command for a new or existing repo. Without the flag, setup still checks
Claude and Codex sign-in. Upgrades keep your tool choices. To opt in after upgrade, set
`tools = "antigravity"` in `forge.toml` and run `forge doctor`. This overrides a saved
`workers = "claude"`. Item choices and explicit `reviews` still take priority.
You can run `forge work` and `forge read` directly in a terminal.

You can also ask your agent to use Claude, Codex, or both. In a settings
fix it sets `tools = "claude"` with `workers = "claude"`, `tools = "codex"` with
`workers = "codex"`, or `tools = "both"`. Both is the default when the setting is absent;
with one tool `workers` is ignored, including for design work. Upgrade Forge before adding
`tools` to an older repo. The planning, approval, build, review, CI and merge process is the same
with any choice. Claude worker rounds use the Agent SDK whenever installed, including in
a Claude coordinator. Without it, that coordinator uses its background subagent. Codex rounds
in a Codex coordinator stay native; other Codex rounds use the app server. With both tools,
the first cold read uses the other family from the session that runs it. Forge keeps that
reader for repairs while it is installed. If the other tool is missing, run `forge doctor --fix`.
An explicit `reviews` choice must differ from the plan author's family.

For a native plan read, `forge read <target>` hands out the `reader` role, the plan's checkout
and its prompt. Run that background subagent in your session, then record its final message
with `forge handback <target> --subagent <id> --text "<message>"`. Its lock and machine place
stay held until handback. Forge checks for changed files and records the usual cold-read notes.

The same file holds a `[models]` table: `[models.build]` for the first task build,
`[models.fix]` for later fix rounds, `[models.lite]` for a fix's first build round,
`[models.explore]` for the explorer role on both hosts and quick read-only questions,
`[models.grill.codex]` and `[models.grill.claude]` for cold reads.
Build, fix, lite, explore and grill set a model and reasoning effort.
Build, fix, lite and explore can also set the subagents' model and effort. Build, fix, lite and explore may
instead hold one entry per family, such as `[models.build.codex]` and `[models.build.claude]`. A
single entry counts for its model's family: a gpt model is Codex's, any other is Claude's. When a
build, fix or lite kind has no Claude entry, Forge uses `claude-sonnet-5-5` at low effort.
Claude plan reads default to `claude-sonnet-5-5` at high effort, including when Claude is the only
installed tool. Claude planner and architect roles use that plan-read entry; debugger,
security and performance use Sonnet 5.5 at high effort. Codex build, fix, lite and design use
`gpt-6.3-astra` at medium effort by default. Codex exploration uses `gpt-6.1-terra` at medium effort.
Ask your agent to change these settings in a fix.

`forge init` writes these Codex defaults and sets Claude build, fix and lite to low effort.
Codex plan reads default to `gpt-6.3-astra` at high effort.
Claude design, frontend builds and plan reads default to `claude-sonnet-5-5` at high effort.
New repos pin Claude reviews to the same model and effort.
On upgrade, Forge replaces Terra in Codex review entries with Astra at high effort.
Forge keeps other configured models and efforts. To switch a role, set both its `model` and `effort`.
After a red close test, a blocking review finding or a failed required check named
in `checks`, the next build, fix or lite round uses at least high on Codex and
xhigh on Claude, keeping a higher configured effort. Optional failed checks and
owner notes do not raise it. The same worker thread continues with the same model;
only that turn's effort changes. Design, cold reads, reviews and sign-off keep
their fixed effort. Forge's defaults and ladder never choose none.

Claude rounds use the Agent SDK when installed. Native rounds request effort in
their instructions; their records and round lines label it requested because Forge
cannot check that the host applied it. A continued native Codex helper can retain
its first effort. Each run records its round number and effort. The board and
story history show `built at <effort>` in the round line, and omit it for old
records without effort.

Claude build, fix and lite accept a `subagents` and `subagent_effort` pair, or use
`claude-haiku-5-5` at high when neither is set. The SDK's `general-purpose` helper
uses the same pair. These options affect only the Claude builder's turn, not
other Claude sessions or settings. Codex helpers keep their pair, defaulting to
`gpt-6-luna` at max. Neither tool's helpers change effort after a failure.

To opt in, set `model` to `"claude-sonnet-5-5"` and `effort` to `"low"` in the three
Claude implementation entries. Set Sonnet at high in Claude design, grill and review, and
`gpt-6.3-astra` at high in Codex grill. A missing implementation entry
can be added before the first table with one line per kind, replacing `build` below:
`models.build.claude = { model = "claude-sonnet-5-5", effort = "low" }`.
For plan reads, use this line:
`models.grill.claude = { model = "claude-sonnet-5-5", effort = "high" }`.
Move a single build, fix or lite entry to its family's table first. Run `forge sync` after
changing settings to refresh subagent roles.

Normal, light and prototype sign-off reviews run through Autoreview. A one-tool repo uses its
own tool. With both tools, Codex reviews Claude and Antigravity builds. Codex-built work also
keeps its Codex review until Claude passes the recorded cases. A missing reviewer stops code
review. With both tools, prototype sign-off uses Codex when installed and Claude otherwise.
If all three families built the item, close selects an installed family that did not build
the latest round. If merge needs another review, it uses the family that reviewed at close.
New repos use Astra at high effort for Codex code reviews, including working-prototype reviews.
With no Claude review entry, Forge uses `claude-sonnet-5-5` at high effort.
Unset Codex model or effort values use Autoreview's defaults.

A story task marked User-facing or a client fix allowed as "Prototype before sign-off"
uses its selected tool's design entry: `[models.design.codex]` on Codex and
`[models.design.claude]` on Claude. Claude's default is
`claude-sonnet-5-5` at high effort. With `tools = "both"` and `workers = "split"`, the
fallback applies only to Claude design rounds run through its kit. If the `claude` command
is missing, or Claude fails before changing the checkout,
Forge uses `[models.design.codex]` instead. The default is `gpt-6.3-astra` at medium effort.
Forge prints and logs the fallback reason. If Claude changed the checkout before failing, Forge reports the
failure without a Codex retry. When Claude Code coordinates without the SDK, design work runs as
its native `frontend` subagent; a failed native round gets no automatic Codex retry.
With one tool selected, Forge reports the failure without a Codex retry.
Split routing also applies to User-facing story tasks in
Forge's own repo. Other work keeps its usual worker and model settings. Set either design table's `model` and `effort` in `forge.toml`
to change that choice.

If you choose Claude for a frontend item with `--tool claude`, Forge uses the Claude build and
fix settings for their respective rounds. Forge prints the source of the model.

Forge names task conversations `Build · <story>/<task> · <task name>` and later turns
`Fix · <story>/<task> · <task name>`. Quick fixes use `Lite · <fix name> · <why>` and cold reads
use `Grill · <story or spec> · <name>`. A later turn continues the item's conversation when it
can. For conversations you start yourself, names such as `Review`, `Explore` and `Debug` make
them easier to find in the Codex app.

If another program holds the earlier Codex conversation, Forge retries once. If it is still
held, work starts a new conversation with the whole brief and says why in one line.
New repos get this behavior at init. Existing repos get it on upgrade.

### Notes, worker questions and quick answers

Use `forge work <item> --note "<text>"` or `forge land <item> --note "<text>"` to guide the
current round from any checkout of the same repo on the runner's machine. Forge confirms when it
queues the note. A starting builder sees it under "From the coordinator" in its first brief.
A running builder gets it in the same conversation before the round ends. If
`forge handback` prints a note, send it to the same subagent and hand back its reply.
If the round ends while you send the note, run `forge next` for the current step. If land
is waiting for checks, wait for that run to end before you run `forge next`.
With no active run, either command can start a round with the note. Use work for one round or
land to continue through close. Each note applies to one round and keeps the approved Scope.
Forge refuses empty notes.

When a worker needs a decision it cannot make, its final message ends with a `Question:`
paragraph. Forge prints the question and waits for `forge work <item> --note "<answer>"`.
Without an answer, another `forge work <item>` and `forge close <item>` refuse. Forge sends the
question and answer in the answering brief and resumes the worker's conversation when possible.
If that round fails or is interrupted, answer again with `--note`; the question remains open.

For a quick read-only question about this checkout, hand it to the session's `explorer`
subagent role. It uses the explore entry in `forge.toml`; no separate Forge command is needed.
To ask Codex, Claude or Gemini, run `forge ask "<question>" [--model <model>] [--effort <level>] [--new]`.
Forge continues the last conversation in the same checkout and model family. Use `--new` to start a fresh conversation.
Switch model families to start a fresh conversation in the selected family.
Every ask runs one read-only turn immediately on demand without joining the worker queue and prints the answer.
Without a matching `[models.ask]` entry, Forge uses the selected family's `[models.lite]` settings.
The model and effort flags apply to one question.

`forge init` installs the guidance for new repos. For an existing repo, run `forge sync` after the upgrade to refresh the guidance.

New repos get explore on Claude with `claude-haiku-5-5` at high effort and on Codex with the
initial lite settings. Upgrading and syncing an existing repo preserves its settings: without
explore, its read-only work keeps using lite. Add explore entries in a fix and sync to separate
read-only work from implementation.

### What a read-only turn gets

| What Forge sends | Codex | Antigravity |
| --- | --- | --- |
| Files copied | Asks, idea sorts and cold reads use the current checkout and load `AGENTS.md`. Code reviews use a temporary review checkout. | A fresh Git clone keeps history and overlays the selected working files, including `AGENTS.md`. Asks, idea sorts and cold reads include tracked and non-ignored untracked files. Reviews include tracked files and prepared screenshots. |
| Files dropped | The current checkout stays intact. Code review evidence filters sensitive paths. | The working-tree overlay skips sensitive paths, workspace hook and tool-server folders (`.agents`, `.agent`, `_agents`, `_agent` and `.gemini`), and links to files outside the selected set. The clone has its own Git metadata. |
| Prompt and Review rules | The task prompt goes to the read-only Codex session without a Forge-added Review rules suffix. The separate code review path adds the default branch's Review rules when present. | Asks, idea sorts and cold reads get the task prompt and the default branch's Review rules suffix. Code reviews get the prepared review prompt, which includes those rules when present. |
| Profile folder contents | Asks, idea sorts and cold reads use the regular Codex profile. Forge passes read-only sandbox, approval denial, and model and effort settings to the session. The review helper handles authentication for code reviews. | Forge rewrites the read profile's permission settings and shell guard hooks. The settings carry over `auth`, `gcp` and `modelProvider` when present. Forge adds no workspace skills entry. |

Antigravity can read files anywhere and run shell commands such as `git log`, `git diff`,
`git show` and `git status`. The shell can write outside the clone and reach the network.
The clone's Git history can still contain a committed secret. On both families, repository
instructions can steer the answer, and readable secrets can appear in it.

- **File-writing tool.** Prevents direct writes through `write_file`.
  Cost is that the turn must use the shell for any scratch writes.
- **Web tools.** Prevents built-in web calls from sending data or fetching outside content.
  Cost is that built-in web reads and requests are unavailable.
- **Tool-server calls.** Prevents actions and data transfers through connected tool servers.
  Cost is that those servers cannot supply evidence.
- **Destructive commands.** Prevents commands covered by Forge's shell guard from damaging files or state.
  Cost is that a blocked command can interrupt the turn. If it ends the turn, Forge tries one continuation in the same session and fails if the refusal remains unresolved.
- **Sensitive files.** Prevents automatic inclusion of files on Forge's secret-file list in the working copy.
  Cost is that the copied working tree lacks those files.
- **Workspace hooks and tool servers.** Prevents a branch from starting its own code when the session opens.
  Cost is that workspace instructions and tools stored in the excluded folders are also absent.
- **Fresh clone.** Prevents ordinary workspace writes from changing your checkout or carrying into the next turn. Git preparation avoids the source repo's hooks and filters.
  Cost is clone time and disk space on every turn, especially for large repositories.

Init and adoption install the current guide templates. After an upgrade, `forge sync` updates
the guide text and Forge rewrites the Antigravity read profile on the next read-only turn.

## The two lanes

- **Story:** any change that touches an interface or more than five code files.
- **Fix:** a small change, started with `forge fix start "<why>" --done "<done when>"`. Specs,
  decisions, the roadmap and discovery notes always ship as fixes, since planning documents don't
  count toward the limit, and neither do test files or a file whose content is exactly what
  `forge sync` writes. A fix that grows past five code files or touches an interface is
  refused at commit; either promote it with `forge story new <KEY> --from-fix <fix>`, which keeps
  its commits, or have the human allow it with `forge fix allow-large "<reason>"`. In a client repo,
  fixes started before sign-off have the prototype allowance; a fix keeps that allowance after
  sign-off, and a later fix starts without it.

Planning records follow the same lane: `forge spec save <slug>`, a cold read with
`forge read <slug>`, then `forge spec confirm <slug> --by "<name>"` once the human confirms in
chat. Every spec needs a `## Success measure` with `- Metric:`, `- Baseline:`, `- Target:` and
`- Check date: YYYY-MM-DD` filled in, or save and confirm refuse it. After the check date, record
what you measured with `forge spec measure <slug> --result "<text>"` in a fix. Decisions use `forge decision new <slug>` and `forge decision accept <slug> --by "<name>"`.

## Closing

`forge close <item>` fetches the default branch. It merges that branch in only when a trial merge
finds a clash, or GitHub reports the pull request conflicting or behind under its up-to-date rule.
An unrelated change on the default branch adds no merge to the pull request. Close pushes and opens or
updates the pull request, runs the review until no serious finding is left, waits for the checks
`forge.toml` names (`tests` and `forge-pr-check` by default), and marks the item ready. While the
review is blocked the pull request is a draft, and close marks it ready for review once the review
is clean and the checks are green. When it stops, it prints why and the next
command, usually `forge work <item>` for a fix round. Open the line a finding cites first: if the
code proves the finding wrong, dismiss it with
`forge close <item> --dismiss <n> --because "<file:line> <reason>"`.

Close checks GitHub's clash state at every look, even when all checks are green. If this head
clashes, close stops and says to run close again to bring the default branch in. It waits when
GitHub has not yet determined whether this head can merge.

If GitHub refuses a pull request body update, close stops after one attempt, including during a
history retry. Wait for a rate limit to reset, or fix the reported problem, then retry the command.

Each change's related tests, lint and type checks run once, in the repo's chosen test place.
In a local-test repo, set `fast_test` in `forge.toml` when close needs a narrower command; it
runs instead of `test`, with `{base}` replaced by the merge base with the default branch (for
example `npx vitest run --changed {base} && npm run lint`). In a CI-test repo, the pull request's
`tests` check runs the related tests and close waits for it. The nightly full run covers the rest.
New repos leave `fast_test` unset, except a new starter, whose init writes one for its own script.
The Python starter's `node scripts/test.mjs --list <base>` prints its selected commands without
running them. API changes select API types, ruff, mypy, import checks and the full API tests;
web and shared-library changes select Oxlint, the TypeScript build, changed Vitest tests and
the browser suite. Shared configuration changes, or no base, run the full suite. Existing apps
keep their scripts on upgrade and sync; add this selection only with the owner's agreement.
`forge doctor` says when it is set.

New starter apps ship with TypeScript 7, Oxlint and five testing rules. For an existing app,
`forge doctor` and `forge sync` list the applicable changes as advice. Upgrading Forge runs
`forge sync`. To apply a suggestion, follow **Faster checks for an existing app** in the Forge
skill, ask the owner and make the agreed change through a fix.

The generated `forge.yml` runs one `tests` job with `forge test --change`. Set `groups = 4` in
`forge.toml` to run four parallel jobs with any test runner. Each job runs the tests related to the
pull request. Put `{group}` and `{groups}` in the `test` or `fast_test` command where the runner
expects its shard number and total, for example `vitest run --shard={group}/{groups}`. Forge fills
these values for each job and uses `1` for both outside CI. Without a shard flag, each job repeats
the same related tests; this is correct but slower. For a direct pytest command with pytest-split,
Forge adds the split options automatically.

Init writes `groups = 1` for new and adopted repos. An upgrade adds no `groups` setting, so an
existing repo with a direct pytest command and pytest-split keeps its six groups. Each group then
runs its share of the related tests through `forge test --change`.
The required `tests` check passes only when every job passes.
New repos get this at init and earlier adopted repos after upgrading Forge and syncing; the
required check keeps its `tests` name, so branch protection doesn't change.
In CI mode, `forge.yml` also runs `forge test --full` once a day on the default branch and supports
`workflow_dispatch`. Start a full run with `gh workflow run forge.yml --ref <default>`. In local
mode, `forge next` says when the daily run is due; run `forge test --full` in the main checkout
when the machine is quiet. A release tag needs a passing full run on the exact tagged commit in
the default branch's first-parent history. Client sign-off checks full-run proof for the default
branch. Everyday merges do not wait for it.
A failed scheduled or manual full run appears in `forge next` with its failed test names.
On a `windows-*` runner, the generated related-test job wraps `forge test --change` in PowerShell
and retries it once after a failure. The command runs the configured test command with the same
shell as a local close on Windows. Use `pwsh -File "<path>"` to run a PowerShell script. A second
failure fails the check; Linux and Mac run it once, and the trusted `forge-pr-check` gate keeps
its command. New clients get this at init; existing clients get it after upgrading Forge and
running `forge sync`.
Close runs the full related-test selection, even when it covers more than a third of the Python
test files. Shared test inputs select every test. Bare
`forge test` keeps worker runs bounded: when the pytest selection would cover more than a third
of the repo's Python test files, it runs only the part's Tests column or the fix's touched test
files, plus `always_test`, and says "The nightly full run covers the rest." With no named tests
it runs only `always_test`. An explicit `forge test --pytest <base>` keeps the full selection.
In a grouped pytest run, each `always_test` entry runs in one group; the other groups do not fail
because they did not run it. A missing file or node still fails. A mark or `-k` filter that removes
an entry is not reported as missing in a grouped run.
New repos get this bound from init; existing repos get it on upgrade.

Other workflows can use the same rule. Init and `forge sync` ship `.forge/records-only`.
After checkout, add this one step: `- {id: forge-records, uses: ./.forge/records-only}`.
Give the job `contents: read` and `actions: read` permissions, and fetch the full history.
The runner needs Python, Bash and the GitHub CLI, as GitHub-hosted runners provide.
Add the condition below to each later step that can skip the records commit:

```yaml
permissions:
  contents: read
  actions: read
steps:
  - uses: actions/checkout@v7
    with:
      fetch-depth: 0
  - {id: forge-records, uses: ./.forge/records-only}
  - if: steps.forge-records.outputs.records_only != 'true'
    run: your-build-command
```

The output is `records_only=true` only for a push or pull request whose parent passed this
same workflow. The step uses Forge's existing close-record rule. Code changes, documentation
changes, a failed parent run or missing proof produce `false`, so the workflow runs normally.
For pull requests, the parent must also include the current base and its run must cover that base.
Each job that uses the step skips only its guarded steps.

## Parts that build on reviewed work

New and upgraded repos use `stack = "on"` by default, with no settings change. A part can start
on one reviewed, unmerged part when its After list or Scope makes it wait for that part.
The base must use the same Forge release and must start from the default branch.
A part that builds on another can become a base after the lower part merges, through Forge or
with GitHub's button, and close moves it onto that merged code and reviews it again. Until then,
`forge next` says the new part waits for the base to include the merge from the default branch:
run `forge close` on that base. Set `stack = "off"` to make new parts wait for merges.
Parts that already started on another part keep their base.

## Merging a ready item

The human merges by default: omitting `merge` from `forge.toml` is the same as
`merge = "human"`. Ask your agent to set `merge = "agent"` in a fix if you want it to merge ready
pull requests. Only the setting on the default branch counts. A change to the setting on an item
branch cannot grant itself permission, and turning it off on the default branch takes effect at
once. `forge close` and `forge next` tell the agent when to run `forge merge <item>`.

With agent merging enabled, Forge checks that close recorded a clean, ready review, the pull
request is still open against the default branch at the recorded commit, and every check named by
the default branch's `forge.toml` is green. It then squash-merges with the pull request's title,
deletes the remote branch, fetches the default branch, and removes the item's local branch and
worktree. It leaves a worktree with uncommitted changes in place and says so. Forge archives the
item's recorded Codex conversations; Codex can restore archived chats. The agent merges only
through `forge merge <item>`; the hook still refuses a raw `gh pr merge` command. When agent
merging is off, a human merges the ready pull request.

If GitHub reports a clash during the check wait, or refuses the merge as behind or conflicting,
Forge runs close and retries the merge once. A pull request that can merge keeps its current head.

The story's last task records its completion in the same squash merge. Pass
`forge merge <KEY>/<TASK> --outcome "<outcome>"` to say what it achieved, or omit the option to
use its title. This keeps the reviewed commit unchanged and needs no extra pull request or CI
run. The board and `forge next` read the outcome from git. Existing done records stay unchanged.
To correct an outcome later, run `forge story done <KEY> "<outcome>"` on an existing work branch;
the correction ships with that branch's pull request, and the command opens no separate one.

## Hand over to another machine or person

1. **Push everything.** In each worktree, commit and push. Through an ordinary fix, copy
   new decisions and lessons from `.git/forge/handoff.md` into `docs/handover.md`, and merge it.
   Use `## Decisions and lessons`, with one line per decision or lesson. Keep the file under
   about 30 lines and drop lines that are no longer true. Keep Current state uncommitted;
   `forge next` gets it from git and GitHub.
2. **Reassign.** Run `forge assign <KEY or KEY/TASK> <login>` for each story and part.
   Fixes cannot be reassigned; the new machine continues them without this step.
3. **Continue.** On the new machine, run `forge next`, then `forge work`, `forge close` or
   `forge merge` on each item. Forge makes the checkout from GitHub.

A new clone shows the default branch's committed decisions and lessons at session start.
New repos get this guide at init; existing repos get it with `forge sync` and the behaviour
with the Forge release. Neither gets `docs/handover.md` until its first hand over.

## Upgrading a repo

You never edit `forge.toml` by hand. Ask your coding agent to upgrade Forge, or to change any
other setting such as the workers or the test command; it asks you first, with options, then
makes the change in a fix like any other. The worker brief permits settings edits when the
fix's Done-when or the story part's covered Done-when, including its details, names `forge.toml`.
Workers in repos set up at init or adoption get this brief from the installed release. Workers
in existing repos get it after upgrading Forge.

Before an upgrade, wait until no Forge runs are in progress anywhere on the machine.
Let workers, plan reads, tests and close finish first. An install during a close can mix two releases.

To upgrade, the agent asks which release you want, recommending the newest, then runs
`forge upgrade <release>` (or `forge upgrade` for the newest) from the default branch with
nothing uncommitted. The command starts a fix, changes only `version` in `forge.toml`, installs
that release, has it rewrite Forge's generated files for Claude Code and Codex, and closes the
fix. Close's last line says who merges, as described in Merging a ready item. When the command
refuses, follow its `Next:` line; running it again picks up where it stopped.
If rounds are active, upgrade names them and waits for them to finish. The background runner
holds ready rounds until installation finishes. Press Ctrl+C to cancel the wait and let the
runner resume. New repos start on the installed release at init or adoption. For existing repos,
this release's `forge next` lists any required pre-install steps before the upgrade command on
the `Next:` line.

If your installed Forge is too old to run `forge upgrade`, use the install and upgrade
commands in [Recovering upgrades from the retired GitHub repository](#recovering-upgrades-from-the-retired-github-repository).

### Recovering upgrades from the retired GitHub repository

If the default branch's `.github/workflows/forge.yml` still installs Forge from the retired
GitHub repository, the review check fails before it can review an upgrade pull request.
GitHub runs this check using the workflow it already trusts on the default branch.

1. Choose a published Forge release newer than the repo's pin that includes the switch to PyPI.
   Install it first, then run the upgrade. Use the same version in both commands.

   ```bash
   uv tool install --force symphony-forge==X.Y.Z
   forge upgrade vX.Y.Z
   ```

   The upgrade opens a pull request even if the old pin has no PyPI package. The installed Forge
   stays on PATH after the upgrade command exits.
2. The repository owner reviews the exact pull request commit. Check that only the pin,
   Forge-generated files and Forge records changed, that the new workflow installs from
   PyPI, and that all other required checks pass. Confirm the Forge review check failed
   because the retired install source is unavailable. If the pull request is a draft,
   mark it ready after review.
3. Pause other merges. In GitHub, open **Settings → Branches** and edit the protection rule
   for the default branch. Record the source configured for `forge-pr-check`, then temporarily
   remove only that check from the required list. If it is the sole required status check,
   turn off the status check requirement for this merge. Keep the pull request requirement,
   approvals, any other required checks and administrator protection in place. Merge only
   the reviewed upgrade pull request. Immediately restore `forge-pr-check` with its original
   source and settings, even if the merge fails.
4. Check that the next pull request gets a green `forge-pr-check` from the upgraded default
   branch. If another work branch still pins an unpublished release, merge the upgraded
   default branch into it.

## Releasing Forge

For Forge's maintainers:

Cut one release a day at 05:00 UTC from the newest main commit that passed both Linux workflows.
Freeze the contents at the cut. Only a fix without which the
release is unsafe or its checks cannot pass may join; later work waits for the next day.
Publish within 30 minutes of the cut, without a separate owner yes.
Skip the day if nothing merged since the last release or either result is missing or unsuccessful.

1. In a fix, set `__version__` in `src/forge/__init__.py` to the new version (without the `v`)
   and add `src/forge/release-notes/v<version>.md` for everything merged since the previous
   release. Run these commands from the Forge checkout.

   ```sh
   uv run --frozen --python 3.11 python scripts/refresh-release-pins.py
   uv run --frozen forge sync
   ```

   Before each cut, run `uv run --frozen --python 3.11 python scripts/refresh_readme_results.py`
   from the Forge checkout. The script uses the signed-in GitHub CLI to refresh the README for
   the last nine complete UTC days. Review the results and include the README in the release fix.
   Merge it last: the cut commit is this fix's merge commit. A fix that must join the
   release after it (a fix without which the release is unsafe) also updates that notes file.
2. Before the cut, reuse the passed nightly run on the bump's merge commit (or the last joining fix's).
   If the Linux full run is missing, start it with `gh workflow run forge.yml --ref main`.
   If Starter smoke is missing, run `gh workflow run starter-smoke.yml --ref main` while main still points to that commit.
   Check `gh api repos/{owner}/{repo}/commits/<full cut SHA>/status`. Require `success` for both
   `forge-full-suite` (core) and `forge-companion-suite` (Starter smoke) on that exact commit.
   Record the full SHA (commit identifier) as the cut commit. It must contain the new version.
   The cut commit must be in main's first-parent history. Later merges can advance main while
   the run finishes.
   Reuse the passed nightly run on that exact commit. Do not start it again.
   The Linux workflow posts the full-run status that sign-off and release read.
   If an essential fix must join, repeat both workflows and record the new cut commit before the tag.
   The core run records the release function map for an unreleased Forge version. The map is
   only for Forge's own tests. New and existing client repos keep their current test selection.
   From the cut checkout, prepare the map in a fresh scratch folder before you tag.
   Use the same absolute scratch path through publication.

   ```sh
   uv run --frozen --python 3.11 python scripts/prepare_release_map.py <full cut SHA> <scratch>
   ```

   The command checks the Linux run linked from `forge-full-suite` and combines all six groups.
   It accepts a nightly or manual run on main that passed on the exact cut commit.
   If the command fails, stop before you tag or publish. Check the run and its trace files.
   For the first recorded release, compare its Linux group timings with an ordinary full run.
3. Before you create the tag, run `uv run --frozen --python 3.11 python
   .github/release-notes-check.py vX.Y.Z <full cut SHA>`. When it fails, do not tag: add the
   missing change to the notes in a fix, merge it, and use its merge commit as the cut.
   Tag the exact cut commit with `git tag vX.Y.Z <full cut SHA>`, then `git push origin vX.Y.Z`.
   Use the recorded full SHA, never `origin/main`. Check the tag's tree against the cut with
   `git diff --quiet vX.Y.Z <full cut SHA>`.
   The tag push runs the plugin checks or reuses passed proof for the same tree.
   Confirm that run is green too.
4. Install from the tag and check that `forge --version` prints `vX.Y.Z`.
   Follow the link from `forge-companion-suite` to Starter smoke. Use
   `gh run view <run ID> --json headSha,conclusion` to verify the cut SHA and `success`.
   Download that run's artifact into an empty folder. Keep its four SHA-256 digests with the release.

   ```sh
   gh run download <run ID> --name forge-wheels-<full cut SHA> --dir <scratch>/wheels
   cd <scratch>/wheels
   shasum -a 256 -c SHA256SUMS
   ```

   Stop if any file is missing, any digest differs, or the four versions differ from X.Y.Z.
   Use only these wheels. Never rebuild them. Publish the three companions first with
   `uv publish symphony_forge_{starters,ui,aws}-X.Y.Z-*.whl` in Bash.
   For each package, check `https://pypi.org/pypi/<package>/X.Y.Z/json`.
   Match the public wheel filename and `digests.sha256` to the artifact for
   `symphony-forge-starters`, `symphony-forge-ui` and `symphony-forge-aws`.
   If any check fails, stop before the core upload. Keep the previous core version available.
   Then run `uv publish symphony_forge-X.Y.Z-*.whl`. Check its public digest the same way.
   From a clean folder with no local package sources, verify a fresh public install with
   `uvx --no-cache --default-index https://pypi.org/simple --from symphony-forge==X.Y.Z forge --version`.
   Confirm that it prints `vX.Y.Z`. Return to the Forge checkout.
   Publish the GitHub release from the cut commit's notes file, not the local one:
   `git show <full cut SHA>:src/forge/release-notes/vX.Y.Z.md | gh release create vX.Y.Z <scratch>/forge-function-map.json.gz <scratch>/wheels/SHA256SUMS --notes-file -`.
   Confirm that the release serves the same map. Run
   `gh release download vX.Y.Z --pattern forge-function-map.json.gz --dir <scratch>/published` and
   `cmp <scratch>/forge-function-map.json.gz <scratch>/published/forge-function-map.json.gz`.
5. Score the release. Nothing else starts this, a pull request never does, and it never holds the
   release. Use Claude only, in your own Claude Code session. Use no model whose id contains
   `fable` or `astra`.
   - Make a scratch folder outside the Forge repo. `forge init` needs a git checkout with an `origin`
     remote, so in the scratch folder make the app as `app` and a local bare repo as its remote:
     `git init -b main app`, `git init --bare -b main origin.git`, `git -C app remote add origin ../origin.git`.
     Run `forge init` in `app` from the tag:
     `uvx --from symphony-forge==X.Y.Z forge init --starter react --actions no`.
     Init sets up the app and pushes its first commit to that remote, then stops with "Forge cannot identify
     a GitHub repository from origin". That is expected for this folder; the app is ready.
   - Start a `general-purpose` subagent, not the `worker` role. Set its model to the one in
     `[models.build.claude]` in `forge.toml`. Give it only the full path of the scratch folder, the path of
     `benchmark/notes.md` in the Forge repo, and the rule "no person is here". Its task is to build the
     reference app described in the notes, in `app`. Its boundary: it works only in the scratch folder and
     never changes the Forge repo, because a new subagent starts in your working directory. It makes no
     stories and no fixes, and does not commit. Point it at the scratch app's AGENTS.md and skills.
   - Stop a step that hangs. Stop the whole build after 120 minutes (a guess, not measured) and
     score what exists. A failed build still gets a score.
   - Start the fix before you write the score, in the Forge repo, and write the score into that fix's worktree:
     `uv run --frozen --python 3.11 python scripts/bench_score.py <scratch app> --checks benchmark/checks.toml --release vX.Y.Z --results benchmark/results`
     Do not use bare `python`. Add `--usage <file>` for the build's use: a JSON file with all four keys
     `input_tokens`, `output_tokens`, `turns` and `minutes`. Write `null` for a value the session does not
     report. A file that lacks a key is not used.
   - The script gives each run its own Compose project, `forge-bench-<release>-<id>` (in `BENCH_PROJECT`),
     and a free local port for each name in the `ports` key of `benchmark/checks.toml`. The `setup` key runs
     once after the app answers. The stop command is `down --volumes` for that project only. If a compose
     command hangs, stop it and run that stop command by hand.
   - Show the score next to the previous one, with up, down or same, the minutes and the tokens
     (or "not reported"). When the script prints "No earlier score to compare with" (the first score),
     report the score, the minutes and the tokens and say it is the first score. When it prints "This is a
     new baseline" (the notes, checks or design checker changed since the previous score), say "new baseline"
     and show the previous score beside it with no direction. Commit the result file in a normal fix and
     close it as usual.

What the switch to this Forge removed from the repo, and where to find it, is in
`docs/archive.md`.

## Remove the Claude Codex plugin

The new Forge uses Codex directly. If you installed the old Claude Codex plugin, remove its
installation and marketplace from your own machine:

```
claude plugin uninstall codex@openai-codex
claude plugin marketplace remove openai-codex
```
