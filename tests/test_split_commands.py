"""FORGE-SPLIT-1 command declarations at the installed command boundary."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import conftest

STORY = "FORGE-SPLIT-1"
SOURCE = Path(__file__).resolve().parents[1] / "src" / "forge"

# forge --help, each group and each command on main before COLLECTOR, with COLUMNS=80.
# The hook group's expected help now includes the handoff command shipped for PreCompact.
# Git's list merger used a Python snippet; its PATH command now appears as merge-roadmap.
# forge land joins the list after merge (FORGE-LAND-1), and forge roadmap retire after add.
# Machine views deliberately add --json to next and board (FORGE-MOD-1).
# forge upgrade joins the list (FORGE-UPGRADECMD-1).
# Test adds the lane and picker; stop adds cancellation; FORGE-BOARD-3 adds assign.
# Dropping and restoring a fix adds a fix subcommand, with no new top-level command.
# Amend now offers --append alongside --done and describes the preview of both texts.
# Open decisions adds listing and answer commands to the existing decision group.
# Sign-off review stops add owner choices to decision accept, keeping the exact help contract.
# Root help used to show one list, including internal routes. The public
# sections replace that list, and direct help remains in this same matrix.
# Ask now describes same-family continuation and read-only turns.
# Next now explains how to move items as well as how to list the queue.
HELP_GOLDEN = {'': 'usage: forge [-h] [--version] command ...\n'
                   '\n'
                   'Forge takes a story from approval to a merged pull request.\n'
                   '\n'
                   'options:\n'
                   '  -h, --help  show this help message and exit\n'
                   "  --version   show program's version number and exit\n"
                   '\n'
                   'Everyday:\n'
                   '  start     Choose how an idea starts\n'
                   '  next      Say where things stand and give the exact next command\n'
                   '  board     Open the live board page on this computer\n'
                   "  lanes     Show this release's machine-wide runs\n"
                   '  ask       Continue the last conversation in this checkout and model family.\n'
                   '            Every turn is read-only.\n'
                   '  work      Run the configured worker on a task or fix\n'
                   '  test      Run tests in the machine test lane; --change selects related tests\n'
                   '            and checks\n'
                   '  close     Close a task or fix by the close rule\n'
                   '  land      Build, close, fix and merge a task or fix\n'
                   '  merge     Merge a ready item when this repo allows it\n'
                   '\n'
                   'Advanced:\n'
                   '  init      Set up a new repo: forge.toml, the docs skeleton, the first\n'
                   '            commit, then sync\n'
                   '  sync      Write the generated adapter files and git hooks for the pinned\n'
                   '            version\n'
                   '  doctor    Check tools, versions, hooks, adapter drift and the named CI\n'
                   '            checks\n'
                   '  upgrade   Upgrade Forge in this repo to a release, or the newest, through\n'
                   '            one fix\n'
                   '  stop      Stop a running or waiting run (only a person)\n'
                   '  note      Send a note to a running Codex turn\n'
                   '  story     Start a story, or record its outcome\n'
                   '  read      Run a round of the cold read of a story doc, spec or decision\n'
                   '  assign    Give a story or part to a developer by GitHub username\n'
                   '  task      Start a task\n'
                   '  fix       Start a fix, let it go over the fix limit, or change its done-when\n'
                   '  release   Publish the latest tested default commit to the release branch\n'
                   '  spec      Save and confirm specs, weigh whether a build pays back, and\n'
                   '            record its result\n'
                   '  decision  Write, accept, list and answer decisions\n'
                   '  roadmap   Add and retire roadmap items\n',
 'note': 'usage: forge note [-h] item text\n\n'
         'Send a note to a running Codex turn\n\n'
         'positional arguments:\n'
         "  item        Task, fix, plan, or 'ask' for this checkout\n"
         '  text\n\n'
         'options:\n  -h, --help  show this help message and exit\n',
 'decision': 'usage: forge decision [-h] {new,accept,open,answer} ...\n'
             '\n'
             'Write, accept, list and answer decisions\n'
             '\n'
             'options:\n'
             '  -h, --help            show this help message and exit\n'
             '\n'
             'commands:\n'
             '  {new,accept,open,answer}\n'
             '    new                 Write a decision record\n'
             '    accept              Accept a decision after the human confirms in chat\n'
             '    open                List open decisions, highest first\n'
             '    answer              Record client answers or past-due defaults in one\n'
             '                        decision\n',
 'fix': 'usage: forge fix [-h] {start,drop,allow-large,amend} ...\n'
        '\n'
        'Start a fix, let it go over the fix limit, or change its done-when\n'
        '\n'
        'options:\n'
        '  -h, --help            show this help message and exit\n'
        '\n'
        'commands:\n'
        '  {start,drop,allow-large,amend}\n'
        '    start               Start a fix from the freshly fetched default branch or\n'
        '                        a named parent\n'
        '    drop                Drop a fix with a reason, or restore it with --undo\n'
        "    allow-large         Record the human's permission for this fix to go over\n"
        '                        the fix limit\n'
        '    amend               Show the old and new Done-when, then replace it with\n'
        '                        --done or add text with --append\n',
 'hook': 'usage: forge hook [-h]\n'
         '                  {context,handoff,approval,deny,usage,pre-commit,pre-push,merge-roadmap,pr-check}\n'
         '                  ...\n'
         '\n'
         'Internal: the one entry point that git hooks, host hooks and CI call\n'
         '\n'
         'options:\n'
         '  -h, --help            show this help message and exit\n'
         '\n'
         'commands:\n'
         '  {context,handoff,approval,deny,usage,pre-commit,pre-push,merge-roadmap,pr-check}\n'
         '    context             Session start: print forge next and the story state\n'
         '    handoff             Before compaction: save forge next beside the agent\'s\n'
         '                        decisions and lessons\n'
         '    approval            After a plan or question tool: record approvals and\n'
         '                        count human touches\n'
         '    deny                Before a shell command: block destructive commands,\n'
         '                        --no-verify and gh pr merge\n'
         '    usage               Record native Claude Code subagent usage without\n'
         '                        blocking the agent\n'
         '    pre-commit          The git pre-commit rules\n'
         '    pre-push            The git pre-push rules\n'
         '    merge-roadmap       Merge the roadmap or spotted list for git\n'
         '    pr-check            The required forge-pr-check, run from the base branch\n',
 'roadmap': 'usage: forge roadmap [-h] {add,retire} ...\n'
            '\n'
            'Add and retire roadmap items\n'
            '\n'
            'options:\n'
            '  -h, --help    show this help message and exit\n'
            '\n'
            'commands:\n'
            '  {add,retire}\n'
            '    add         Add roadmap items from a confirmed spec\n'
            '    retire      Mark a pending roadmap item superseded by the spec that\n'
            '                replaces it\n',
 'spec': 'usage: forge spec [-h] {save,confirm,measure,payback} ...\n'
         '\n'
         'Save and confirm specs, weigh whether a build pays back, and record its result\n'
         '\n'
         'options:\n'
         '  -h, --help            show this help message and exit\n'
         '\n'
         'commands:\n'
         '  {save,confirm,measure,payback}\n'
         '    save                Save a spec as a draft\n'
         '    confirm             Mark a spec confirmed after the human confirms in chat\n'
         "    measure             Record the measured result in a confirmed spec's\n"
         '                        Success measure; it stays confirmed\n'
         '    payback             Say whether a build pays back: build, smallest slice\n'
         "                        first, don't build or find out first\n",
 'story': 'usage: forge story [-h] {drop,new,done,approve} ...\n'
          '\n'
          'Start a story, or record its outcome\n'
          '\n'
          'options:\n'
          '  -h, --help            show this help message and exit\n'
          '\n'
          'commands:\n'
          '  {drop,new,done,approve}\n'
          '    drop                Drop or hold a story and keep its branches\n'
          '    new                 Start a story branch, worktree and story doc, or\n'
          '                        promote a fix\n'
          "    done                Record a finished story's outcome sentence and dates\n"
          '    approve             Read and approve the current story plan in your own\n'
          '                        terminal\n',
 'task': 'usage: forge task [-h] {start,withdraw,feature,feature-check} ...\n'
          '\n'
          'Start a task\n'
          '\n'
          'options:\n'
          '  -h, --help            show this help message and exit\n'
          '\n'
          'commands:\n'
          '  {start,withdraw,feature,feature-check}\n'
          '    start               Start a task in its own branch and worktree\n'
          '    withdraw            Save a started part and remove its branch and worktree\n'
          '    feature             Build a feature from the starter.\n'
          '    feature-check       Check that a removed feature left nothing behind.\n',
 # The starter adds an opt-in flag; keep runner selection and the remaining CLI contract.
 'init': 'usage: forge init [-h] [--starter [{react,python}]]\n'
         '                  [--tools {both,claude,codex,antigravity}]\n'
         '                  [--actions {yes,no}] [--test TEST] [--runner RUNNER]\n'
         '                  [--checks CHECK] [--interfaces GLOB] [--approver APPROVER]\n'
         '                  [--merger MERGER] [--never-touch PATH]\n'
         '\n'
         'Set up a new repo: forge.toml, the docs skeleton, the first commit, then sync\n'
         '\n'
         'options:\n'
         '  -h, --help            show this help message and exit\n'
         '  --starter [{react,python}]\n'
         '                        start a new app from a starter: react (the default) or\n'
         '                        python (a FastAPI backend)\n'
         '  --tools {both,claude,codex,antigravity}\n'
         '                        choose the tools for builds, reads and reviews\n'
         '  --actions {yes,no}    whether this repo runs GitHub Actions\n'
         '  --test TEST           a repo with history: its test command\n'
         '  --runner RUNNER       GitHub Actions runner label (default: ubuntu-24.04)\n'
         '  --checks CHECK        a repo with history: a check branch protection\n'
         '                        requires\n'
         '  --interfaces GLOB     a repo with history: its route or migration folders\n'
         '  --approver APPROVER   a repo with history: who approves stories\n'
         '  --merger MERGER       a repo with history: who merges pull requests\n'
         '  --never-touch PATH    a repo with history: a path agents never change\n',
 'sync': 'usage: forge sync [-h]\n'
         '\n'
         'Write the generated adapter files and git hooks for the pinned version\n'
         '\n'
         'options:\n'
         '  -h, --help  show this help message and exit\n',
 'doctor': 'usage: forge doctor [-h] [--fix]\n'
           '\n'
           'Check tools, versions, hooks, adapter drift and the named CI checks\n'
           '\n'
           'options:\n'
           '  -h, --help  show this help message and exit\n'
           '  --fix       repair what doctor safely can: the pinned Forge, the agent SDKs,\n'
           '              the git hooks, the folders of finished work and the files forge\n'
           '              sync writes\n',
 'upgrade': 'usage: forge upgrade [-h] [release]\n'
            '\n'
            'Upgrade Forge in this repo to a release, or the newest, through one fix\n'
            '\n'
            'positional arguments:\n'
            '  release     such as v1.3.0; the newest when left out\n'
            '\n'
            'options:\n'
            '  -h, --help  show this help message and exit\n',
 'next': 'usage: forge next [-h] [--wait] [--offline] [--move ITEM] [--before OTHER]\n'
         '                  [--after OTHER] [--queue] [--watch]\n'
         '\n'
         'Say where things stand and give the exact next command\n'
         '\n'
         'options:\n'
         '  -h, --help      show this help message and exit\n'
         '  --wait          Wait for new stops, merges, and failures\n'
         '  --offline       Show local runner status and saved owner stops\n'
         '  --move ITEM     Move an item in the work queue\n'
         '  --before OTHER  Put the item before this key\n'
         '  --after OTHER   Put the item after this key\n'
         '  --queue         Show all items in the work queue\n'
         '  --watch         Show live runner progress in a terminal\n',
 'board': 'usage: forge board [-h] [--json] [--out PATH]\n'
          '\n'
          'Open the live board page on this computer\n'
          '\n'
          'options:\n'
          '  -h, --help  show this help message and exit\n'
          '  --json      Print the machine view\n'
          '  --out PATH  write every item\'s facts here as JSON instead\n',
 'story new': 'usage: forge story new [-h] [--from-fix FIX] key [title]\n'
              '\n'
              'Start a story branch, worktree and story doc, or promote a fix\n'
              '\n'
              'positional arguments:\n'
              '  key\n'
              '  title\n'
              '\n'
              'options:\n'
              '  -h, --help      show this help message and exit\n'
              '  --from-fix FIX\n',
 'story done': 'usage: forge story done [-h] key outcome\n'
               '\n'
               "Record a finished story's outcome sentence and dates\n"
               '\n'
               'positional arguments:\n'
               '  key\n'
               '  outcome\n'
               '\n'
               'options:\n'
               '  -h, --help  show this help message and exit\n',
 'read': 'usage: forge read [-h] [--resolve {accept,more,split}] [--reason REASON]\n'
         '                  target\n'
         '\n'
         'Run a round of the cold read of a story doc, spec or decision\n'
         '\n'
         'positional arguments:\n'
         '  target                a story key, spec slug or decision slug\n'
         '\n'
         'options:\n'
         '  -h, --help            show this help message and exit\n'
         '  --resolve {accept,more,split}\n'
         '  --reason REASON\n',
 'assign': 'usage: forge assign [-h] item login\n'
           '\n'
           'Give a story or part to a developer by GitHub username\n'
           '\n'
           'positional arguments:\n'
           '  item\n'
           '  login\n'
           '\n'
           'options:\n'
           '  -h, --help  show this help message and exit\n',
 'task start': 'usage: forge task start [-h] [--tool FAMILY] KEY/TASK\n'
               '\n'
               'Start a task in its own branch and worktree\n'
               '\n'
               'positional arguments:\n'
               '  KEY/TASK\n'
               '\n'
               'options:\n'
               '  -h, --help     show this help message and exit\n'
               '  --tool FAMILY  build this item with this tool, now and in later rounds\n',
 'task feature': 'usage: forge task feature [-h] --one ONE --field FIELD plural\n'
                 '\n'
                 'Build a feature from the starter.\n'
                 '\n'
                 'positional arguments:\n'
                 '  plural\n'
                 '\n'
                 'options:\n'
                 '  -h, --help     show this help message and exit\n'
                 '  --one ONE\n'
                 '  --field FIELD\n',
 'fix start': 'usage: forge fix start [-h] --done DONE_WHEN [--kind {ui,backend,mechanical}]\n'
              '                       [--slug NAME] [--parent BRANCH] [--tool FAMILY]\n'
              '                       [--regression-of ORIGIN]\n'
              '                       [--escape-kind {fix-forward,revert,release-failure}]\n'
              '                       why\n'
              '\n'
              'Start a fix from the freshly fetched default branch or a named parent\n'
              '\n'
              'positional arguments:\n'
              '  why\n'
              '\n'
              'options:\n'
              '  -h, --help            show this help message and exit\n'
              '  --done DONE_WHEN\n'
              '  --kind {ui,backend,mechanical}\n'
              '                        the worker kind; required for prototype fixes\n'
              "  --slug NAME           the fix's name, instead of one cut from the why\n"
              '  --parent BRANCH       start from this local Forge work branch\n'
              '  --tool FAMILY         build this item with this tool, now and in later\n'
              '                        rounds\n'
              '  --regression-of ORIGIN\n'
              '                        merged item, pull request, or commit this fix repairs\n'
              '  --escape-kind {fix-forward,revert,release-failure}\n'
              '                        confirmed escape kind (defaults to fix-forward with\n'
              '                        --regression-of)\n',
 'fix drop': 'usage: forge fix drop [-h] [--because REASON] [--undo] FIX\n'
             '\n'
             'Drop a fix with a reason, or restore it with --undo\n'
             '\n'
             'positional arguments:\n'
             '  FIX\n'
             '\n'
             'options:\n'
             '  -h, --help        show this help message and exit\n'
             '  --because REASON\n'
             '  --undo\n',
 'fix allow-large': 'usage: forge fix allow-large [-h] reason\n'
                    '\n'
                    "Record the human's permission for this fix to go over the fix limit\n"
                    '\n'
                    'positional arguments:\n'
                    '  reason\n'
                    '\n'
                    'options:\n'
                    '  -h, --help  show this help message and exit\n',
 'fix amend': 'usage: forge fix amend [-h] [--done DONE_WHEN] [--append TEXT] --because WHY\n'
              '                       [--regression-of ORIGIN]\n'
              '                       [--escape-kind {fix-forward,revert,release-failure}]\n'
              '                       FIX\n'
              '\n'
              'Show the old and new Done-when, then replace it with --done or add text with\n'
              '--append\n'
              '\n'
              'positional arguments:\n'
              '  FIX\n'
              '\n'
              'options:\n'
              '  -h, --help            show this help message and exit\n'
              '  --done DONE_WHEN\n'
              '  --append TEXT\n'
              '  --because WHY\n'
              '  --regression-of ORIGIN\n'
              '                        merged item, pull request, or commit this fix repairs\n'
              '  --escape-kind {fix-forward,revert,release-failure}\n'
              '                        confirmed escape kind (defaults to fix-forward or\n'
              '                        keeps existing kind)\n',
 'work': 'usage: forge work [-h] [--note TEXT] [--tool FAMILY] item\n'
         '\n'
         'Run the configured worker on a task or fix\n'
         '\n'
         'positional arguments:\n'
         '  item\n'
         '\n'
         'options:\n'
         '  -h, --help     show this help message and exit\n'
         '  --note TEXT    guide this round of work\n'
         '  --tool FAMILY  build this item with this tool, now and in later rounds\n',
 # Session handbacks name their round so stopped or replaced results cannot be recorded.
 'handback': 'usage: forge handback [-h] [--text TEXT] --round ROUND --subagent SUBAGENT\n'
             '                      target\n'
             '\n'
             'Record the result of a session subagent\n'
             '\n'
             'positional arguments:\n'
             '  target\n'
             '\n'
             'options:\n'
             '  -h, --help           show this help message and exit\n'
             '  --text TEXT\n'
             '  --round ROUND\n'
             '  --subagent SUBAGENT\n',
 'close': 'usage: forge close [-h] [--show] [--no-review] [--by NAME] [--dismiss N]\n'
          '                   [--because FILE:LINE_REASON]\n'
          '                   [--resolve {more,narrow,split,accept,switch,same}]\n'
          '                   [--tool FAMILY] [--reviewer FAMILY] [--reason REASON]\n'
          '                   item\n'
          '\n'
          'Close a task or fix by the close rule\n'
          '\n'
          'positional arguments:\n'
          '  item\n'
          '\n'
          'options:\n'
          '  -h, --help            show this help message and exit\n'
          '  --show\n'
          '  --no-review\n'
          '  --by NAME\n'
          '  --dismiss N\n'
          '  --because FILE:LINE_REASON\n'
          '  --resolve {more,narrow,split,accept,switch,same}\n'
          '  --tool FAMILY         With --resolve switch, choose claude, codex, or\n'
          '                        antigravity\n'
          '  --reviewer FAMILY     Choose an installed reviewer (claude, codex, or\n'
          '                        antigravity) who did not build any round. The choice\n'
          '                        lasts until you choose another.\n'
          "  --reason REASON       The person's reason for a skip or choice after a\n"
          '                        review loop stop\n',
 'merge': 'usage: forge merge [-h] [--outcome OUTCOME] item\n'
          '\n'
          'Merge a ready item when this repo allows it\n'
          '\n'
          'positional arguments:\n'
          '  item\n'
          '\n'
          'options:\n'
          '  -h, --help         show this help message and exit\n'
          '  --outcome OUTCOME  outcome for a story\'s last task; defaults to its title\n',
 'spec save': 'usage: forge spec save [-h] slug\n'
              '\n'
              'Save a spec as a draft\n'
              '\n'
              'positional arguments:\n'
              '  slug\n'
              '\n'
              'options:\n'
              '  -h, --help  show this help message and exit\n',
 'spec confirm': 'usage: forge spec confirm [-h] --by NAME slug\n'
                 '\n'
                 'Mark a spec confirmed after the human confirms in chat\n'
                 '\n'
                 'positional arguments:\n'
                 '  slug\n'
                 '\n'
                 'options:\n'
                 '  -h, --help  show this help message and exit\n'
                 '  --by NAME\n',
 'spec measure': 'usage: forge spec measure [-h] --result TEXT slug\n'
                 '\n'
                 "Record the measured result in a confirmed spec's Success measure; it stays\n"
                 'confirmed\n'
                 '\n'
                 'positional arguments:\n'
                 '  slug\n'
                 '\n'
                 'options:\n'
                 '  -h, --help     show this help message and exit\n'
                 '  --result TEXT\n',
 'spec payback': 'usage: forge spec payback [-h] [--build-days DAYS] [--day-rate AMOUNT]\n'
                 '                          [--hours-per-month HOURS] [--people COUNT]\n'
                 '                          [--hourly-rate AMOUNT] [--revenue-per-month AMOUNT]\n'
                 '                          [--incident-cost AMOUNT] [--incident-chance CHANCE]\n'
                 '                          [--confidence {measured,estimated,guessed}]\n'
                 '\n'
                 "Say whether a build pays back: build, smallest slice first, don't build or\n"
                 'find out first\n'
                 '\n'
                 'options:\n'
                 '  -h, --help            show this help message and exit\n'
                 '  --build-days DAYS\n'
                 '  --day-rate AMOUNT\n'
                 '  --hours-per-month HOURS\n'
                 '                        hours saved per person each month\n'
                 '  --people COUNT\n'
                 '  --hourly-rate AMOUNT\n'
                 '  --revenue-per-month AMOUNT\n'
                 '  --incident-cost AMOUNT\n'
                 '  --incident-chance CHANCE\n'
                 '                        the chance each month, from 0 to 1\n'
                 '  --confidence {measured,estimated,guessed}\n'
                 '                        weighs the value by 1, 1/2 or 1/5 (default: guessed)\n',
 'decision new': 'usage: forge decision new [-h] slug\n'
                 '\n'
                 'Write a decision record\n'
                 '\n'
                 'positional arguments:\n'
                 '  slug\n'
                 '\n'
                 'options:\n'
                 '  -h, --help  show this help message and exit\n',
 'decision accept': 'usage: forge decision accept [-h] --by NAME [--resolve {accept,more,split}]\n'
                    '                             [--reason REASON]\n'
                    '                             slug\n'
                    '\n'
                    'Accept a decision after the human confirms in chat\n'
                    '\n'
                    'positional arguments:\n'
                    '  slug\n'
                    '\n'
                    'options:\n'
                    '  -h, --help            show this help message and exit\n'
                    '  --by NAME\n'
                    '  --resolve {accept,more,split}\n'
                    "  --reason REASON       The owner's choice after a sign-off review stop\n",
 'roadmap add': 'usage: forge roadmap add [-h] spec\n'
                '\n'
                'Add roadmap items from a confirmed spec\n'
                '\n'
                'positional arguments:\n'
                '  spec\n'
                '\n'
                'options:\n'
                '  -h, --help  show this help message and exit\n',
 'roadmap retire': 'usage: forge roadmap retire [-h] --by SPEC key\n'
                   '\n'
                   'Mark a pending roadmap item superseded by the spec that replaces it\n'
                   '\n'
                   'positional arguments:\n'
                   '  key\n'
                   '\n'
                   'options:\n'
                   '  -h, --help  show this help message and exit\n'
                   '  --by SPEC\n',
 'hook context': 'usage: forge hook context [-h]\n'
                 '\n'
                 'Session start: print forge next and the story state\n'
                 '\n'
                 'options:\n'
                 '  -h, --help  show this help message and exit\n',
 'hook approval': 'usage: forge hook approval [-h]\n'
                  '\n'
                  'After a plan or question tool: record approvals and count human touches\n'
                  '\n'
                  'options:\n'
                  '  -h, --help  show this help message and exit\n',
 'hook deny': 'usage: forge hook deny [-h]\n'
              '\n'
              'Before a shell command: block destructive commands, --no-verify and gh pr\n'
              'merge\n'
              '\n'
              'options:\n'
              '  -h, --help  show this help message and exit\n',
 'hook pre-commit': 'usage: forge hook pre-commit [-h]\n'
                    '\n'
                    'The git pre-commit rules\n'
                    '\n'
                    'options:\n'
                    '  -h, --help  show this help message and exit\n',
 'hook pre-push': 'usage: forge hook pre-push [-h]\n'
                  '\n'
                  'The git pre-push rules\n'
                  '\n'
                  'options:\n'
                  '  -h, --help  show this help message and exit\n',
 'hook pr-check': 'usage: forge hook pr-check [-h]\n'
                  '\n'
                  'The required forge-pr-check, run from the base branch\n'
                  '\n'
                  'options:\n'
                  '  -h, --help  show this help message and exit\n'}


HELP_GOLDEN["start"] = (
    "usage: forge start [-h] idea\n\nChoose how an idea starts\n\n"
    "positional arguments:\n  idea\n\noptions:\n  -h, --help  show this help message and exit\n"
)


def _copy_forge(repo, tmp_path):
    package = tmp_path / "plugged" / "forge"
    shutil.copytree(SOURCE, package)
    (repo.bin / "forge").write_text(
        conftest.FORGE_SHIM.format(python=sys.executable, src=str(package.parent)),
        encoding="utf-8",
    )
    return package


def callable_root_commands(repo):
    # An invalid choice still reports the parser's full inventory, including
    # internal routes that are deliberately absent from root help.
    invalid = repo.forge("unknown-command")
    assert invalid.returncode != 0 and "invalid choice" in invalid.stderr
    return invalid.stderr.split("{", 1)[1].split("}", 1)[0].split(",")


def commands_keep_their_help_and_register_a_new_owner(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("COLUMNS", "80")
    for words, expected in HELP_GOLDEN.items():
        result = repo.forge(*words.split(), "--help")
        assert (result.returncode, result.stdout, result.stderr) == (0, expected, ""), words

    package = _copy_forge(repo, tmp_path)
    owner = package / "probe.py"
    owner.write_text(
        'def probe(args):\n    print(f"{type(args.dismiss[0]).__name__}:{args.dismiss}")\n'
        'COMMANDS = [{"words": "probe", "run": "probe", "changes_state": False, '
        '"help": "A newly owned command", '
        '"args": [(("--dismiss",), {"type": int, "action": "append", "metavar": "N"})], '
        '"position": 15, '
        '"listing": "| `forge probe` | A newly owned command |"}]\n',
        encoding="utf-8",
    )
    # Names are registered without scanning implementations; declarations still own all options.
    with (package / "cli.py").open("a", encoding="utf-8") as file:
        file.write('\nROUTES["probe"] = "probe"\n')
    assert "probe" in repo.forge("--help").stdout
    assert repo.forge("probe", "--dismiss", "7", "--dismiss", "8").stdout == "int:[7, 8]\n"
    assert "invalid int value" in repo.forge("probe", "--dismiss", "seven").stderr
    owner.write_text(
        'def run(args):\n    print("group command ran")\n'
        'COMMANDS = [{"words": "probe run", "run": "run", "changes_state": False, '
        '"help": "Run the probe", "args": [], "position": 15, '
        '"listing": "| `forge probe run` | Run the probe |"}]\n',
        encoding="utf-8",
    )
    with (package / "cli.py").open("a", encoding="utf-8") as file:
        file.write('\nROUTES.pop("probe")\nROUTES["probe run"] = "probe"\n'
                   'GROUP_OWNERS["probe"] = "probe"\n')
    assert "group help missing: probe" in repo.forge("--help").stderr
    with owner.open("a", encoding="utf-8") as file:
        file.write('GROUP_HELP = {"probe": "Probe commands"}\n')
    assert repo.forge("probe", "run").stdout == "group command ran\n"
    (package / "other.py").write_text('GROUP_HELP = {"probe": "Duplicate"}\n',
                                      encoding="utf-8")
    # Unregistered files no longer participate in command discovery or group ownership.
    assert repo.forge("probe", "run").stdout == "group command ran\n"
