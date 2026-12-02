---
reader: codex (its own default model)
read_at: 2026-12-01T12:12:13.892471+00:00
seconds: 413.325
read_hash: e26f58059415ce541509a5ebac14faf076106b27
round: 10
passed: yes
doc_seen: e26f58059415ce541509a5ebac14faf076106b27
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 896bdc1409960890895c6df576e05db690ca0762
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a1d08a-3b0f-7ba3-8056-a21706cc3701
session:
loop_choice:
loop_reason:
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

1. Blocking: Data loss: the documented retry deletes a Docker box.
   Raise: Data loss
   Case: normal use - After signing in, a developer follows the printed `forge lanes --box setup` next step, or the printed `--copy` command. Neither includes `--docker`, so the rule in [the plan](/plans/FORGE-PROVIDER-1.md:81) deletes the existing Docker box, including its sign-ins and approved files. The setup test retries only the light box.
   Gain 5, Work 2, Harm 4
   Disposition: cut - `--docker` now counts only when setup makes the kept box; the record keeps the type, a later setup without `--docker` uses it, and a differing `--docker` refuses and names `forge lanes --box off`; setup never deletes a kept box (Shared "Machine type", `test_2`).

2. Blocking: Data loss: committed work is deleted when both pushes fail.
   Raise: Data loss
   Case: normal use - GitHub becomes unreachable or the box’s GitHub credential expires after a builder commits. [The plan](/plans/FORGE-PROVIDER-1.md:122) tries a second push to the same remote, then deletes the copy when the run ends. If both pushes fail, the commits never reach the laptop.
   Gain 5, Work 3, Harm 4
   Disposition: defer - build rounds moved to the second story (Notes, Out of scope); this story's copies push nothing.

3. Blocking: Data loss: a stopped or failed copy can keep pushing.
   Raise: Data loss
   Case: normal use - A provider outage prevents both polling and deletion of a running copy. [The plan](/plans/FORGE-PROVIDER-1.md:114) makes deletion best effort and returns to the laptop; its stop rule also frees the row after a failed delete. The remote builder can still push after the laptop starts another round, contrary to the promise at line 22.
   Gain 5, Work 3, Harm 4
   Disposition: defer - build rounds moved to the second story (Notes, Out of scope); a test copy only fetches, so a copy that agent37 failed to delete can cost money but cannot change the branch (item 1).

4. Blocking: Not done: the sign-in terminal opens as the wrong user.
   Raise: Not done
   Case: normal use - A developer follows the setup command in [the plan](/plans/FORGE-PROVIDER-1.md:135). Agent37’s [SSH instructions](https://www.agent37.com/docs/agents-api/ssh.md) say the default login is `root`, while its [base image](https://raw.githubusercontent.com/agent37-platform/templates/main/images/b2b/base/Dockerfile) runs commands as `node`. The tools and sign-ins therefore live in different home directories from those checked by Forge.
   Gain 5, Work 2, Harm 3
   Disposition: cut - the terminal and SSH are gone: Forge starts GitHub's own code-and-link sign-in (`gh auth login --web`) with exec, as the same user that runs every box command, and prints only the code and the link (item 2 step 4).

5. Blocking: Not done: first-time terminal access needs an unplanned setup step.
   Raise: Not done
   Case: normal use - A developer has not registered an SSH key with agent37. Its [SSH instructions](https://www.agent37.com/docs/agents-api/ssh.md) require registration before connecting; the documented setup also saves the provider key to a local file. [The plan](/plans/FORGE-PROVIDER-1.md:135) gives neither that prerequisite nor a path consistent with its shell-only key rule. The fake test writes sign-in markers and does not exercise terminal access.
   Gain 4, Work 2, Harm 3
   Disposition: cut - no SSH key, no `npx agent37 ssh setup` and no key file: the sign-in is GitHub's device sign-in started by exec, and the fake exercises it through a stub `gh` that prints the code and waits for approval (item 2, `test_2`).

6. Blocking: Not done: the install command is lost on the first sign-in retry.
   Raise: Not done
   Case: normal use - Setup starts with `--install`, then stops for the developer to sign in. The printed retry omits `--install`, and [the setup steps](/plans/FORGE-PROVIDER-1.md:135) run that command only when it is given. The box can be marked ready without the packages its tests need; the planned setup test has no install-command case.
   Gain 4, Work 2, Harm 3
   Disposition: cut - `--install` is stored in the record on first use and reused by every later setup and by copies; `test_2` checks a second setup with no options reruns it.

7. Blocking: Not done: a model key can incorrectly pass the GitHub sign-in check.
   Raise: Not done
   Case: normal use - A developer sets an Anthropic or OpenAI key but has not signed in to GitHub. [The plan](/plans/FORGE-PROVIDER-1.md:135) says each sign-in check passes when either model key is present, including `gh auth status`. A model key cannot authorize the planned clone or push.
   Gain 4, Work 1, Harm 3
   Disposition: cut - model keys are out of this story; the check is GitHub's own: `gh auth status --hostname github.com` and `git ls-remote` of this repo's https URL must both pass (item 2 step 4).

8. Blocking: Not done: `--copy` accepts files that Git does not ignore.
   Raise: Not done
   Case: normal use - A developer approves an untracked configuration file that is not ignored. The checks in [the plan](/plans/FORGE-PROVIDER-1.md:138) reject tracked files but do not require the file to be ignored, so uncommitted content is sent to the provider despite item 3.
   Gain 3, Work 2, Harm 3
   Disposition: cut - `--copy` now requires `git check-ignore -q -- <file>` to pass, so tracked files and untracked files that git does not ignore are refused with one message; `test_2` checks both.

9. Blocking: Not done: some test commands contain laptop-only paths.
   Raise: Not done
   Case: normal use - A Python repo has no `fast_test`, or close selects tests without one. [Current test selection](/src/forge/review.py:363) constructs a command containing the laptop’s Python executable and Forge installation path. [The plan](/plans/FORGE-PROVIDER-1.md:113) sends that command unchanged to Linux, where those paths do not exist. The fake runs on the laptop and can still see them.
   Gain 4, Work 2, Harm 3
   Disposition: cut - a test command that holds this Forge's install folder (the laptop picker command that `close_test` builds without `fast_test`) stays on the laptop with its own reason line; `test_4` has the case.

10. Blocking: Not done: a detached checkout can report a passing run without the task’s tests.
    Raise: Not done
    Case: normal use - A Python task has a broad changed-test selection and names its tests in the task table. [The plan](/plans/FORGE-PROVIDER-1.md:113) checks out tests detached; [the picker](/src/forge/fasttest.py:725) then cannot identify the task and can return success without running its named tests.
    Gain 4, Work 2, Harm 3
    Disposition: cut - the copy checks out `-B <the laptop's current branch> FETCH_HEAD`, so `branch_item` finds the task as on the laptop; a checkout not on a branch stays on the laptop; `test_1` checks the copy's branch.

11. Blocking: Not done: a fresh box does not populate Git submodules.
    Raise: Not done
    Case: normal use - A repository’s committed application or tests include a Git submodule. [The planned clone and fetch](/plans/FORGE-PROVIDER-1.md:136) do not initialize it, so the box lacks files present in the laptop checkout. Forge already handles repositories with submodules in [its tests](/tests/test_doctor_fix.py:326).
    Gain 3, Work 2, Harm 3
    Disposition: cut - a repo with `.gitmodules` stays on the laptop with its reason line; submodules in boxes are a follow-up story; `test_4` has the case.

12. Blocking: Not done: a failed box test does not rejoin the laptop queue.
    Raise: Not done
    Case: normal use - A copy fails after its test starts. [The fallback rule](/plans/FORGE-PROVIDER-1.md:86) removes `admitted` but leaves `started_at`; [the current queue](/src/forge/machine.py:165) treats either field as admission. The test can start while the laptop is full, with the copy’s allocation still counted.
    Gain 4, Work 2, Harm 3
    Disposition: cut - `back_to_laptop` now clears `box`, `box_copy`, sets `admitted` False, `started_at` None and `processes` 0, then waits; `test_4` checks the row waits behind the held entry with `started_at` null.

13. Blocking: Not done: direct pytest-picker runs stay in the laptop queue.
    Raise: Not done
    Case: normal use - A developer runs the documented `forge test --pytest <base>` while the test lane is full. [The plan](/plans/FORGE-PROVIDER-1.md:111) explicitly leaves [that command’s own queue entry](/src/forge/fasttest.py:341) unchanged, so it does not go to a box.
    Gain 3, Work 2, Harm 3
    Disposition: cut - Done-when 1 and What changes now name test runs that a builder or close starts; a direct `forge test --pytest <base>` stays on the laptop by design, and the guide says so.

14. Blocking: Not done: a test backlog is missed when deciding where a build runs.
    Raise: Not done
    Case: normal use - Enough tests are waiting that Forge pauses new builds, while an agent place is otherwise free. [The proposed stand-in](/plans/FORGE-PROVIDER-1.md:84) lacks the backlog field that [the current queue](/src/forge/machine.py:609) assigns to real entries. Forge decides the build would not wait, then queues it on the laptop.
    Gain 3, Work 2, Harm 3
    Disposition: defer - build rounds moved to the second story (Notes, Out of scope); this story calls `machine.full` only for test runs.

15. Blocking: Not done: changed dependency manifests can leave stale packages in the box.
    Raise: Not done
    Case: normal use - A Python project installs dependencies from `pyproject.toml` without a lock file, and a task changes those dependencies. [The planned reinstall check](/plans/FORGE-PROVIDER-1.md:89) checks only lock and requirements files, although [the current picker](/src/forge/fasttest.py:368) recognizes `pyproject.toml` as a shared test input. The box can test with old dependencies.
    Gain 3, Work 2, Harm 3
    Disposition: cut - the dependency list now uses the shared test inputs that `fasttest.related` names, including `pyproject.toml`, plus `package.json`, `pnpm-lock.yaml` and `yarn.lock`; with an install command the copy reinstalls, without one the run stays on the laptop with a reason that names the fix; `test_1` and `test_4` have the cases.

16. Blocking: Not done: a question from the commit reminder is lost.
    Raise: Not done
    Case: normal use - A builder leaves changes uncommitted and asks a question during the follow-up commit reminder. [The planned box route](/plans/FORGE-PROVIDER-1.md:117) returns only `final`, while [the existing worker](/src/forge/worker.py:418) checks both the first answer and the reminder’s answer for questions. The planned reminder test only commits the file.
    Gain 3, Work 2, Harm 3
    Disposition: defer - build rounds and the commit reminder moved to the second story (Notes, Out of scope).

17. Blocking: Plan gap: the first part requires a test run that a later part implements.
    Raise: Plan gap
    Case: normal use - KEEP runs its assigned contract test before it can finish. [That test](/plans/FORGE-PROVIDER-1.md:153) requires a box test run, but TESTS owns that route and waits for KEEP. [The current test runner](/src/forge/review.py:416) has no box route.
    Gain 4, Work 1, Harm 2
    Disposition: cut - KEEP's tests and its part of the contract case use only setup, copy and off; TESTS adds the fork and test-run calls to the contract case after KEEP.

18. Blocking: Plan gap: the shared copy runner has no pinned interface.
    Raise: Plan gap
    Case: normal use - KEEP builds the runner used by setup, TESTS and BUILD. [The task order](/plans/FORGE-PROVIDER-1.md:183) names the shared runner but gives it no function name or inputs and outputs, although the later parts depend on it.
    Gain 4, Work 1, Harm 2
    Disposition: cut - Shared "The interface between the two parts" pins `ProviderError`, `PROVIDERS`, `provider`, `record`, `run_script`, `drop` and the `box_agent37` functions with exact signatures; KEEP commits them and `test_2` crosses both sides.

19. Blocking: Gate: the box integrations have no pinned CLI versions.
    Raise: Gate
    Case: normal use - Two developers set up boxes at different times. [The plan](/plans/FORGE-PROVIDER-1.md:134) installs the model CLIs without naming versions, then depends on their flags and output. [The current Codex integration](/src/forge/codex.py:34) pins its version; this plan leaves the new boundary without that required contract.
    Gain 4, Work 2, Harm 3
    Disposition: cut - `box.TOOLS` pins GitHub CLI 2.103.3 and uv 0.13.7 with exact download URLs, Forge installs at the repo pin, setup reinstalls on a pin change, and the contract case checks the install script names the pins; the model CLIs are out of this story.

20. Blocking: Gate: `Design: none` covers a new setup and turn-off flow.
    Raise: Gate
    Case: normal use - A developer enables boxes, signs in, approves files one by one, and later deletes the boxes. [The plan](/plans/FORGE-PROVIDER-1.md:38) marks design as none even though KEEP changes that flow; [the current command](/src/forge/machine.py:25) only displays lanes.
    Gain 4, Work 2, Harm 3
    Disposition: keep factually wrong: no screen, page or app shell is added; setup and turn-off are terminal lines whose exact words the builders' section pins, and the machine view gains only the words "in a box"; the plan's Design line now states this reason.

## Round 2

21. Blocking: Security: turn-off can report deletion while sign-ins remain at the provider.
    Raise: Security  
    Case: normal use - agent37 rejects a delete while the developer turns boxes off. [The plan](/plans/FORGE-PROVIDER-1.md:83) makes `drop` return an error string, but [turn-off](/plans/FORGE-PROVIDER-1.md:152) has no failure branch: it removes the record and says the boxes were deleted. The surviving box can retain the GitHub sign-in and approved files, and a second turn-off finds no record.  
    Gain 5, Work 2, Harm 4
    Disposition: cut - turn-off counts a box as deleted only when agent37 confirms it (`200` with `deleted: true`, or `404`); on any failure it keeps the record, names each box left, says its GitHub sign-in and copied files are still at agent37, and exits 1 with `Next: forge lanes --box off`; `test_5` has the failure case.

22. Blocking: Not done: first-time setup cannot pass the private-repository check.
    Raise: Not done  
    Case: normal use - A developer approves GitHub sign-in for a private repository. [Setup](/plans/FORGE-PROVIDER-1.md:127) requires `git ls-remote` to succeed before it runs `gh auth setup-git`. The [pinned GitHub CLI](https://raw.githubusercontent.com/cli/cli/v2.103.3/pkg/cmd/auth/shared/login_flow.go) does not configure Git’s credential helper during this noninteractive login, so Git cannot use the new sign-in. The fake maps the URL to an unauthenticated local repository and misses the failure.  
    Gain 5, Work 2, Harm 3
    Disposition: cut - the sign-in steps now run `gh auth status`, then `gh auth setup-git --hostname github.com`, then `git ls-remote` of the https URL, and repeat all three after the device sign-in; the fake's unauthenticated ls-remote fails until the stub `setup-git` runs after an approved sign-in, so `test_2` fails on the wrong order.

23. Blocking: Not done: setup can record a package version it has not installed.
    Raise: Not done  
    Case: normal use - The default branch updates its dependencies, then a developer reruns setup after a Forge upgrade. [Setup](/plans/FORGE-PROVIDER-1.md:128) fetches the new default branch without checking it out, runs the install command against the old checkout, and records the new default-branch commit as the installed baseline. [The changed-package check](/plans/FORGE-PROVIDER-1.md:90) then skips installation for tasks based on that new commit. Their tests can pass using old dependencies.  
    Gain 5, Work 2, Harm 3
    Disposition: cut - setup now checks out the fetched `origin/<default branch>` commit detached, runs the install there, and records that commit as `head` only after the install passes; `test_2` moves the default branch and checks the checkout comes before the install and `head` is the new commit.

24. Advisory: Not done: one read truncates results from a realistic large test run.
    Raise: Not done  
    Case: normal use - A close runs roughly 4,000 tests. [The results hook](/src/forge/fasttest.py:552) writes each passing test name twice; this repo’s [.test_durations](/.test_durations:1) contains 3,962 names totaling about 471 KB. [The plan](/plans/FORGE-PROVIDER-1.md:117) reads the resulting file with one `cat`, but [agent37 cuts the middle of output over 512 KB](https://www.agent37.com/docs/agents-api/exec.md). Test results and the invocation record used for retries can be lost.  
    Gain 4, Work 2, Harm 3
    Disposition: cut - results and logs are read in parts of at most 400 KB through `box.read_file` until a short part, under agent37's 512 KB cap; the fake cuts output at 512 KB and `test_1` moves a 1.2 MB results file whole.

25. Advisory: Not done: a retry can use file paths from the other machine.
    Raise: Not done  
    Case: normal use - A box test fails, and a laptop place becomes free before close retries it. [The results hook](/src/forge/fasttest.py:552) records failed files as absolute box paths; [the retry](/src/forge/fasttest.py:503) uses those paths unchanged. The amended [second admission](/plans/FORGE-PROVIDER-1.md:114) can select the laptop, where those paths do not exist. The same problem occurs in the other direction.  
    Gain 3, Work 2, Harm 3
    Disposition: cut - results going to the laptop map the box checkout prefix to the laptop checkout, and a retry's results going to a box map it back, so each machine gets its own paths; `test_1` checks the laptop file names only laptop paths.

26. Advisory: Unproven: item 2: setup can execute commands before a restarted box is ready.
    Raise: Test  
    Case: normal use - A developer copies an approved file into the stopped kept box. [The plan](/plans/FORGE-PROVIDER-1.md:130) starts it and writes the file, although start can return `202` while the box is still starting. [Agent37’s exec contract](https://www.agent37.com/docs/agents-api/exec.md) rejects commands in that state. No setup rule or test pins waiting for readiness after start.  
    Gain 3, Work 2, Harm 3
    Disposition: cut - `box.ready` waits for `running` and a passing `true` exec after every `create`, `start` and `copy`, including `--copy`; the fake's `start` answers `202` and refuses exec for two seconds in `test_2`.

27. Advisory: Unproven: item 4: a failed code push has no specified laptop fallback.
    Raise: Plan gap  
    Case: normal use - GitHub is unreachable when Forge pushes the temporary code reference. [The plan](/plans/FORGE-PROVIDER-1.md:118) specifies fallback for `ProviderError`, but not for a failed Git command; the existing [Git helper](/src/forge/repo.py:405) raises `CalledProcessError`. The planned failure test covers a provider fork failure, so it can pass without covering this path.  
    Gain 3, Work 2, Harm 3
    Disposition: cut - the code-ref push runs through `repo.run`, and a non-zero exit sends the run back to the laptop with `the code could not reach GitHub: ...`; `test_4` has the case.

28. Advisory: Not done: Forge’s test picker reduces the box’s four-processor allocation.
    Raise: Functional  
    Case: normal use - A repository uses this checkout’s [`fast_test`](/forge.toml:7), which starts `forge test --pytest`. The [box environment](/plans/FORGE-PROVIDER-1.md:117) has no parent lane entry in the copy, so [the picker](/src/forge/fasttest.py:345) joins its own lane and replaces the four-processor setting. On a four-processor box, the existing [allocation rule](/src/forge/machine.py:89) gives it two.  
    Gain 3, Work 2, Harm 2
    Disposition: cut - `machine.test_slots` returns all cores when `FORGE_BOX=1`, as for `GITHUB_ACTIONS`, and the copy sets it, so the picker in the copy uses its 4 processors; `test_1` checks the picker's worker count.

## Round 3

29. Blocking: Data loss: setup can overwrite an approved settings file in the kept box.
    Raise: Data loss  
    Case: normal use - After a developer copies an ignored settings file, the default branch begins tracking a file at the same path. [Setup](/plans/FORGE-PROVIDER-1.md:132) now checks out that branch in the kept box. [Git overwrites ignored files by default](https://git-scm.com/docs/git-checkout), so the saved settings are lost without warning. The laptop file may since have changed or been removed.  
    Gain 5, Work 2, Harm 4
    Disposition: cut - approved files now live in `FILES_DIR` (`$HOME/forge-files`), outside the checkout, so no checkout in the kept box or a copy can overwrite them; a run copies them in only where its commit tracks no file at that path; `--copy` of a file already there refuses unless `--replace` is given; `test_2` covers the tracked-later case and the refusal.

30. Blocking: Security: a replacement kept box can make a surviving copy unfindable.
    Raise: Security  
    Case: normal use - Turning boxes off fails to delete a copy but deletes the kept box. [Turn-off](/plans/FORGE-PROVIDER-1.md:156) retains the old record, but if the developer later enables boxes and runs setup, [setup](/plans/FORGE-PROVIDER-1.md:128) replaces the gone kept box. The record has only one kept-box ID, so later turn-off looks for copies of the new box and misses the old copy with its GitHub sign-in. The failure test only rejects deletion of the kept box.  
    Gain 5, Work 2, Harm 4
    Disposition: cut - names now come from the GitHub owner and repo and the developer's hashed git email, with no box id (`forge-keep-<o>-<r>-<dev>`, `forge-copy-<o>-<r>-<dev>-<entry>`); setup finds the kept box and turn-off finds every box and copy through the provider's list by those names, whatever the record says, and turn-off also deletes leftover code refs under `refs/forge-box/<dev>/`; `test_5` deletes boxes the record does not know.

31. Advisory: Not done: chunked reads can corrupt multilingual test output.
    Raise: Not done  
    Case: normal use - A large test log or results file contains non-English text at a chunk boundary. [The new reader](/plans/FORGE-PROVIDER-1.md:85) cuts by bytes, but each exec response is a string. A UTF-8 character split between responses cannot be reconstructed by concatenating those strings. The [results hook](/src/forge/fasttest.py:552) writes UTF-8 text, while the large-file test can pass with ASCII alone.  
    Gain 3, Work 2, Harm 3
    Disposition: cut - `read_file` now moves 300 KB parts base64-encoded and returns bytes; callers decode the whole text once, so no character is cut; `test_1` puts a non-English character across each part boundary.

32. Advisory: Unproven: item 1: a large retry file may not fit in an exec request.
    Raise: Test  
    Case: normal use - A large failing test run is retried in another box. [The plan](/plans/FORGE-PROVIDER-1.md:121) transfers the previous results into that copy, but pins no transfer method. [Agent37 caps an exec request body at 1 MB](https://www.agent37.com/docs/agents-api/exec.md), so the planned 1.2 MB example cannot be sent in one request. The large-file test only reads results back from a box.  
    Gain 3, Work 2, Harm 3
    Disposition: cut - the retry file reaches the copy through `box.write_file`, base64 parts of 300 KB, each request far under agent37's 1 MB cap; the fake answers `413` above 1 MB, and `test_1`'s close case sends a 1.2 MB retry file to a box.

33. Advisory: Not done: an immediate install retry reuses the failed provider command.
    Raise: Not done  
    Case: normal use - A temporary download failure makes the kept-box tool installation fail, and the developer immediately reruns setup. [Setup](/plans/FORGE-PROVIDER-1.md:130) uses the same `forge-install-<version>` name. [Agent37 retains a command name for five minutes](https://www.agent37.com/docs/agents-api/exec.md), so the retry cannot start a fresh identical command during that time. The fake records these install commands without running them.  
    Gain 3, Work 2, Harm 3
    Disposition: cut - every exec name now ends with a part unique to the attempt (`forge-install-<version>-<unix seconds>`, `forge-sign-in-<unix seconds>`, `forge-run-<lane entry id>`); the fake answers a reused name with another command with `400`, as agent37 documents.

34. Advisory: Plan gap: the two parts do not pin the name of the box checkout.
    Raise: Plan gap  
    Case: normal use - Setup runs in the main checkout and a builder tests from a task worktree. [The plan](/plans/FORGE-PROVIDER-1.md:132) shares `$HOME/work/<repo name>` between KEEP and TESTS without defining whether the name comes from GitHub, the main checkout, or the current checkout. [Forge names task worktrees differently](/src/forge/task.py:228), so the parts can select different paths while a test that sets up and runs in one checkout passes.  
    Gain 4, Work 1, Harm 2
    Disposition: cut - `checkout_dir(top)` is pinned in KEEP as `$HOME/work/<GitHub repo name>`, from `github_repo(top)`, the same from the main checkout and any task worktree; TESTS uses it for the checkout and the path mapping.

35. Advisory: Unproven: item 2: the setup test never executes the tool installer.
    Raise: Test  
    Case: normal use - The install script contains the pinned version strings but fails before installing the tools. [The fake](/plans/FORGE-PROVIDER-1.md:147) records `forge-install-*` scripts without running them and supplies a `gh` stub separately. The planned setup and contract tests can therefore pass while the first real setup has no working installed tools.  
    Gain 3, Work 2, Harm 3
    Disposition: cut - the fake now serves the pinned `gh` and uv downloads, `FORGE_BOX_DOWNLOADS` points the real install script at them, and setup checks `gh`, `uv` and `forge` versions in the box after the install; `test_2` has a case whose `gh` download gives the wrong version and expects the install refusal.

## Round 4

36. **Blocking: Security: two repositories can share the same kept box.**  
    Raise: Security  
    Case: normal use - A developer uses `acme/payment_api` and `acme/payment-api`, both [valid GitHub repository names](https://docs.github.com/en/repositories/creating-and-managing-repositories/creating-a-new-repository). [The new naming rule](/plans/FORGE-PROVIDER-1.md:80) gives both the same name. Setup for the second repo finds the first repo’s box, and its test copies receive the first repo’s approved files. Turning off boxes from the second repo can also delete the first repo’s box and copies.  
    Gain 5, Work 2, Harm 4
    Disposition: cut - boxes are now known only by the id agent37 returned, kept in the clone's record; names are labels for people and never used to find a box, so two repos cannot share a kept box (Shared "Kept-box record" and "Labels and places").

37. **Blocking: Security: changing the Git email leaves credentialed boxes behind.**  
    Raise: Security  
    Case: normal use - A developer changes `git config user.email` after setup, then turns boxes off. [Box names](/plans/FORGE-PROVIDER-1.md:79) now contain a different hash, so [turn-off](/plans/FORGE-PROVIDER-1.md:165) finds nothing, reports that there is nothing to delete, and removes the record. The original kept box and copies can remain at agent37 with the GitHub sign-in and approved files.  
    Gain 5, Work 2, Harm 4
    Disposition: cut - the Git email no longer enters any name or identity; turn-off deletes the record's kept box id and the copies whose `metadata.forge_kept_box` is that id, so a changed email changes nothing.

38. **Blocking: Data loss: teammates with the same Git email can delete each other’s boxes.**  
    Raise: Data loss  
    Case: normal use - Two developers use the same team email as their Git author email in one repo. [The developer name](/plans/FORGE-PROVIDER-1.md:79) is derived only from that email, so both get the same provider names. One developer’s setup can reuse the other’s GitHub sign-in, and [turn-off](/plans/FORGE-PROVIDER-1.md:165) can delete the other developer’s kept box and copies.  
    Gain 5, Work 2, Harm 4
    Disposition: cut - no identity comes from the email; turn-off deletes only the record's kept box and copies that carry its id in `metadata`, and other Forge boxes are only listed, never deleted; `test_5` checks that another kept box and its copy stay.

39. **Blocking: Not done: approved files are unavailable to the kept-box installer.**  
    Raise: Not done  
    Case: normal use - A repo needs an ignored `.npmrc` to install private packages. The developer approves it, then reruns setup with `--install "npm ci"`. [The file is stored outside the checkout](/plans/FORGE-PROVIDER-1.md:82), but [setup runs the installer in the checkout](/plans/FORGE-PROVIDER-1.md:141) without putting the approved file there. npm reads [project configuration from the project root](https://docs.npmjs.com/files/npmrc/), so installation fails even after approval. The planned test uses `true` as the install command.  
    Gain 5, Work 2, Harm 3
    Disposition: cut - setup now copies the approved files from `FILES_DIR` into the checkout before the install, under the same rule as a run (not when the commit tracks that path); `test_2` uses `--install 'test -f .npmrc'`, fails before `--copy .npmrc` and passes after it.

40. **Blocking: Not done: recovering a kept box loses its install command.**  
    Raise: Not done  
    Case: normal use - A developer sets up the same repo from a second clone after the default branch changes dependencies. That clone has no local record, but [setup finds the existing box](/plans/FORGE-PROVIDER-1.md:137). The provider list supplies the box type, but not the [recorded install command](/plans/FORGE-PROVIDER-1.md:73). Setup without `--install` can record the new commit without reinstalling; later runs at that commit then skip installation and can report results using old packages.  
    Gain 5, Work 2, Harm 3
    Disposition: cut - setup never adopts a box: with no record it makes a new kept box and records its install command itself, then lists other Forge-labelled boxes for the developer to delete; `test_2` deletes the record and checks a new box is made and nothing is deleted.

41. **Advisory: Not done: large approved files exceed Linux’s shell argument limit.**  
    Raise: Not done  
    Case: normal use - A developer copies an approved 150 KB settings file, within the plan’s 256 KB limit. [The writer](/plans/FORGE-PROVIDER-1.md:93) puts its roughly 200 KB base64 encoding in one command passed to `sh -c`. On Linux with 4 KB pages, [one argument is limited to 128 KB](https://man7.org/linux/man-pages/man2/execve.2.html), so the command cannot start even though it fits agent37’s HTTP request limit.  
    Gain 4, Work 1, Harm 3
    Disposition: cut - `write_file` now sends 48 KB parts (about 64 KB of base64 per command), under Linux's 128 KB limit for one argument; agent37's exec documents no standard input (its fields are `command`, `user`, `background`, `name`), so the data stays in the command; the fake refuses a command over 128 KB and `test_2` copies a 200 KB file.

## Round 5

42. Blocking: Data loss: a failed replacement can corrupt an approved file.  
    Raise: Data loss  
    Case: normal use - A developer replaces a 200 KB approved settings file. [The new writer](/plans/FORGE-PROVIDER-1.md:93) truncates the existing file for the first 48 KB, then appends the remaining parts in separate requests. If a later request fails, the old file is gone and the kept box contains only part of the replacement. Future copies can use that incomplete file.  
    Gain 5, Work 2, Harm 4
   Disposition: keep - The owner chose: accept, and correct the three notes in the builder notes

43. Blocking: Not done: first setup fails before listing the file its installer needs.  
    Raise: Not done  
    Case: normal use - A repo needs an ignored `.npmrc` for `npm ci`, and its first setup includes `--install "npm ci"`. [Setup runs the install before listing ignored files](/plans/FORGE-PROVIDER-1.md:142), so it fails before the developer can see and approve `.npmrc`. The printed next step asks for another install command; the planned test already knows to supply `--copy .npmrc` after the failure.  
    Gain 5, Work 2, Harm 3
   Disposition: keep - The owner chose: accept, and correct the three notes in the builder notes

44. Advisory: Not done: box tests discard existing test-runner options.  
    Raise: Functional  
    Case: normal use - A developer sets `PYTEST_PLUGINS` to load a repo’s test fixtures. [The laptop runner](/src/forge/review.py:424) preserves that value and appends Forge’s plugin, but [the box command](/plans/FORGE-PROVIDER-1.md:131) replaces it with only Forge’s plugin. Tests that pass locally can fail in the box because their fixtures are missing.  
    Gain 3, Work 2, Harm 3
   Disposition: keep - The owner chose: accept, and correct the three notes in the builder notes

## Round 6

45. **Blocking: Security: the GitHub App can gain access to every repository.**  
    Raise: Security  
    Case: normal use - During setup, the owner selects “All repositories” on GitHub’s installation page. [The plan](/plans/FORGE-PROVIDER-1.md:89) checks that the App has the requested permissions on this repo, but does not check which other repos the installation can access. GitHub permits that selection, so the key stored in AWS can have Administration write across the account, beyond the single repo described to the owner. [GitHub’s installation guide](https://docs.github.com/en/apps/using-github-apps/installing-a-github-app-from-a-third-party)  
    Gain 5, Work 2, Harm 4
   Disposition: cut - setup refuses an App installation on all repos or on more than this one repo.

46. **Blocking: Security: EC2 user data exposes the runner configuration.**  
    Raise: Security  
    Case: normal use - A person who can inspect EC2 instances, but cannot read Secrets Manager, reads a new machine’s user data while it is starting. [The plan](/plans/FORGE-PROVIDER-1.md:95) puts the one-use runner configuration there. [AWS documents that instance user data can be read through EC2](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-data-inventory.html); the reader can start that runner elsewhere before the intended machine connects and receive a job and its credentials.  
    Gain 5, Work 2, Harm 4
   Disposition: cut - the one-use runner config goes in the machine's own table item, read at boot and removed after the runner starts, never in user data.

47. **Blocking: Security: renaming a repository leaves its App key in AWS.**  
    Raise: Security  
    Case: normal use - An owner renames a private repository and later turns AWS runners off. [The stack name is derived from the current owner and repository name](/plans/FORGE-PROVIDER-1.md:59), so turn-off looks for a new name and can report nothing to delete. The old stack and its Administration-write App key remain in AWS. GitHub redirects the old repository URL after a rename, but that does not rename the AWS stack. [GitHub’s rename guide](https://docs.github.com/en/enterprise-cloud%40latest/repositories/creating-and-managing-repositories/renaming-a-repository)  
    Gain 5, Work 2, Harm 4
   Disposition: cut - the stack is named by the repo's numeric GitHub id, so a rename changes nothing.

48. **Blocking: Data loss: turn-off deletes unrelated runner registrations.**  
    Raise: Data loss  
    Case: normal use - A private repo already has a separately managed runner named `forge-team`. [Turn-off](/plans/FORGE-PROVIDER-1.md:103) deletes every repo runner whose name starts with `forge-`, including that runner. GitHub permanently removes its registration, so the team must register it again. [GitHub’s runner removal guide](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/remove-runners)  
    Gain 5, Work 2, Harm 4
   Disposition: cut - turn-off deletes only the runner ids that the stack recorded.

49. **Blocking: Not done: the planned AWS roles cannot launch a machine.**  
    Raise: Not done  
    Case: normal use - A private repo queues its first AWS test job. [The planned roles](/plans/FORGE-PROVIDER-1.md:60) grant `RunInstances` only on the launch template, subnet and security group. AWS also requires authorization for the image, instance, volume and network interface created or used by the call, so the launch is denied and the job remains queued. The fake does not enforce those permissions. [AWS’s EC2 policy examples](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ExamplePolicies_EC2.html)  
    Gain 5, Work 1, Harm 3
   Disposition: cut - the launch role lists every resource RunInstances needs.

50. **Blocking: Not done: the timer cannot read machine states.**  
    Raise: Not done  
    Case: normal use - After the launch permission is corrected, a job finishes and its machine terminates. [The timer’s role](/plans/FORGE-PROVIDER-1.md:60) restricts `DescribeInstances` to tagged instances, but AWS does not support resource-level permissions for that call. The timer cannot confirm termination, free the place, or admit the next job. [AWS’s EC2 policy examples](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ExamplePolicies_EC2.html)  
    Gain 5, Work 1, Harm 3
   Disposition: cut - DescribeInstances is granted on * because it has no resource-level permission.

51. **Blocking: Not done: working machines cannot send their marks.**  
    Raise: Not done  
    Case: normal use - A test job runs for more than 15 minutes. [The machine role](/plans/FORGE-PROVIDER-1.md:60) limits the DynamoDB attribute condition to `mark`, but the update also needs the table’s `pk` key. AWS requires primary-key attributes in that condition, so the marks are denied and the timer stops the working machine as stale. [AWS’s DynamoDB condition documentation](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/specifying-conditions.html)  
    Gain 5, Work 1, Harm 3
   Disposition: cut - the machine's mark update uses dynamodb:LeadingKeys on its own item.

52. **Blocking: Not done: the AWS machine cannot run the starter’s Docker tests.**  
    Raise: Not done  
    Case: normal use - A private repo made from Forge’s Python starter runs its API tests. [The starter](/src/forge/templates/starter-python/scripts/test.mjs:47) invokes `docker compose`, while [the planned startup](/plans/FORGE-PROVIDER-1.md:99) installs `docker.io` but not Ubuntu’s separate Compose package. It also specifies an unprivileged runner without granting it Docker access. The planned test stubs the installer and cannot catch either failure. [Ubuntu package details](https://packages.ubuntu.com/noble/arm64/docker.io), [Docker’s Linux setup](https://docs.docker.com/engine/install/linux-postinstall/)  
    Gain 5, Work 2, Harm 3
   Disposition: cut - the machine start script installs docker-compose-v2.

53. **Blocking: Not done: a failed launch prevents the waiting job from retrying.**  
    Raise: Not done  
    Case: normal use - GitHub creates the one-job runner, then AWS temporarily has no machine capacity. [The failure path](/plans/FORGE-PROVIDER-1.md:95) releases the place but specifies no deletion of the already-created GitHub runner. The next attempt uses the same runner name, which GitHub rejects as already existing; the queued job can remain stuck until it times out. [GitHub documents the conflict](https://docs.github.com/en/enterprise-server%403.19/rest/actions/self-hosted-runners?apiVersion=2022-11-28), and its community records this response for an existing JIT runner. [GitHub discussion](https://github.com/orgs/community/discussions/180967)  
    Gain 5, Work 2, Harm 3
   Disposition: cut - a failed launch deletes the runner it created at GitHub before the job waits again.

54. **Advisory: Not done: an uncertain launch can exceed the machine limit.**  
    Raise: Functional  
    Case: rare - AWS starts a machine, but Forge cannot obtain the launch response even after retrying. [The error path](/plans/FORGE-PROVIDER-1.md:95) releases its place without confirming whether the machine exists. Another job can take that place while the first machine is still running. The planned lost-response test checks a successful retry, but not an outcome that remains unknown.  
    Gain 4, Work 2, Harm 3
   Disposition: keep - below the bar (follow-up)

55. **Advisory: Plan gap: enabling the setting can wait for a runner that is not set up yet.**  
    Raise: Plan gap  
    Case: normal use - The agent syncs the generated workflow in the settings fix that enables AWS runners, then waits for that fix to merge before running setup. The pull request’s workflow now asks for `forge-aws`, but there is no stack or App to start it. The [planned guide](/plans/FORGE-PROVIDER-1.md:105) does not pin an order that avoids this wait. GitHub runs the `pull_request` workflow from the pull request’s merge commit. [GitHub’s workflow guidance](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target)  
    Gain 4, Work 2, Harm 2
   Disposition: cut - the label turns on through test_runner = "forge-aws" in a second settings fix, only after setup is verified.

56. **Advisory: Not done: a late redelivery can start another machine.**  
    Raise: Functional  
    Case: normal use - GitHub redelivers a queued event after its job has completed and its machine has terminated. [The handler](/plans/FORGE-PROVIDER-1.md:90) has deleted the wait item, and the release has deleted the work item, so the event can be accepted again and immediately start a machine for a finished job. The repeated-delivery test covers a duplicate while the first item still exists.  
    Gain 3, Work 2, Harm 2
   Disposition: keep - below the bar (follow-up)

57. **Advisory: Not done: status can charge a machine to the wrong branch.**  
    Raise: Functional  
    Case: normal use - Two branches queue jobs with the same AWS label, and their machines become ready in a different order. GitHub assigns an idle runner by its labels, not by the job ID in its name. [The plan](/plans/FORGE-PROVIDER-1.md:95) records each machine against the job that caused its creation and ignores the assignment event, so its minutes can be reported against the other branch. [GitHub’s runner routing rules](https://docs.github.com/en/actions/reference/runners/self-hosted-runners)  
    Gain 3, Work 2, Harm 2
   Disposition: keep - below the bar (follow-up)

58. **Advisory: Plan gap: the proposed handler tests have no install path in the tasks.**  
    Raise: Plan gap  
    Case: normal use - CI runs the new handler tests on a clean checkout. [The plan](/plans/FORGE-PROVIDER-1.md:137) chooses a test-only AWS SDK package installed with `npm ci`, but the task scopes include neither that package and lock file nor a CI installation step. The handlers therefore cannot be assumed to find the SDK that the Lambda runtime supplies in production.  
    Gain 4, Work 2, Harm 2
   Disposition: cut - INTAKE's Scope adds tests/aws_handlers/package.json, its lock file and the .gitignore line.

59. **Advisory: Disputed keep 20: setup now adds a browser page and flow.**  
    Raise: Gate  
    Case: normal use - A person creates the GitHub App during setup. The earlier keep relied on there being no screen or page, but [the rewritten plan](/plans/FORGE-PROVIDER-1.md:89) adds a locally served manifest page and a browser-based registration flow. Its [Design line](/plans/FORGE-PROVIDER-1.md:24) still says there is no page, so the stated reason no longer applies.  
    Gain 4, Work 2, Harm 2
   Disposition: cut - the Design line now names the local one-page App setup flow.

## Round 7

60. **Blocking: Security: the runner configuration is readable through DynamoDB.**  
    Raise: Security  
    Case: normal use - A person has AWS’s DynamoDB read-only policy but cannot read Secrets Manager. [The plan](/plans/FORGE-PROVIDER-1.md:62) stores the one-use runner configuration in the table while the machine starts. The restriction to one machine item applies to the machine role, not to that person’s role. They can scan the table, start the runner elsewhere first, and receive a job and its credentials. AWS’s [DynamoDB read-only policy](https://docs.aws.amazon.com/aws-managed-policy/latest/reference/AmazonDynamoDBReadOnlyAccess.html) permits `Scan`.  
    Gain 5, Work 2, Harm 4
   Disposition: cut - For the builders now keeps each runner's one-use configuration in its own AWS secret, readable only by that machine and deleted after startup; the table holds only job and machine state.

61. **Blocking: Not done: setup cannot obtain the token needed to look up the private repo.**  
    Raise: Not done  
    Case: normal use - After the owner installs the App, [setup](/plans/FORGE-PROVIDER-1.md:89) looks up the private repo’s name before it looks up the App installation. The function has the App key and repo ID, but no installation ID or installation token. GitHub requires an installation token to read private repository metadata, and [requires the installation ID to create that token](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app). Setup therefore cannot reach its verified state through the specified calls.  
    Gain 5, Work 2, Harm 3
   Disposition: cut - For the builders now lists the App's installations first and checks every repo each installation reaches with that installation's own token before it reads the private repo or issues tokens.

62. **Blocking: Not done: the timer cannot find waiting jobs.**  
    Raise: Not done  
    Case: normal use - Two machines are busy and a third job waits. [The table](/plans/FORGE-PROVIDER-1.md:60) has only `pk` as its key, and each waiting job has a different `wait#<id>` key. The timer’s role has `Query` but no `Scan`; [DynamoDB Query requires equality on one partition key](https://docs.aws.amazon.com/amazondynamodb/latest/APIReference/API_Query.html). The timer cannot enumerate the waiting jobs when a place becomes free.  
    Gain 5, Work 1, Harm 3
   Disposition: cut - For the builders now has the existing timer scan every page of the repo's table and pick the oldest waiting job when a place opens.

63. **Blocking: Disputed keep 57: a runner taking another job can strand the original job.**  
    Raise: Not done  
    Case: normal use - With one place, job A’s event starts a runner, but GitHub assigns an older queued job B to it because both use the same label. After B finishes, A is still queued. If A’s wait record remains, [the retry](/plans/FORGE-PROVIDER-1.md:95) uses the same `job-<id>` EC2 client token as the first successful launch. AWS returns the original, now-terminated instance instead of starting another. If the wait record was removed on admission, the timer has no record to retry. This is a stuck job, beyond finding 57’s wrong-branch cost. [AWS idempotency rules](https://docs.aws.amazon.com/ec2/latest/devguide/ec2-api-idempotency.html)  
    Gain 5, Work 2, Harm 3
   Disposition: cut - For the builders now keeps job A waiting until GitHub assigns or ends it, records the job the machine really took, and uses a fresh launch token after the old machine is confirmed gone.

64. **Blocking: Not done: the turn-off instructions can strand their own settings fix.**  
    Raise: Not done  
    Case: normal use - The owner follows [the guide](/plans/FORGE-PROVIDER-1.md:105): delete the AWS runners first, then make a settings fix to remove `test_runner`. The settings-fix worker edits only `forge.toml`; [the existing guide](/src/forge/templates/skill.md:432) runs sync after that fix. Its pull request therefore still uses the committed workflow’s `forge-aws` label, but the runners have been deleted, so required tests cannot run and the fix cannot merge.  
    Gain 5, Work 2, Harm 3
   Disposition: cut - What changes for you now gives the turn-off order (restore the regular runner and merge it, then delete, then clear the setting), and Done when 6 checks that the merged workflow is verified before anything is deleted.

65. **Blocking: Security: turn-off can miss the stack after the setting is cleared.**  
    Raise: Security  
    Case: normal use - A person clears `aws_runners`, then runs turn-off from a second clone whose AWS CLI is set to a different region. [Turn-off](/plans/FORGE-PROVIDER-1.md:103) promises to work with the setting unset, but no longer has the sponsor region and has no saved teardown list in that clone. It can report no stack while the original stack and its Administration-write App key remain in the other region. The planned `--region` option is refused for turn-off.  
    Gain 5, Work 2, Harm 4
   Disposition: cut - What changes for you now keeps `aws_account` through cleanup and gives a recovery step if it is cleared, and Done when 6 checks cleanup from a fresh clone with the wrong default region, naming where it looked.

66. **Advisory: Not done: setup also moves Windows tests to Linux.**  
    Raise: Functional  
    Case: normal use - A private repo has `runner = "windows-latest"` and Windows-specific test commands. Setup accepts it because `test_runner` is unset; the second settings fix then sets `test_runner = "forge-aws"`. [The existing renderer](/src/forge/prcheck.py:310) sends those tests to the Ubuntu machine too, where their Windows commands can fail. The plan describes moving Linux tests and has no refusal for this case.  
    Gain 4, Work 2, Harm 3
   Disposition: keep - Owner chose accept: the 8 notes of the last read become must-fix items in For the builders, checked by each part's review

67. **Advisory: Plan gap: the test SDK is installed outside the handlers’ module search path.**  
    Raise: Test  
    Case: normal use - On a clean checkout, `npm ci` installs the SDK under `tests/aws_handlers/node_modules`, while [the handlers](/plans/FORGE-PROVIDER-1.md:89) live under `src/forge/templates/aws`. Node resolves an ES module’s package imports from the importing module’s location. The plan specifies no staging or loader to connect those paths, so directly starting a handler cannot find the installed SDK. [Node’s module resolution](https://nodejs.org/api/esm.html)  
    Gain 4, Work 1, Harm 2
   Disposition: keep - Owner chose accept: the 8 notes of the last read become must-fix items in For the builders, checked by each part's review

## Round 8

68. **Blocking: Security: the setup permission set can grant access outside Forge.**  
    Raise: Security  
    Case: normal use - An engineer receives the planned scoped AWS setup permissions but has no access to another team’s secrets. [The plan](/plans/FORGE-PROVIDER-1.md:63) scopes setup operations to Forge names and tags, but does not require a boundary on permissions placed on those roles. An operator able to update a Forge role’s policy and upload its function code can grant that function access to unrelated secrets and invoke it. Restricting the role’s name does not restrict what its policy grants. [AWS permissions boundaries](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_boundaries.html)  
    Gain 5, Work 3, Harm 5
   Disposition: keep - must prove FOUNDATION-FOLLOWUP: For the builders gives every Forge role one permissions boundary and lets the setup permission set make or change roles only with it; the setup test proves a role without it is refused.

69. **Blocking: Security: changing the sponsor can leave the original stack active.**  
    Raise: Security  
    Case: normal use - The owner changes `aws_account` to a different account in a settings fix and runs setup there. [Setup](/plans/FORGE-PROVIDER-1.md:61) finds no stack in the new account and can create another; the plan does not require cleanup of the former account first. The original stack and Administration-write App key remain active. A later turn-off searches only the new account and cannot clean up the original.  
    Gain 5, Work 2, Harm 4
   Disposition: keep - must prove INSTALL: For the builders makes setup refuse, before any write, while this laptop's record names another account or region, with a Next line to turn runners off in the old account first; the setup test proves it. A second clone has no record, so the guide covers that case.

70. **Blocking: Cost: a new budget email receives no alert until it is verified.**  
    Raise: Cost  
    Case: normal use - At first setup, the owner supplies an email address that has not been verified in this AWS account and leaves the optional stop off. [The plan](/plans/FORGE-PROVIDER-1.md:16) says AWS will email at the chosen amount but gives no verification step. [AWS requires the recipient to confirm the address](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-email-recipients.html) before it sends budget notifications. Spending can therefore continue without the promised alert.  
    Gain 5, Work 2, Harm 4
   Disposition: keep - must prove STATUS: setup now tells the owner to open AWS's confirmation email, and status prints `budget email not confirmed` until the address is active; the status test proves it.

71. **Advisory: Not done: a failed webhook delivery can leave a job queued.**  
    Raise: Functional  
    Case: normal use - The webhook cannot record a queued event during a brief AWS error. [The timer](/plans/FORGE-PROVIDER-1.md:71) scans only recorded waiting jobs, and [GitHub does not automatically redeliver failed webhooks](https://docs.github.com/en/webhooks/testing-and-troubleshooting-webhooks/redelivering-webhooks). Once service recovers, that job still has no record to admit and can wait until GitHub times it out.  
    Gain 5, Work 2, Harm 3
   Disposition: keep - below the bar (follow-up): a failed delivery is rare and the job ends after GitHub's 24-hour wait; the guide tells the owner how to redeliver it from the App's Advanced page.

72. **Advisory: Not done: the spend stop can block the fix needed to lift it.**  
    Raise: Functional  
    Case: normal use - The spend stop has blocked launches and all running jobs have finished. The owner follows [the recovery step](/plans/FORGE-PROVIDER-1.md:17) to raise the amount in a settings fix. In a repo requiring CI tests, the fix changes `forge.toml`, so [the CI classifier](/.forge/review-tests.py:461) does not treat it as docs-only. Its tests wait for an AWS runner that the stop prevents from starting, so the fix cannot merge through the normal flow.  
    Gain 5, Work 2, Harm 3
   Disposition: cut - Risks and the guide now say the settings fix that lifts the stop also empties `test_runner`, so its own tests run on the regular runner.

73. **Advisory: Plan gap: the shared AWS box setting is not an allowed value.**  
    Raise: Plan gap  
    Case: normal use - A repo tries to use the shared stack promised when `runners` and `boxes` are both `aws`. [The plan](/plans/FORGE-PROVIDER-1.md:10) says the prerequisite allows only `boxes = "off"|"ssh"` and tells this story not to change those choices. The promised `boxes = "aws"` state therefore cannot be entered through `forge.toml` in this story.  
    Gain 4, Work 2, Harm 3
   Disposition: cut - What changes for you and Done when 2 and 6 now say the shared stack is proven with a stack marked as serving AWS boxes, and a later story sets `boxes = "aws"`.

No live AWS or GitHub setup was tested.

## Round 9

74. **Blocking: Disputed keep 68: the operator can create the boundary with wider permissions.**  
    Raise: Security  
    Case: normal use - An engineer has the scoped setup permissions but cannot delete another team’s production objects. The [plan](/plans/FORGE-PROVIDER-1.md:63) makes the boundary part of the stack, so first deployment must permit its creation. The engineer can supply a different stack template that creates the expected boundary ARN with permission to delete those objects, then put that permission on a Forge function’s role and run its code. The ARN check still passes. AWS accepts the [initial policy document when the policy is created](https://docs.aws.amazon.com/IAM/latest/APIReference/API_CreatePolicy.html); denying later changes does not establish that the first document was the intended one. This adds a data-loss path beyond note 68’s secret-reading example.  
    Gain 5, Work 3, Harm 5
   Disposition: keep - must prove FOUNDATION-FOLLOWUP-2: the boundary is one named managed policy written from the shipped text; setup denies changing its versions, compares the deployed text with the shipped text before saying verified, and the setup test proves a substituted boundary is not verified and a role without the boundary is refused.

75. **Blocking: Unproven: a raised spend stop may not be armed again.**  
    Raise: Cost  
    Case: normal use - The stop triggers at $50. The owner raises it to $100 and runs setup. [The plan](/plans/FORGE-PROVIDER-1.md:65) detaches the deny policy and updates the threshold, but does not reset the completed budget action or test a second crossing. AWS says an action reversed during the same budget period must be [reset for evaluation again](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-action-review.html), and the threshold change is an [in-place update](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-properties-budgets-budgetsaction-actionthreshold.html). The plan does not establish that its direct detach and update return the action to standby, so machines may keep starting past the new amount.  
    Gain 5, Work 2, Harm 4
   Disposition: keep - must prove INSTALL-FOLLOWUP: setup with a raised or removed stop reverses and resets the Budgets action and checks it is `STANDBY`; the setup test crosses the new amount a second time and proves the block applies again.

76. **Advisory: Not fixed 72: emptying the setting does not regenerate the workflow.**  
    Raise: Not done  
    Case: normal use - The spend stop has blocked new machines, and the owner makes the recovery fix. [The new instruction](/plans/FORGE-PROVIDER-1.md:47) empties `test_runner`, but the settings-fix worker [edits only the settings file](/src/forge/templates/skill.md:433). The committed workflow still contains the AWS label until sync regenerates it, so the fix’s own required tests can still wait for a blocked runner. The recovery fix needs the regenerated workflow in the same pull request.  
    Gain 5, Work 2, Harm 3
   Disposition: cut - For the builders now has the settings fix that lifts a stop run `forge sync`, so its pull request carries the regenerated workflow, and the guide says so.

77. **Advisory: Disputed keep 70: status cannot recognize a confirmed budget email.**  
    Raise: Not done  
    Case: normal use - The owner confirms the email and runs status. [The plan](/plans/FORGE-PROVIDER-1.md:83) calls `aws notifications-contacts`, but the [AWS CLI service name](https://docs.aws.amazon.com/cli/latest/reference/notificationscontacts/) is `notificationscontacts`. The planned command fails, so the error branch reports `budget email not confirmed` even for an active address. The local CLI rejected the planned name in an offline check.  
    Gain 4, Work 1, Harm 2
   Disposition: cut - For the builders now names the CLI service `notificationscontacts` for status.

78. **Advisory: The timer has no permitted scheduler role.**  
    Raise: Not done  
    Case: normal use - The first job waits for the minute timer. [The stack and its boundary](/plans/FORGE-PROVIDER-1.md:63) list no scheduler execution role and do not allow `lambda:InvokeFunction` in the shared boundary. AWS requires an [execution role permitted to invoke the function](https://docs.aws.amazon.com/lambda/latest/dg/with-eventbridge-scheduler.html). Without it, the timer cannot start jobs or run the watchdog. No live AWS or GitHub setup was tested.  
    Gain 5, Work 2, Harm 3
   Disposition: cut - For the builders now gives the minute timer its own scheduler role, allowed to invoke only the timer function, inside the boundary.

## Round 10

79. **Advisory: Disputed keep 74: the boundary deny also prevents ordinary updates.**  
    Raise: Plan gap  
    Case: normal use - A later Forge release needs to change the boundary for an existing stack. [The plan](/plans/FORGE-PROVIDER-1.md:63) denies the setup identity permission to create or select policy versions, yet says the boundary can change through a stack update. Changing a managed policy creates a [new version](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_managed-versioning.html), and CloudFormation [uses the caller’s credentials by default](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/using-iam-servicerole.html). The plan specifies neither an exception for that update nor a separate CloudFormation role, so the scoped operator cannot make the change as written.  
    Gain 4, Work 2, Harm 3

80. **Advisory: Disputed keep 75: removing the stop leaves no action to check.**  
    Raise: Not done  
    Case: normal use - The owner removes `aws_spend_stop` and runs setup. [The plan](/plans/FORGE-PROVIDER-1.md:65) says the action exists only while the setting is present, but also requires setup to read it after the update and report restored starts only when it is `STANDBY`. Once the action is removed, that check cannot pass, even if the deny policy was reversed. This breaks the removal path; note 75 concerned rearming a raised stop.  
    Gain 5, Work 1, Harm 3

81. **Advisory: Disputed keep 75: recovery does not specify waiting between action states.**  
    Raise: Test  
    Case: normal use - The owner raises a stop that has run. [Setup](/plans/FORGE-PROVIDER-1.md:65) requests reversal and then reset, but does not specify waiting for reversal to finish or for reset to reach standby. AWS exposes `REVERSE_IN_PROGRESS` and `RESET_IN_PROGRESS` as [action states](https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_budgets_Action.html). A test that moves directly between completed states can pass while real setup encounters an action still in progress.  
    Gain 4, Work 2, Harm 3

82. **Advisory: Setup can verify a quota that is already in use.**  
    Raise: Not done  
    Case: normal use - The account’s standard-instance quota is eight processors, all used by existing machines. With a limit of two, [setup](/plans/FORGE-PROVIDER-1.md:61) sees a quota of eight and passes, but no AWS runner can start. AWS counts [running instances against that quota](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-on-demand-instances.html); the waiting jobs can remain queued until they time out. No live AWS or GitHub setup was tested.  
    Gain 5, Work 2, Harm 3
