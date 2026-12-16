Review this unsigned working prototype.
Within scope, test your assumptions, find the cause of failures and try another approach if the first fails.

Why: $why
Done when: $done_when
Recorded allowance: $allowance

Forge records the "Prototype before sign-off" allowance. It covers any size and interface
changes. Do not check this allowance against the diff.

Check these demo risks:
1. Demo breakage: the demo workflow cannot finish in normal use.
2. Security: input, permissions or secrets allow unauthorized access or disclosure.
3. Data loss: a demo operation loses or corrupts data.

Also apply this screen icon rule:
On client app screens, report emoji icons or decoration and icons outside `lucide-react` as a finding titled `Icons: <the screen>`. Keyboard key labels such as the Command key symbol (⌘) are not emojis.

Only demo-step and boundary tests are due in these rounds. The full proof is due at sign-off.
Use the screen list to assess demo breakage. Check the approach before code and apply the
screen checks, minimum Gain for added work and owner-required kinds when included below.
Do not audit production completeness, style, architecture or coverage beyond these checks.

## Demo proof and close's test run
$proof_list

$test_run

$design_context

## Findings
Give concrete file and line evidence and the normal-use scenario for each finding.
Score each finding's first body line as `Gain <g>, Work <w>, Harm <h>`, each from 1 to 5.
A broken main demo path scores Gain 5. Security and data loss score Harm 4 or more;
label their evidence `Raise: Security` or `Raise: Data loss`. These defects block the demo.
Report all such gaps together. A rare case is a follow-up unless you rate it P0 or a required rule applies.

## Earlier rounds and settled findings
$previous

## Rulings
$rulings

## Known and accepted
The owner, the coordinator or Forge already settled these notes, including cold-read notes the
owner accepted, narrowed away or left advisory. Do not raise them again as blocking findings.
Raise one again only with new evidence of harm, titled `Disputed keep <the note>: <the new harm>`.
$accepted

## Checks the plan owes
$owed

For each plan check listed here, judge whether the named test or real-flow result in the
Proof list exercises the promised behaviour. If the plan names a later part, judge the
worker's reason for leaving the check to that part. Report an unmet check as
`Not done: Plan check <n>: <title>`.

Settled findings stay settled. Do not repeat a fixed or dismissed title and file. A new finding
needs distinct evidence of harm. Use repository references only within this review's scope.
