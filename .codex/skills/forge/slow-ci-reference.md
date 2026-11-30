## When CI is over 10 minutes

Close reports the slowest run among a pull request's last five pushes: elapsed time, runner
minutes, slowest job and available stages (runner wait, setup, selection, tests and reruns).
It names groups over the fixed 10-minute budget. For failed checks it counts ended jobs and
says how many were still running. Doctor warns when the median time of the last 20 merged
pull requests exceeds 10 minutes. The warning never blocks a merge. Nothing is stored and
the board does not change. Open the slowest job with `gh run view` before choosing a fix.
Start with the largest measured cost:

1. Upgrade to the record-commit rerun fix to remove repeated runs caused only by Forge records.
   Keep runs that test changed code or a changed base.
2. Run the desktop Playwright project on pull requests and all projects nightly through the full
   command, including each screen's rendered check. Keep browser tests outside `fast_test`
   when the pull request already has a separate browser job.
3. Keep test setup and helpers from importing the app entry or the whole app. Preserve real
   import dependencies: never drop changed files from related selection or replace them with
   area names. Keep a table of slow tests and their input paths; run them for changed inputs on
   pull requests and always nightly. Tests starting scripts name their inputs and are selected
   explicitly when those inputs change. Use `**/<file>` excludes in Vitest config `exclude`, not
   `--exclude`, which related and per-project runs can ignore. Run each file once per job:
   a project run whole is excluded from related selection, while other projects' related files
   still run. Test the whole document-only CI wrapper and inner picker chain, including executable
   documents and contract inputs. Picker tests set both `FORGE_GROUP` and `FORGE_GROUPS` themselves.
4. Run files in parallel before splitting runtimes. Check built-in isolation first: Vitest's
   default `isolate: true` and Cloudflare's pool give each file its own worker, Miniflare and
   temporary storage. Bound `maxWorkers`; use one worker per slot core in CI, capped across all
   processes by cores and measured peak memory, including temporary storage. Each file owns its
   data. Repair global resets before making a suite serial: await queued jobs, `waitUntil` work,
   alarms and Durable Objects after timeouts before `beforeEach` resets only that file's data.
   Never hide leftover work with ignored inserts, upserts, random keys, blind retries or serial
   files. Timing bounds sit between good and bad cases with room for load; worker-count changes
   need one parallel run of timing tests as proof.
5. Small changes use one group only when the change command has an explicit `{groups}` count
   and neither test command has a fixed shard count. Automatic pytest-split without these
   placeholders keeps all groups. The small-change limit is five code files, with no lockfile,
   shared settings, workflow or Forge selection-script change. Larger changes use all groups.
   A `fast_test` with `--testNamePattern`, `--grep`, `-t` or `-g` keeps all groups. Forge does not
   see Vitest's `--test-name-pattern` spelling or a name filter set in the Vitest config: the change
   can run one group while the filter skips changed tests, so use `--testNamePattern`. In a
   settings fix whose `--done` names `forge.toml`, set `groups` to the number of fast runner slots
   reserved for tests. Give each self-hosted slot its
   own CPU set, memory share and enough cores for the job's worker limit. Use memory-backed
   temporary storage only when that slot has room.
6. Preinstall git, Python 3.11, uv, Node, the pinned package manager and Docker in the runner
   image, and keep a warm package store. Do not cache `node_modules` or Playwright browsers.
   Avoid burstable cloud machines such as AWS t2 and t3 for steady tests: exhausted CPU credits
   slow them down. Prefer fixed-performance machines. Look for high `st` (steal time) in `top`
   or `vmstat` while tests run to spot CPU contention. Before removing a runner machine, add
   replacement capacity or move its label. Forge says likely missing runner only after a check
   has waited five minutes.

New repos get these rules at setup; existing repos get the guide on upgrade and sync, which
preserve their own scripts and settings. Ask the owner before changing those through a fix (with `--done` naming `forge.toml` when changing `forge.toml`).
For browser selection and parallel API files, copy the matching starter's `scripts/test.mjs`
changes; for TypeScript also adapt its API Vitest config, tests and helpers for file-owned data.

For time-based Vitest groups in an existing app, use an owner-agreed fix: copy the TypeScript
starter's `scripts/test-groups.mjs` and `scripts/timed-sequencer.mjs`, register
`sequence: { sequencer }` in each grouped Vitest config and copy `scripts/test.mjs`'s `--group`
handling. Count each run's files before passing `--shard`: use no more groups than files,
skip only the current Vitest invocation when the job's group exceeds that count.
Continue with the job's other test runs. Fail clearly for zero files, and place files only
across groups in use so none is empty. Give every group its own setup. Put `{group}` and
`{groups}` in `test` and `fast_test` through a settings fix whose `--done` names `forge.toml`. Add a refresh command that writes
`test-timings.json` from Vitest's JSON report; commit the file through a fix. No CI job refreshes
times or opens a pull request. Python pytest groups keep their split by recorded time.

Close refuses a removed check together with other changes. Land the removal in its
own fix whose `--done` names `forge.toml` and that changes only `checks`, `test_place` and the generated workflow from
`forge sync`. The refusal names each removed check. Merge then waits for the checks
that the branch and default branch share. Added checks keep their usual checks.
