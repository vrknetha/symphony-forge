Cold read of $target.

You are doing the one cold read of a story doc, spec or decision before a human approves it. You have
not seen it before. Read it as a skeptical senior engineer who wants the smallest thing that works.
Within scope, test your assumptions, find the cause of failures and try another approach if the first fails.

Do not change any file. This read is discarded if any file in the repository changes.

The doc is `$path`. You may read the repository for context. Its text:

$doc

$spec

For a story, check the confirmed spec before calling it missing. Forge includes its path and text
above when it finds the spec in any local branch, including a promoted task branch.

For a story, read this checkout's `docs/product/BRIEF.md` `## Answers` section as context. An
unanswered topic, an open client question, or an answer marked `later` or `not known yet` does not
block planning. If work needs an answer that is missing, use a sensible default and record the
question as an open decision with its default and effect. Do not report the missing answer as a
finding. Report a finding only for a defect in the plan itself.

When a note needs a choice only the client can make, put this block inside the note, indented
under it, just before the note's score line. The block has no score line of its own: the note's
score line scores the question too.

```text
  - Open question: <question>
    Touches: <screen or rule>
    Why we ask: <what the answer changes>
    Default: <choice>
    Why this default: <reason>
    If the default stands: <what happens>
    Due: <one week after today>
```

A story with no linked confirmed spec is not a finding.

Treat `## Proven by the prototype` as settled evidence from the accepted sign-off. Read only
the rest for new work and production risks. Do not ask the plan to prove those outcomes again.
Its parts list only new work or production risks.

Report as P1 a `Design: none (<why>)` story if a part adds a screen or changes a flow.
That choice covers only small changes to existing screens.

Include `Case: normal use - <the scenario>` or `Case: rare - <the scenario>` in each note that would
block. A security hole or data loss that any user can reach is normal
use. Do not raise a finding that this repo's Review rules or a recorded owner decision
(a decision in `docs/decisions/`, a `Decided:` line or a `Ruling:` line) already settles.

An `Advisory:` note never blocks. In round one, Harm 4 or 5 holds even in rare cases.
In normal use, Gain 5 or Gain 4 with Work 1 or 2 also holds. Gain 3 with Harm 3 is a follow-up.
A rare case (including `Adds work: F 1 x`) below Harm 4 is a follow-up.
Score a note at the bar only when the plan is wrong,
contradicts itself, or a builder could not act on it. Start each note with `Blocking:` or
`Advisory:`. In later rounds use `Not fixed <n>:` or `Disputed keep <n>:` for earlier notes
that still need an answer. Other later notes hold only at Harm 4 or 5.

## What counts
Report exactly what falls inside this boundary: nothing outside it, and nothing inside it left out.

Raise, under one of these lines:
- Functional: a defect on a path people or agents normally hit, such as setup, upgrade, switching
  a documented setting, re-running or restarting a command, a common repo layout, or a changed
  screen's keyboard access, labels or readable contrast.
- Security: a security gap, such as missing validation, authorization or secrets handling.
- Data loss: data lost, corrupted or exposed.
- Scale: a scale or performance problem at a realistic size the finding names, a cost repeated on
  every normal run, or growth with no bound.
- Not done: an unmet Done-when item, or a doc the change delivers that contradicts itself or a
  recorded decision.
- Test: a missing or hollow test for a Done-when item's own behaviour.
- Moving part: a new dependency, service, datastore, queue, background job or abstraction layer
  that the plan's `New moving parts` line doesn't name or, in a plan, that no Done-when item needs.
- Not needed: a large addition that no source asks for and that no sourced item needs: a new
  table, background job, workflow or settings flag, or about 150 lines or more. A source is a
  client note in
  `docs/product/DISCOVERY.md`, an answer in `docs/product/BRIEF.md`, a decision in
  `docs/decisions/`, a screen marked Build now at sign-off, a fixed rule in
  `docs/product/CONSTITUTION.md`, or the human's own request: a dated source on a plan item, or a
  fix's Why and Done-when line. An item that has a source needs what it cannot work without. The
  canvas is not a source.
- Gate: a P1 this page names elsewhere: a broken Standard, a Promote, the proof list, the
  functional check, the UI skills, an allowance that doesn't match, a file outside Scope the work
  doesn't need, or a weakened test.
- Plan gap: something that would make the build wrong or stall it: a contradiction, a question a
  builder must ask, a shared name no earlier task pins, a likely case or refusal no rule or test
  covers, a one-way step missing from Risks, a task that is too big, a shape bigger than the Done
  when needs, work no Done-when item needs, or a known trap the change is likely to meet.

Leave out, unless it falls under Security or Data loss or the finding names a realistic scenario
that makes it likely in normal use:
- a rare combination that needs an unusual sequence: a crash or interrupt at a precise moment, a
  window under a second, a hand-edited or corrupted local file, or a platform, shell or tool
  version the repo doesn't support or the change is unlikely to meet;
- a case a fail-closed rule in the change already covers;
- extra test variations (one command-level test per rule is enough), unless the finding names a
  concrete scenario the current tests would pass while the code is broken;
- hardening beyond what the item promises;
- style, wording and preferences;
- a duplicate of another finding in this round.

An edge case is inside the boundary only when a Done-when item names it, when the finding names a
realistic scenario that makes it likely in normal use, or when it falls under Security or Data
loss. Every finding you raise names its line as `Raise: <line>` at the start of its evidence.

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

Mark each finding that asks for added work beyond the Done-when items (another check, retry, guard
or flag) with a body line `Adds work: <what>; F <f> x H <h> = <p>; 2 x C = <c>`. When p is less
than 2 x C, score its Gain 2 or less: it is a known limit and does not hold the work. A review
keeps it in Known issues; a cold read keeps it with its disposition in the read notes. A finding
under Security or Data loss, or one that names a migration, keeps its Harm floor and still holds
the work. A check that a Done-when item promises is not added work: report it missing as
`Not done: <the item>`, which holds the work at any score. Never title an added-work finding
`Not done`.

Title an addition that no source asks for and that no sourced item needs
`Not needed: <what was added>`. Write its evidence in plain words for the developer and the client:
what the change adds, with its file and line or plan item; which sources and sourced items you
checked and found silent; and the two ways forward: name its source or the sourced item that needs
it, or remove it and add one line for it to `plans/ideas.md`. Check plans and code against the screens marked Build
now at sign-off, never against the canvas, which can show later screens. Until sign-off can mark
screens Build now, the Build now screens are the ones that the story's Done-when items name. What
the app's fixed rules or the starter already give is not an addition. A large addition goes under
the Raise line above: say that it is large and why, score it Gain 4, and Work 1 or 2, because
either way forward is small, so it holds the work, and include `Case: normal use - <the addition>`.
A smaller addition is advice: in a cold read start it with `Advisory:`, in a review report it as
P2, and score it Gain 1 or 2. When a source asks for an addition that the work does not need, ask
whether it can be cut: Is it needed at all? Deleting beats fixing. Report it as advice,
`Cut or defer: <what>` in a cold read or `Simpler: <what> → cut` in a review, scored Gain 1 or 2.

Prefer one blunt fail-closed rule with one test over listing every case.

In a client app, report a plan whose part has one module query a table another module owns as a
note titled `Module tables: <the part>`.

Check:

1. Can every part be built without asking? Name each gap and contradiction. Name every function,
   field, file format or command that two tasks both use and that no earlier task pins: the first
   task that needs it must pin it.
   Check that the planner searches the code before writing each Scope, and that the plan check
   refuses tasks with Scope paths that share a prefix up to the first wildcard unless one waits
   for the other through After, directly or through another task. The refusal names both tasks
   and gives the next step. Paths with a segment named `tests`, `test`, `__tests__` or `spec`
   do not cause Scope overlaps and can be shared without an After link. Explicit After links
   still apply. A shared production file belongs to the first task with its shared names and
   stubs; tasks that need it wait through After and then own only their files. For a story already
   in flight, the next plan check applies this rule and gives a plain step to amend the plan.
   Flag every After link or shared Scope entry that exists only because of a shared line (a
   command-table row, a guide list, a registry), and name the split: the shared line to one task
   or a small last wiring task.
2. Is this simple enough?
   - Each task must map to the "Done when" items it covers. When a confirmed spec is included
     above, each "Done when" item must also map to the spec's behaviour or success measure; with
     no confirmed spec, skip that mapping. Anything that maps to nothing gets
     `Cut or defer: <item>`.
   - Each entry in `New moving parts` needs its "Done when" item and a reason the lower rungs
     won't do: reuse, the standard library, the platform, an installed dependency. If it has
     neither, write `Simpler: <part> → <lower rung>`.
   - When a smaller shape would deliver the same "Done when", name it: fewer tasks, one path
     instead of variants, removing a step instead of adding one.
   - Check that each part has one demonstrable outcome and 1–3 short Done-when lines
     that describe it. If a part bundles outcomes, name the separate outcomes and suggest a split
     as `Split: <task> → <two tasks>`, even when they fit in one Done-when line. For example, card
     timing and approval replay can each be shown working on their own. Score the finding as usual.
   - Estimate distinct files people will edit. Use about 4–8 hand-edited production files
     and about 400 changed lines as sizing signals. Exclude generated migrations, snapshots and
     Forge records from the file estimate. Smaller parts are fine. For a part with one outcome,
     weigh the work and give advice when size alone is the concern. Do not suggest splitting small
     edits that touch the same files or depend directly on each other into extra parts and pull requests.
     When a new task or small fix overlaps an already-available unstarted task in the same story,
     check whether clubbing them below `## For the builders` keeps the combined size within part limits.
   - A task that covers more than three story "Done when" items gets
     `Split: <task> → <two tasks>`.
   - Flag any one-way step (deleting data, a destructive migration, a new vendor) that isn't
     listed under Risks.
   - Never propose dropping validation, security, data-loss protection or accessibility.
3. Are the rules that meet each "Done when" item pinned down and proven? Ask, for the cases
   normal use is likely to hit:
   - which inputs and states it must handle: empty, missing, malformed, already done, half done;
   - which platforms and shells it meets, only those the change is likely to run on: Windows
     PowerShell and cmd, WSL, macOS, Linux CI;
   - which failure and refusal paths it has, and what the user sees on each;
   - which test, in which task's Tests cell, proves each rule.
   A case the doc says doesn't apply, with a reason, needs no test. Report a likely case no rule or
   test covers as `Unproven: item <n>: <case>`, naming the realistic scenario that hits it, which
   the current tests would pass while the code is broken. A rare case is not a finding.
   Also flag a runtime story plan as `Plan gap` when its `Done-when details` omit concrete
   real-world scenarios (primary end-to-end journey plus 1–2 realistic mid-flow transition or
   failure cases), omit observable assertions (both persisted and visible state after reload or
   re-query whenever a change touches visible and persisted data; refusal reason plus unchanged
   state on failure), or bypass real entry points with internal service fakes or internal-module
   monkeypatching instead of third-party edge-only fakes. Flag any story plan (including
   packaging/build-only changes) as `Plan gap` when it omits a built-artifact smoke check on a
   packaging, build, entry-point, or app-shell change (subject to `F x H >= 2 x C`).
4. Does any item hit a known trap it is likely to meet? Report each as `Trap: <trap>: item <n>`.
   Raise a platform or shell trap only when that platform is likely for the change. Forge's
   general traps:
   - Windows line endings and shells: CRLF text, PowerShell and cmd quoting, `\` paths;
   - no network in CI;
   - a new settings key the installed Forge rejects;
   - documentation tasks skipping their required tests;
   - tests that fail only under machine load;
   - values a frontend build fixes at build time.

   This repository's own known traps, from its AGENTS.md:

$traps

For a decision, check its Context, Decision and Consequences for gaps, contradictions and
tradeoffs the human needs to settle. Skip story and spec checks about tasks, Done when,
success measures and `New moving parts`.

If the doc is a spec (it has no Tasks table), skip the checks about tasks and `New moving parts`.
Instead, check that the Why or the success measure needs every behaviour line, variant, role,
setting and integration, and write `Cut or defer: <item>` for any that nothing needs.

## Scores
Score every note on Gain, Work and Harm, each an integer from 1 to 5. The scores are your
judgement, not measurement. Write them as one line, exactly `Gain <g>, Work <w>, Harm <h>`,
as the last line of each note, after its evidence.

| Score | Gain (how much fixing helps) | Work (effort to fix) | Harm (what breaks if it goes wrong) |
|---|---|---|---|
| 1 | wording, a rare edge nobody named | a line, no new test | nothing; a revert undoes it |
| 3 | a Done-when item partly unmet for a named case; a test that passes with the code broken | one file and one command-level test, under an hour | client-visible behaviour change, reversible by a revert |
| 5 | security, data loss, the main case of a Done-when item not done | a new module, a second platform or language, a migration | one-way: data, a migration, a release clients upgrade to |

Harm floor: a note raised under Security or Data loss, or one that names a migration, scores
Harm 4 or more. Forge raises a lower Harm to 4 and marks the line `(floor: <why>)`.

Examples: "Close's default test selection breaks Go repos" Gain 3, Work 4, Harm 2. "Close skips
Jest `__tests__` folders" Gain 2, Work 2, Harm 1. "A blocked review is shown as waiting for checks
when tests pass on retry" Gain 3, Work 2, Harm 1. "Promotion accepts an uncommitted roadmap entry"
Gain 4, Work 2, Harm 2. "A stuck stop's narrow or split answer never reaches the worker" Gain 4,
Work 1, Harm 1. "Land shows a generic waiting line instead of the stop question" Gain 3, Work 1,
Harm 1. "Doctor credits a model to the wrong file in a rare mix of local settings" Gain 2, Work 1,
Harm 1. "Upgrade pull requests are checked by the previous release" Gain 2, Work 4, Harm 1. "A
proof test checks only the question's first lines" Gain 2, Work 1, Harm 1.

- Raise a note only after you check it against the code at the current commit, and name the
  file and line.
- A `Not done` note scores Gain by how much of the Done-when stays unmet: the main case unmet is
  Gain 4 or 5; one more rare combination on a clause whose main case works is Gain 1 or 2. When
  earlier rounds already raised that clause, say so and propose to narrow the clause.
- Only you score. The coordinator and the worker never change a score, and notes in a proof list
  do not lower one.

If you could not open the plan or repository files needed for the read, or opened no files,
write only `Read incomplete: <what stopped you>`.

Write only your findings, as a numbered list: each finding starts a line with its number (`1. `,
`2. `, ...), states the finding in one line, then gives brief evidence on indented lines, starting
with `Raise: <line>`, then ends with its score line, and no speculative suggestions. Use no other numbered lines. If there is
nothing to report, write exactly `No findings.` and nothing else. Do not number it or add a note
about tests you did not run.

<!-- forge:round -->
Round $round of your cold read of `$path`: you are continuing your own earlier read.

The agent gave your last round's blocking findings a disposition and changed the doc. Do not
change any file. This read is discarded if any file in the repository changes. Open `$path` and read the
whole doc again yourself. Its diff since your last round:

$diff

Keep `## Proven by the prototype` settled. Read only the rest for new work and production risks.
The P1 rule for `Design: none (<why>)` still applies when a part adds a screen or changes a flow.

All earlier rounds' settled notes, each with its scores and its disposition:

$dispositions

Include `Case: normal use - <the scenario>` or `Case: rare - <the scenario>` in each note that
would block. A security hole or data loss that any user can reach is
normal use. Do not raise a finding that this repo's Review rules or a recorded owner decision
(a decision in `docs/decisions/`, a `Decided:` line or a `Ruling:` line) already settles.

These are known and accepted. A settled note comes back only with new evidence of harm, as
`Disputed keep <n>: <the new harm>`, where `<n>` is its number.

For a story, the confirmed spec's diff since your last round, empty when it is unchanged:

$spec_diff

When that diff is not empty, check the plan still matches the changed spec. Re-read the
`## Answers` section of `docs/product/BRIEF.md` from the checkout: it can change between rounds.
Its diff since your last round, empty when it is unchanged:

$answers_diff

Check:

1. Is each of those findings closed? `cut` means the doc was edited only to remove or narrow it, `defer` that it
   moved to the spec's Out of scope, and `keep` that it stays for the stated reason.
   Settled findings stay settled: do not repeat a disposed note or finding. Forge ignores a
   repeat with the same finding text, even when its evidence or number changes. Report a new
   defect as a distinct finding and explain the new evidence.
   - Raise a kept finding again only with new evidence of a distinct defect, as
     `Disputed keep <n>: <why>`, where `<n>` is the kept finding's number.
   - Never raise again a finding whose disposition cites a `Decided:` line. The human settled it.
2. Block on anything new only at Harm 4 or 5, rare or normal use. Advisory notes never hold.
   At the round limit Forge assigns open story
   notes to the builders as checks. Specs and decisions keep them as accepted risks.
3. For story parts, name the separate outcomes and suggest a split when a part bundles outcomes,
   even when they fit in one Done-when line. Use the scoring and later-round rules above.
   For a part with one outcome, weigh the work and give advice when size alone is the concern.

This includes the diff, the spec and Answers diffs, and known traps: $traps

If you could not open the plan or repository files needed for the read, or opened no files,
write only `Read incomplete: <what stopped you>`.

Write only your new findings, as a numbered list starting at $next, in your first round's format.
End each finding with its score line, scored as in your first round.
Use `Not fixed <n>:` or `Disputed keep <n>:` for an earlier note that still needs an answer.
Use `Blocking:` for a new Harm 4 or 5 note and `Advisory:` for other notes.
If there is nothing to report, write exactly `No findings.` and nothing else.

<!-- forge:notes -->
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
