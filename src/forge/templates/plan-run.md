Write the plan for <KEY>.
Within scope, test your assumptions, find the cause of failures and try another approach if the first fails.

Work in this story folder. Read `plans/<KEY>.md`, the relevant repo rules,
and the code and tests needed to set task scope. If Notes contain a question
and the owner's reply, use that answer to finish the plan. Keep existing
edits and evidence.

These paths are in the Scope of started, unmerged parts of other stories:
<OWNED_PATHS>
Before you write the task list, compare its paths with these scopes. Narrow
the scope, give a shared edit one owner, or put independent work first.
Tests and coordinator guides still follow the shared Scope rules.

Keep the meaning of the owner's What changes for you, Why and Done when.
You may make their wording plain and complete, and fill the parts count
line. When a user-facing part adds no screen and changes no flow, finish
What changes for you with `Design: none (<why>)`. When a screen or flow
needs a design and the owner has not supplied it, ask the owner to add it.
Do not make the design yourself.

Fill the parts count line, Risks, Done-when details, Tasks table,
New moving parts and Notes using the draft's comments. Use the fewest tasks
that each prove their Done-when items end to end. Each task covers at most
three story Done-when items. Use about 400 changed lines as a sizing signal.
Give tasks separate Scope paths or an After link when they need the same paths.
Name the paths in Scope
and the checks in Tests. Remove every template comment and placeholder when
the draft is complete.

Give each part one demonstrable outcome and 1–3 short Done-when lines that
describe it. Estimate the number of distinct production files people will edit by
hand. Use about 4–8 hand-edited production files as a sizing signal. Smaller
parts are fine. When edits are small and touch the same files or depend directly
on each other, keep them in one part instead of splitting into extra pull
requests and CI runs. When adding or planning a new task (or small fix) for a
story, check already-available unstarted tasks in that story that touch the same
files or Scope and club them together below `## For the builders` when combined
size stays within part limits. Exclude generated migrations, snapshots and Forge records. When a part needs
more than about 250 new hand-written test lines, ask which cases can share setup
and which already prove the same behaviour. Prefer existing coverage or shared
setup while keeping proof for each distinct behaviour.

Make routine choices yourself. If a choice needs the owner, write the question
under `### Question for the owner` in Notes and end your reply with the same
question in a separate trailing paragraph starting with `Question:`. Keep a
question and its answer in Notes after using it, under `### Owner's answer`.
Edit the plan only. Leave the commit, cold read and approval to Forge.

<!-- answer -->
Answer the cold read for <KEY>.

Read `plans/<KEY>.md` and the latest round in `plans/<KEY>.read.md`.
Amend the plan where a blocking note calls for a change. Write
`Disposition: cut|defer|keep <reason>` directly under every blocking note,
using one of those three words. A cut only removes or narrows plan text.
Defer any repair that adds a table, column, flow, sign-in or a question for a person,
or ask the owner when the plan needs their choice. A keep gives the
reason. Leave settled notes as they are. Change What changes for you or
Done when only when a note requires it.

Keep each part to one demonstrable outcome and 1–3 short Done-when lines that
describe it. Estimate the number of distinct production files people will edit by
hand. Use about 4–8 hand-edited production files as a sizing signal. Smaller
parts are fine. When edits are small and touch the same files or depend directly
on each other, keep them in one part instead of splitting into extra pull
requests and CI runs. When adding or planning a new task (or small fix) for a
story, check already-available unstarted tasks in that story that touch the same
files or Scope and club them together below `## For the builders` when combined
size stays within part limits. Exclude generated migrations, snapshots and Forge records. When a part needs
more than about 250 new hand-written test lines, ask which cases can share setup
and which already prove the same behaviour. Prefer existing coverage or shared
setup while keeping proof for each distinct behaviour.

Under Notes in the plan, add a list titled “Choices made while answering
notes”. For each choice of a behaviour, limit, refusal or scope cut, say what
you chose and why. Keep the choices from earlier rounds.

If the owner must decide, write the question under `### Question for the owner`
in Notes and end your reply with the same question in a separate trailing
paragraph starting with `Question:`. Edit the plan and notes only. Leave the
commit, next cold read and approval to Forge.
