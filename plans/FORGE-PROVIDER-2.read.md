---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-02T00:43:39.666900+00:00
seconds: 42.258
read_hash: b7d4502420ba711a47c9bc2b0410b21e0f42db5f
round: 3
passed: yes
doc_seen: b7d4502420ba711a47c9bc2b0410b21e0f42db5f
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 950114bc49d627aff7cdb9a255c657cb874a894b
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
read_bar: narrow
---
# Cold read notes

Written by `forge read`. Under every blocking finding, write one disposition line, amend the
doc, then run `forge read <doc>` again until a round has no blocking notes. Notes marked
`Advisory:` are recorded without requiring a disposition or another round:

- `Disposition: cut` when the doc was edited to remove it;
- `Disposition: defer` when the item moved to the spec's Out of scope;
- `Disposition: keep <one-line reason>` otherwise.

A finding inside What counts is cut or deferred. Keep one only when it falls outside that boundary
or is factually wrong or not worth the change, and give as the reason the Leave out line, the
missing Raise line, the cited fact that disproves it, why it is not worth the change, or the
human's `Decided:` line.

Only a genuine trade-off goes to the human, as a question with options.

## Round 1

1. Blocking: Test runs can read or alter another run on the same box.
   Raise: Security
   Case: normal use - two branches test at the same time.
   [The plan](/plans/FORGE-PROVIDER-2.md:82) gives the shared machine role read access to every run’s input and write access to every run’s output. Both commands also share the machine. A test can discover the other run’s ID, read its uncommitted files, or replace its result; the laptop then uses those results for its [proof check](/src/forge/review.py:543).
   Not done: item 2’s claimed restriction to the keys a run is given.
   Gain 5, Work 4, Harm 4
   Disposition: cut - each box run is its own user with its own private folder, and only the root box script calls S3, so run code cannot read or replace another run's files; IMDS is blocked for run users. The builder proves it in `test_2` (two runs at once) and `test_3` (role has no list right); the Docker-group exception is now in Risks.

2. Blocking: Removing an approved test file does not remove its value from the box’s reach.
   Raise: Security
   Case: normal use - an owner removes a file from `aws_test_files`.
   [The plan](/plans/FORGE-PROVIDER-2.md:75) leaves it in the current secret until `files` runs again. Even after that, the box role can retrieve the preceding secret version: [AWS retains it as `AWSPREVIOUS`](https://docs.aws.amazon.com/secretsmanager/latest/apireference/API_GetSecretValue.html).
   Not done: item 2 allows only currently approved files.
   Gain 4, Work 3, Harm 4
   Disposition: cut - the box writes only the names in `meta.json`, `files` removes the `AWSPREVIOUS` label after each write, and the box role reads only the `AWSCURRENT` stage. Proved in `test_2` and `test_3`.

3. Blocking: The upload rule does not safely handle Git submodules.
   Raise: Security
   Case: normal use - a repo has a submodule containing an ignored `.env` file.
   [The upload](/plans/FORGE-PROVIDER-2.md:74) takes paths from `git ls-files`; a submodule appears as a directory entry, not a list of its allowed files. Recursively archiving that entry can include its ignored files and `.git`; omitting its contents leaves the tested tree incomplete. Forge already recognizes [submodule checkouts](/tests/test_doctor_fix.py:338).
   Not done: item 2 excludes ignored files and Git history.
   Gain 4, Work 3, Harm 4
   Disposition: cut - a submodule (mode 160000) keeps the run on the laptop with one line; proved in `test_2`.

4. Blocking: The claim that no old secret leaves is false for a changed file.
   Raise: Data loss
   Case: normal use - a branch removes a previously committed credential from a file.
   [The upload rule](/plans/FORGE-PROVIDER-2.md:74) sends that file’s base version, including the removed credential. The [Notes](/plans/FORGE-PROVIDER-2.md:132) say no old secret leaves, while the risk text does not identify this exposure.
   Gain 3, Work 1, Harm 4
   Disposition: cut - the base versions come from the merge base on the default branch, so they are already published; the Notes and Risks now say so instead of claiming no old secret leaves.

5. Blocking: Turning boxes off can leave Actions tests waiting for deleted runners.
   Raise: Functional
   Case: normal use - a private repo uses both AWS Actions runners and test boxes.
   [The turn-off order](/plans/FORGE-PROVIDER-2.md:19) deletes their shared stack without first removing `test_runner = "forge-aws"`. The generated workflow continues to use that [test runner label](/src/forge/prcheck.py:310).
   Adds work: restore the existing runner-setting step; F 2 x H 2 = 4; 2 x C = 4.
   Gain 4, Work 2, Harm 3
   Disposition: cut - the turn-off bullet and the SHOW part now remove `test_runner = "forge-aws"` first and `off` refuses while the default branch still sets it; proved in `test_6`.

6. Blocking: Stop releases a box reservation even when the test may still be running.
   Raise: Not done
   Case: normal use - a person stops a run while AWS cannot confirm cancellation.
   [SHOW](/plans/FORGE-PROVIDER-2.md:102) explicitly releases the reservation and removes the row after two minutes without confirmation. A subsequent run can then occupy that capacity while the first continues, contrary to [item 6](/plans/FORGE-PROVIDER-2.md:37) and the confirmed-end rule.
   Gain 4, Work 2, Harm 3
   Disposition: cut - an unconfirmed stop sends no `release`, so the place stays held until the box ends; proved in `test_6`.

7. Blocking: An ordinary `forge test` does not receive the base needed for test selection.
   Raise: Not done
   Case: normal use - a builder runs `forge test` after editing a tracked Python test.
   [SHIP](/plans/FORGE-PROVIDER-2.md:74) includes base versions only for a change run, but the box must construct two commits for every run. Ordinary `forge test` also selects against a base in [review.close_test](/src/forge/review.py:374). With only the working tree, the box has no original contents from which to reconstruct that diff.
   Not done: items 2 and 5 require the allowed tree and the laptop run’s result.
   Gain 5, Work 3, Harm 3
   Disposition: cut - the comparison data is sent for every run, plain `forge test` included; proved in `test_2`.

8. Blocking: New untracked tests disappear from the box’s change selection.
   Raise: Functional
   Case: normal use - a builder creates an untracked Python test and runs `forge test`.
   [SHIP](/plans/FORGE-PROVIDER-2.md:74) includes the file in the working tree but obtains change names from `git diff`, which does not list untracked files. The synthetic base can therefore contain the new file as well. The laptop picker explicitly adds [untracked files](/src/forge/fasttest.py:395), so the box can skip a test that the laptop selects.
   Gain 4, Work 2, Harm 3
   Disposition: cut - `changes.txt` adds untracked, not ignored files as `A`; proved in `test_2`.

9. Blocking: A newly committed file has no base version for the prescribed upload.
   Raise: Plan gap
   Case: normal use - a change adds a tracked source or test file.
   [SHIP](/plans/FORGE-PROVIDER-2.md:74) requires `git show <base>:<path>` for every changed path. That command fails for an added file because it does not exist at the base. The named test does not cover a committed addition.
   Not done: item 2 must handle the working tree of a normal change.
   Gain 4, Work 2, Harm 3
   Disposition: cut - an `A` path has no `base/` file and the box removes it from the first commit; proved in `test_2`.

10. Blocking: The synthetic commits lose the proof list used to select close tests.
    Raise: Functional
    Case: normal use - close’s proof list names an unchanged test that must run.
    [SHIP](/plans/FORGE-PROVIDER-2.md:76) recreates two commits without the original commit messages. The picker obtains named tests from [proof entries](/src/forge/fasttest.py:842), which read the worker’s [commit message](/src/forge/review.py:771). The laptop’s later proof check cannot make a test run after the box omitted it.
    Not done: item 5 requires the laptop run’s result.
    Gain 3, Work 2, Harm 3
   Disposition: cut - the laptop sends `proof_tests` and the branch name in the recipe, and the box repo uses a branch named like the laptop's; proved in `test_2`.

11. Blocking: A repo whose default branch is not `main` cannot use the reconstructed checkout.
    Raise: Functional
    Case: normal use - a repo’s default branch is `master`.
    [SHIP](/plans/FORGE-PROVIDER-2.md:76) creates `refs/remotes/origin/<default>` but does not set `origin/HEAD`. Forge’s [default-branch lookup](/src/forge/repo.py:442) then falls back to `main`, and [forge test](/src/forge/fasttest.py:359) refuses the missing `origin/main`.
    Not done: item 5 requires a box run to return the test result.
    Gain 4, Work 1, Harm 3
   Disposition: cut - the box sets `origin/HEAD` as well as `origin/<default>`; proved in `test_2` on a `master` repo.

12. Blocking: The recipe does not pin the effective test base.
    Raise: Plan gap
    Case: normal use - a work branch is behind the default branch.
    [ROUTE](/plans/FORGE-PROVIDER-2.md:64) names a “base commit,” while [SHIP](/plans/FORGE-PROVIDER-2.md:74) diffs it directly. The laptop’s [test command](/src/forge/review.py:374) uses the merge base. Using the default branch’s tip instead changes the reconstructed diff and test selection; the planned comparison does not cover a diverged branch.
    Gain 3, Work 2, Harm 3
   Disposition: cut - the recipe carries `merge_base`, the id `review.close_test` computes after the merge handling, and the diff uses it; proved in `test_2` on a branch behind the default branch.

13. Blocking: The first box test takes all four test slots.
    Raise: Not done
    Case: normal use - two tests are reserved on one new box.
    [ROUTE](/plans/FORGE-PROVIDER-2.md:67) makes four slots available and assumes `worker_env` supplies a two-processor cap. The box starts `forge test` directly, and [machine.join](/src/forge/machine.py:309) allocates all available slots when that environment value is absent. The second test waits.
    Not done: item 4 requires two runs to fit on a box.
    Gain 4, Work 1, Harm 3
   Disposition: cut - in a box a run's own allocation is at most 2 processors, so two runs both start; proved in `test_1`.

14. Blocking: A fresh box cannot run Forge’s TypeScript starter tests.
    Raise: Functional
    Case: normal use - a generated TypeScript app sends a test to a fresh box.
    [GUEST](/plans/FORGE-PROVIDER-2.md:90) installs Ubuntu 24.04’s `nodejs`, which is [Node 18](https://packages.ubuntu.com/noble/nodejs). The starter requires [Node 24](/src/forge/templates/starter/package.json:5), and its [test script](/src/forge/templates/starter/scripts/test.mjs:3) imports `globSync`, added in [Node 22](https://nodejs.org/api/fs.html#fsglobsyncpattern-options). The run is reported as a test failure rather than preparation failure.
    Gain 4, Work 2, Harm 3
   Disposition: cut - the box installs Node at the repo's `NodeMajor` from nodejs.org with a checksum, and `ready` needs the right major; proved in `test_4` and `test_3`.

15. Blocking: A lost result after a failing test causes the test to run again.
    Raise: Not done
    Case: normal use - a test fails, then its result upload fails.
    [RUN](/plans/FORGE-PROVIDER-2.md:97) treats a failed command with no uploaded result as a reason to rerun on the laptop. That state cannot distinguish a preparation failure from a test failure followed by an upload failure.
    Not done: item 5 says a failing test never sends the run back to the laptop.
    Gain 4, Work 2, Harm 3
   Disposition: cut - the box prints a `FORGE_RESULT` line before it uploads, and a run with that line is returned as the tests' result and never rerun; proved in `test_5`.

16. Blocking: The no-place fallback cannot meet the plan’s own confirmation rule.
    Raise: Plan gap
    Case: normal use - all box places are occupied.
    [RUN](/plans/FORGE-PROVIDER-2.md:97) requires a terminal command status or an ended instance before fallback. A `none` claim has neither a command nor an instance to check, although [item 5](/plans/FORGE-PROVIDER-2.md:36) requires an immediate laptop run.
    Gain 4, Work 1, Harm 3
   Disposition: cut - a `none` or `old` answer, a failed claim and a box that was never ready start nothing, so they fall back at once; only a sent command needs a confirmed end; proved in `test_5`.

17. Blocking: The specified setup policy omits authorization for the command document.
    Raise: Test
    Case: normal use - a developer uses the shipped least-privilege policy.
    [SETUP](/plans/FORGE-PROVIDER-2.md:83) specifies `ssm:SendCommand` for tagged instances, but the [AWS policy requirements](https://docs.aws.amazon.com/systems-manager/latest/userguide/run-command-setting-up.html) also require authorization for the Systems Manager document. The planned fake does not prove that the shipped policy can send `AWS-RunShellScript`, so every real box run can be refused.
    Not done: item 5 requires a working box test run.
    Gain 4, Work 2, Harm 3
   Disposition: cut - `ssm:SendCommand` is allowed on both the `AWS-RunShellScript` document and the tagged instances, and story 1's policy simulation checks each action; proved in `test_3`.

18. Blocking: SETUP must prove laptop fallback before any task owns test routing.
    Raise: Plan gap
    Case: normal use - SETUP finishes and runs its required test before ROUTE starts.
    [SETUP’s test](/plans/FORGE-PROVIDER-2.md:84) must show an old stack sends the test to the laptop, but [ROUTE](/plans/FORGE-PROVIDER-2.md:117) owns the first hook in `review.test_run` and waits for SETUP. The current [test-run path](/src/forge/review.py:404) has no AWS routing to exercise.
    Gain 3, Work 1, Harm 3
   Disposition: cut - SETUP's test now checks the old-stack line through `status` and the update to version 2; the stay-on-the-laptop case moved to ROUTE's `test_1`, which owns the hook.

Not checked: a live AWS run. I skipped `forge next` because it can change repository files.

## Round 2

19. Blocking: A fork’s code can pass the checkout check and read approved test files.
    Raise: Security  
    Case: normal use - a maintainer checks out a public fork’s pull request in the upstream clone and runs its tests.  
    [SHIP](/plans/FORGE-PROVIDER-2.md:74) checks only the `origin` repository ID. The upstream clone can have that ID while its checked-out branch contains fork code. The box then gives that code the approved files and internet access, contrary to the assumption that nobody outside the repo can reach a box. [GitHub CLI supports checking out pull requests locally.](https://cli.github.com/manual/gh_pr_checkout)  
    Gain 4, Work 3, Harm 4
   Disposition: keep - Owner accepted; the 7 open notes (#19-25) become must-fix lines in the covered Done-when details

20. Blocking: A stale default-branch ref can send work to AWS after boxes are turned off.
    Raise: Security  
    Case: normal use - a teammate has not fetched since `aws_tests = false` merged.  
    [ROUTE](/plans/FORGE-PROVIDER-2.md:62) reads the locally stored default ref without a network check. It can therefore see the old `true` value and upload the teammate’s working tree while the stack still exists.  
    Not done: item 1 requires the default branch’s setting to control routing.  
    Gain 4, Work 3, Harm 4
   Disposition: keep - Owner accepted; the 7 open notes (#19-25) become must-fix lines in the covered Done-when details

21. Blocking: An approved test file can remain in Docker’s build cache after the run ends.
    Raise: Security  
    Case: normal use - a starter app builds its Docker image while an approved ignored fixture is in the working tree.  
    The starter’s [Dockerfile](/src/forge/templates/starter/Dockerfile:4) copies the tree into a build stage. An ignored fixture need not match the starter’s [Docker exclusions](/src/forge/templates/skeleton/.dockerignore:1). [SHIP](/plans/FORGE-PROVIDER-2.md:77) deletes the run folder, but Docker’s [build cache is separate](https://docs.docker.com/reference/cli/docker/builder/prune/). The file can remain on the box after the run, even without a concurrent run.  
    Not done: item 2 promises deletion of the approved files when the run ends.  
    Gain 4, Work 3, Harm 4
   Disposition: keep - Owner accepted; the 7 open notes (#19-25) become must-fix lines in the covered Done-when details

22. Blocking: A repo without Node can never make its box ready.
    Raise: Functional  
    Case: normal use - a Python or Go repo sends a test to a new box.  
    [SETUP](/plans/FORGE-PROVIDER-2.md:83) sets `NodeMajor` to zero for a repo without Node. [GUEST](/plans/FORGE-PROVIDER-2.md:91) installs no Node in that case but still requires `node` to run with that major before declaring the box ready. Forge supports [Python and Go repos](/src/forge/init.py:72).  
    Not done: item 4 requires a usable box for these runs.  
    Gain 5, Work 2, Harm 3
   Disposition: keep - Owner accepted; the 7 open notes (#19-25) become must-fix lines in the covered Done-when details

23. Blocking: Forge is installed for root but invoked as a different user.
    Raise: Functional  
    Case: normal use - a fresh box starts its first test.  
    [GUEST](/plans/FORGE-PROVIDER-2.md:91) installs Forge as root using [the existing install command](/src/forge/sync.py:149). By default, `uv tool install` places the tool under that user’s home; [SHIP](/plans/FORGE-PROVIDER-2.md:77) then invokes it as a new run user. The root-only readiness check can pass while that user cannot run Forge. [uv storage locations](https://docs.astral.sh/uv/reference/storage/)  
    Not done: item 5 requires the box to run and return the tests.  
    Gain 5, Work 2, Harm 3
   Disposition: keep - Owner accepted; the 7 open notes (#19-25) become must-fix lines in the covered Done-when details

24. Blocking: The shipped AWS policy cannot perform the new secret-version update.
    Raise: Functional  
    Case: normal use - a developer uses the documented least-privilege permission set and runs `forge lanes --aws files`.  
    [SHIP](/plans/FORGE-PROVIDER-2.md:76) requires `UpdateSecretVersionStage` after each write, but [SETUP’s policy](/plans/FORGE-PROVIDER-2.md:84) grants only `PutSecretValue` for the test-files secret. AWS requires [a separate permission](https://docs.aws.amazon.com/secretsmanager/latest/apireference/API_UpdateSecretVersionStage.html), so the command fails after writing the secret.  
    Not done: item 2 requires approved files to be managed through `files`.  
    Gain 5, Work 2, Harm 3
   Disposition: keep - Owner accepted; the 7 open notes (#19-25) become must-fix lines in the covered Done-when details

25. Blocking: The box is not given the Node version it must install.
    Raise: Plan gap  
    Case: normal use - a Node repo starts a new box.  
    [SETUP](/plans/FORGE-PROVIDER-2.md:83) stores `NodeMajor` as a stack parameter, and [GUEST](/plans/FORGE-PROVIDER-2.md:91) needs it before readiness. The inputs [PLACES passes to the guest](/plans/FORGE-PROVIDER-2.md:89) do not include it, and no other handoff is specified. The separate fake tests can pass without proving that handoff.  
    Gain 5, Work 2, Harm 3
   Disposition: keep - Owner accepted; the 7 open notes (#19-25) become must-fix lines in the covered Done-when details

26. Advisory: The required untracked-file comparison cannot pass as written.
    Raise: Test  
    [SHIP’s test](/plans/FORGE-PROVIDER-2.md:79) requires an untracked test to be committed as an addition in the synthetic box repo and also requires its `git diff --name-status` to equal the laptop’s. The laptop’s `git diff` omits untracked files; Forge’s [picker lists them separately](/src/forge/fasttest.py:395).  
    Gain 3, Work 3, Harm 3
   Disposition: keep - below the bar (follow-up)

27. Advisory: An approved file ignored by local Git settings can make a box close fail.
    Raise: Functional  
    [SHIP](/plans/FORGE-PROVIDER-2.md:76) accepts files ignored by `--exclude-standard`, including a developer’s global ignore rules. The reconstructed repo and new run user do not receive those rules, so such a file can appear untracked after the secret is written. The existing [close dirty check](/src/forge/review.py:443) then refuses it, although the laptop checkout is clean.  
    Gain 3, Work 3, Harm 3
   Disposition: keep - below the bar (follow-up)

28. Advisory: A Node major does not preserve an exact version selected by the repo.
    Raise: Functional  
    [SETUP](/plans/FORGE-PROVIDER-2.md:83) retains only the major version, while [the generated CI](/src/forge/prcheck.py:283) can use an exact `.nvmrc` or `.node-version`. Two repos requiring different releases within the same major become indistinguishable, so the box can run a different runtime and give a different result.  
    Gain 3, Work 3, Harm 3
   Disposition: keep - below the bar (follow-up)

29. Advisory: The planned guide omits a step that turn-off now requires.
    Raise: Not done  
    [The turn-off rule](/plans/FORGE-PROVIDER-2.md:104) refuses while `test_runner = "forge-aws"` remains on the default branch. The [guide instructions](/plans/FORGE-PROVIDER-2.md:105) repeat the old order without removing it, so a repo using both features reaches that refusal.  
    Gain 2, Work 1, Harm 1
   Disposition: keep - below the bar (live with)

30. Advisory: The planned secret read is not proven against the new stage restriction.
    Raise: Test  
    [SETUP](/plans/FORGE-PROVIDER-2.md:83) restricts reads using `secretsmanager:VersionStage`, but [SHIP](/plans/FORGE-PROVIDER-2.md:77) does not specify sending `AWSCURRENT` in the read request. AWS has documented a [denied implicit-stage request](https://github.com/aws/aws-cli/issues/5031); the planned tests check the policy and fake read separately. A live AWS run was not checked.  
    Gain 3, Work 3, Harm 3
   Disposition: keep - below the bar (follow-up)

## Round 3

31. Blocking: The `forge-owner` tagging and `ssm:SendCommand` isolation rule breaks box runs across `SETUP`, `PLACES`, and `RUN`.
   Raise: Security
   Case: normal use - a developer runs a box test under the shipped policy, or two developers share a repo's AWS boxes.
   [FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L91) places the `forge-owner` requirement only in Done-when 3 (`SETUP`), while [FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L58), [task.py](file:///src/forge/task.py#L218), and [brief.md](file:///src/forge/templates/brief.md#L250) give each builder only its covered Done-when details: neither `PLACES` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L92-L102)) nor `RUN` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L103-L108)) mentions `forge-owner` or `aws:userid`, and `SETUP` runs before `PLACES` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L124-L125)). Direct `aws lambda invoke` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L94)) does not expose the IAM caller's `aws:userid` in Lambda's `event` or `context`, and `claim` does not pass `UserId` from `sts get-caller-identity`. In addition, `fits` and `claim` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L93-L94)) place runs onto any box with free capacity without checking `forge-owner`, so a second developer is placed onto the first developer's box and rejected by IAM on `ssm:SendCommand`.
   Not done: items 3, 4, and 5 require working, owner-isolated box command execution under the shipped policy.
   Gain 5, Work 2, Harm 4
   Disposition: cut - Done-when 4 (PLACES) and 5 (RUN) now have must-fix lines: `claim` carries the caller's `UserId` from `sts get-caller-identity` as `owner`, the box is tagged `forge-owner=<owner>` at launch, `fits` places a claim only on a slot with the same owner, and Done-when 3's line names that source; proved in `test_4` and `test_5`.

32. Blocking: Not fixed 24: The shipped AWS policy still omits the Secrets Manager permissions needed to find `AWSPREVIOUS` and to delete the test-files secret.
   Raise: Security
   Case: normal use - a developer uses `forge-setup-policy.json` to remove a de-approved file with `forge lanes --box files` or to turn boxes off with `forge lanes --box off`.
   [FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L87) and [FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L90) grant only `secretsmanager:PutSecretValue` and `secretsmanager:UpdateSecretVersionStage` on `forge-tests-files-<RepoId>` ("and no more"). `SHIP` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L77)) runs `put-secret-value` and then `update-secret-version-stage --remove-from-version-id` to clear `AWSPREVIOUS`; AWS `PutSecretValue` returns only the new `AWSCURRENT` `VersionId`, so discovering the `AWSPREVIOUS` `VersionId` requires `secretsmanager:DescribeSecret` or `secretsmanager:ListSecretVersionIds`. `SHOW` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L112)) also runs `delete-secret --force-delete-without-recovery` on the test-files secret, which requires `secretsmanager:DeleteSecret` on it.
   Not done: item 2 requires `forge lanes --box files` to remove de-approved secret versions, and item 6 requires `forge lanes --box off` to delete the test-files secret.
   Gain 4, Work 1, Harm 4
   Disposition: cut - Done-when 3's must-fix line now grants `DescribeSecret` and `DeleteSecret` on the test-files secret beside `UpdateSecretVersionStage`, and Done-when 2 says `files` reads the `AWSPREVIOUS` id with `describe-secret`; proved in `test_3` and `test_2`.

33. Blocking: `GUEST`'s boot-time IMDS firewall rule cannot match `run_box.sh`'s dynamically created `forge-run-*` users, leaving box credentials exposed.
   Raise: Security
   Case: normal use - two test runs share a box, or a test queries `169.254.169.254`.
   [FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L86) and Round 1 Note 1 ([FORGE-PROVIDER-2.read.md](file:///plans/FORGE-PROVIDER-2.read.md#L36-L42)) rely on the IMDS block to stop run users from reading `TestMachineRole` credentials (which can access all `runs/*/in/*`, `runs/*/out/*`, and the test-files secret). `GUEST` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L96)) runs at boot and specifies `iptables -m owner --uid-owner` for "the `forge-run-*` users that `run_box.sh` makes", but `SHIP` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L78)) creates and deletes `forge-run-<n>` per run. Those users do not exist at boot, `GUEST` and `SHIP` run in parallel ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L127-L128)) with neither a shared UID range nor `! --uid-owner 0` pinned, and `SHIP`'s `test_2` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L80)) must prove IMDS refusal without waiting for `GUEST`.
   Not done: item 2's isolation of each run's upload and approved files on a shared box.
   Gain 4, Work 1, Harm 4
   Disposition: cut - Done-when 4's GUEST bullet now rejects `169.254.169.254` for every user except root (`! --uid-owner 0`) and in `DOCKER-USER`, so users made later are covered; `test_4` proves the rule and `test_2` no longer claims it.

34. Advisory: `forge lanes --box off` cannot reach its recovery path when `boxes` is already `"off"`.
   Raise: Plan gap
   `SETUP` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L85)) dispatches `--box` choices to `aws.boxes` only when `boxes = "aws"`, leaving `box.json` for SSH only. In [box.py](file:///src/forge/box.py#L41-L54), when `boxes = "off"` and no `box.json` exists, `--box off` prints that nothing is set up and exits `0`, so the recovery step for missing `boxes` in `SHOW` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L112)) is unreachable and AWS resources stay alive.
   Gain 3, Work 1, Harm 2
   Disposition: cut - Done-when 3's dispatch bullet hands `off` to `aws.boxes` when `boxes` is unset or `"off"` but `.git/forge/aws-stack.json` exists.

35. Advisory: Inside a box, `review.test_run` still runs its pre-run proof check on the synthetic two-commit repo and fails `forge close` runs before tests start.
   Raise: Functional
   `RUN` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L104)) tells `test_run` to stop after the attempt loop when `FORGE_IN_BOX=1`, leaving the pre-run `proof.check(..., ran=False)` at [review.py](file:///src/forge/review.py#L424-L427) active. Because `run_box.sh` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L78)) builds two synthetic commits without the branch's `Proof list:` commit message, `proof.check` returns exit `1` before the attempt loop on local-test repos, and `run_box.sh` reports it as a test failure rather than running the tests.
   Gain 3, Work 1, Harm 2
   Disposition: cut - Done-when 5's run flow now skips the pre-run proof check in a box too.

36. Advisory: `Must fix (cold read note 20)` adds a network `git fetch` to every `forge test` even when `boxes = "off"`.
   Raise: Scale
   [FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L73) runs `git fetch --quiet origin <default branch>` before reading the default branch's settings, contradicting `aws.trusted(top)`'s `no network call` rule ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L62)) and hitting the network (or printing a fetch-failure line on offline/no-network checkouts) on every normal `forge test` even when `boxes` is `"off"`. Reading the local default ref first and fetching only when it says `boxes = "aws"` prevents both the stale-ref leak and the unconditional network cost.
   Trap: no network in CI: item 1.
   Gain 3, Work 1, Harm 2
   Disposition: cut - Done-when 1's must-fix line now fetches only when the local default ref says `boxes = "aws"`; `test_1` proves no fetch with `boxes = "off"`.

37. Advisory: `forge stop` polls AWS for up to 2 minutes before removing the box entry, holding the queue lock and letting the live `box_run.run` fall back to the laptop on `Cancelled`.
   Raise: Functional
   `SHOW` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L111)) calls `box_run.cancel(entry)` (up to 2 minutes of polling) before removing the row in [machine.py](file:///src/forge/machine.py#L647-L683). Doing so inside `_queue()` locks `agent-runs.json` machine-wide (exceeding the pane's 20 s timeout in [register.ts](file:///src/forge/mod/hooks/register.ts#L322)), and while `cancel` polls, the live local `box_run.run` can see `Cancelled` ([FORGE-PROVIDER-2.md](file:///plans/FORGE-PROVIDER-2.md#L106)) and restart the stopped tests on the laptop; [machine.py](file:///src/forge/machine.py#L678) also skips killing the local process unless `join_remote` sets `started_at`.
   Gain 3, Work 1, Harm 2
   Disposition: cut - Done-when 6's stop bullet now ends the local process and removes the row first, then cancels outside the queue lock.
