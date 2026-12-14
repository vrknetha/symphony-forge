# Pull Request CI Setup Timing Report

**Date:** 2026-12-14
**Repository:** [`vrknetha/symphony-forge`](https://github.com/vrknetha/symphony-forge)
**Baseline workflow:** `.github/workflows/forge.yml` and `.github/workflows/forge-review.yml` after the shared-input workflow merged in commit `002ff468c` (`2026-12-10`).

## Executive decision

**Do not run a shared-build trial.**

Across 10 completed pull request runs on the merged shared-input workflow (including 4 runs with a cold `uv` cache in `docs-check` and 10 cold-cache `Review pull request` runs with `enable-cache: false`), all checkout, Python and `uv` setup, npm cache restore, Forge build/install, and test selection steps across the 7 started `forge.yml` jobs took **93 to 129 runner seconds (1.55 to 2.15 runner minutes)** per pull request.

The eligible upper bound that a shared wheel could remove — repeated `uv tool install .` across the 6 test groups — was **4 to 7 runner seconds (0.07 to 0.12 runner minutes)** per pull request. Even if a change also eliminated the secondary `uv run --frozen` source build inside `forge test --change` (~0.35 seconds per group, ~2 seconds total), the entire eligible build/install upper bound is **under 10 runner seconds (< 0.17 runner minutes)** before subtracting the cost to build a wheel, upload an artifact, and download and install it in 6 jobs.

Neon's estimate of **10 to 15 minutes** of savings is **5x to 8x larger than all setup and selection combined**, and **more than 80x larger than the repeated `uv tool install .` time** in eligible test jobs.

---

## 1. Sampling scope and coverage gaps

Sampling started from the **latest 30 completed `pull_request` runs** of `.github/workflows/forge.yml` on `vrknetha/symphony-forge` (`2026-12-13T20:45:18Z` through `2026-12-14T02:19:09Z`), then scanned the latest 150 completed runs (`2026-12-12T22:32:36Z` through `2026-12-14T02:19:09Z`) and 600 completed runs since `2026-12-10` to look for one-group, tests-skipped docs-only, close-record reuse, and fork runs.

All 10 measured runs below ran the merged shared-input workflow on `ubuntu-24.04` runners:

- **9 runs from the latest 30 completed runs:**
  - Two warm-cache vs. cold-cache pairs on the same pull requests: [PR #542](https://github.com/vrknetha/symphony-forge/pull/542) (samples 1–2) and [PR #543](https://github.com/vrknetha/symphony-forge/pull/543) (samples 3–4).
  - Broad multi-group code runs, passing (cold cache) and failing (warm cache): [PR #531](https://github.com/vrknetha/symphony-forge/pull/531) (samples 5–6).
  - Version-bump cold-cache failing run (`pyproject.toml` bumped to `1.2.62`, invalidating the `setup-uv` cache key): [PR #540](https://github.com/vrknetha/symphony-forge/pull/540) (sample 7).
  - Fast 6-group runs that touched no `src/forge/*.py` code: workflow-file fix [PR #541](https://github.com/vrknetha/symphony-forge/pull/541) (sample 8) and single test-file fix [PR #539](https://github.com/vrknetha/symphony-forge/pull/539) (sample 9).
- **1 earlier post-merge run on the same workflow:**
  - Markdown template/docs PR [PR #474](https://github.com/vrknetha/symphony-forge/pull/474) (`src/forge/templates/skill.md`, sample 10), which triggered `shared-inputs` and ran all 6 groups.

### Missing cases (timings unknown)

| Case | Observed count | Status and reason |
| --- | ---: | --- |
| One-group (`1 of 1`) code run | 0 of 30 (0 of 150) | **Unknown.** `forge.toml` sets `test_select = "small"`, so `.forge/review-tests.py` delegates to `short_pytest_selection()` (`src/forge/fasttest.py:592-615`). Two entries in `.forge/always-tests.txt` (`tests/test_prompt_template_byte_limits.py` and `tests/test_since_7_nov_review_noise.py`) are missing from `.test_durations`, causing `short_pytest_selection()` to return `False` and run 6 groups even for single-test and workflow-only fixes. |
| Tests-skipped `docs-only` run | 0 of 30 (0 of 600 since Dec 10) | **Unknown.** `.forge/always-tests.txt` lists 12 required tests, so `.forge/review-tests.py:485-488` sets `docs-tests=true` and `docs-only=false` instead of skipping test jobs. |
| Close-record reuse (`reuse=true`) run | 0 of 30 (0 of 150; 0 runs < 82s in 600 since Dec 10) | **Unknown.** No completed run in the post-shared-input window triggered `Earlier tests passed; only close records changed.` |
| Fork code pull request run | 0 of 100 latest PRs (0 of 400+ runs since Dec 10) | **Unknown.** Every completed pull request run had `head_repository = vrknetha/symphony-forge`. Live fork timings and fork check delivery remain unverified. |
| All-groups cold `uv` cache | 0 of 10 | **Unknown.** In all 4 cold-cache runs, `docs-check` missed the `uv` cache and saved it on completion, so the 6 downstream test groups hit the warm cache. Cold-cache `uv tool install .` timing is still directly observed in `Review pull request` (`enable-cache: false`), where it took 0–2s per job. |

### Preliminary evidence (earlier workflow, kept separate)

Before this story's measurement pass, two preliminary pull request samples (recorded in `plans/FORGE-CI-BUILD-1.md` without linked run IDs or per-step logs in the repository) each installed Forge seven times (`docs-check` plus six test groups) and spent roughly **1 runner minute** per pull request on checkout and install combined. Those two preliminary samples are kept separate from the 10 verified shared-input runs below.

---

## 2. Measured setup, selection, and check timings

### Methodology and step definitions

- All durations are computed from GitHub Actions job and step `started_at` / `completed_at` timestamps (1-second API granularity) using `GET /repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs`.
- **Checkout:** `actions/checkout@v7` plus `git remote set-head` (in test groups) or `git fetch --no-tags origin refs/pull/$PR/head` (in `Review pull request`).
- **Python + uv:** `actions/setup-python@v6` plus `astral-sh/setup-uv@v6`.
- **npm cache:** `actions/cache@v4` (`~/.npm` key `npm-jest-30.2.0-vitest-3.2.4`) in test groups.
- **Build + install:** Standalone `uv tool install .` in test groups and in `Review pull request`.
- **Selection / combined:**
  - In `docs-check`, `uv run --no-project --with . python .forge/review-tests.py || python -I -S .forge/review-tests.py` mixes building Forge from source with running test selection; its combined duration is marked `(comb.)`.
  - In test groups, `python .forge/review-tests.py` plus `Download release function map`.
- **Test / review exec:** `forge test --change` in test groups (note: inside this step, `uv run --frozen` also performs a second source build of `symphony-forge` into `.venv`, observed at ~0.34s in job logs, and some test groups run an additional `uv` build inside tests), and `forge hook pr-check` + `Report review status` + `Report pull request size` in `Review pull request`.
- **Job runner minutes vs. elapsed minutes:**
  - **Started jobs runner minutes** sums `completed_at - started_at` across started (non-skipped) jobs only.
  - **Elapsed minutes** measures wall-clock time from the attempt's `run_started_at` to `tests` `completed_at`, and separately to the matched `forge-pr-check` commit status `created_at`. On busy runs (for example samples 2, 4, and 5), elapsed time includes Actions runner queue wait time.
- **Source build and install counts:** Counted from job logs (`Building symphony-forge @` / `Built symphony-forge @` and `Installed N packages in ...`). Note `*` on sample 1's `Review pull request` job (`151348340941`): `Run uv tool install .` succeeded in 1s in the job API metadata, but the downloaded text log omitted that step's output lines.

### Summary of the 10 measured runs

| Sample | Pull request | Run attempt | Workflow result | `tests` | `Review pull request` | `forge-pr-check` status | `uv` cache (`docs-check` / groups) | Checkout (s) | Python + uv (s) | npm cache (s) | `uv tool install .` in groups (s) | `docs-check` build + select (s) | Group select (s) | Setup + select total (s / min) | Test exec (min) | Started jobs runner min (`forge` / +review) | Elapsed min (to `tests` / to `forge-pr-check`) |
| --- | --- | --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. PR #542 warm-cache code (narrow) | [#542](https://github.com/vrknetha/symphony-forge/pull/542) | [49197589210 (a1)](https://github.com/vrknetha/symphony-forge/actions/runs/49197589210/attempts/1) | `success` | `success` | `success` | `success` | `hit` / `hit` | 49 | 26 | 15 | 5 | 3 | 13 | 111s (1.85m) | 11.42m | 14.03m / 14.33m | 3.05m / 3.37m |
| 2. PR #542 cold-cache code (narrow) | [#542](https://github.com/vrknetha/symphony-forge/pull/542) | [49193058865 (a1)](https://github.com/vrknetha/symphony-forge/actions/runs/49193058865/attempts/1) | `success` | `success` | `success` | `success` | `miss` / `hit` | 47 | 23 | 12 | 6 | 3 | 14 | 105s (1.75m) | 10.77m | 13.28m / 13.53m | 22.95m / 23.20m |
| 3. PR #543 warm-cache code (narrow) | [#543](https://github.com/vrknetha/symphony-forge/pull/543) | [49196253981 (a1)](https://github.com/vrknetha/symphony-forge/actions/runs/49196253981/attempts/1) | `success` | `success` | `success` | `success` | `hit` / `hit` | 48 | 25 | 13 | 5 | 9 | 11 | 111s (1.85m) | 5.37m | 7.92m / 8.28m | 2.73m / 3.13m |
| 4. PR #543 cold-cache code (narrow) | [#543](https://github.com/vrknetha/symphony-forge/pull/543) | [49194316140 (a1)](https://github.com/vrknetha/symphony-forge/actions/runs/49194316140/attempts/1) | `success` | `success` | `success` | `success` | `miss` / `hit` | 51 | 21 | 12 | 4 | 7 | 13 | 108s (1.80m) | 4.38m | 6.87m / 7.07m | 12.30m / 12.53m |
| 5. PR #531 cold-cache code (broad) | [#531](https://github.com/vrknetha/symphony-forge/pull/531) | [49192490385 (a1)](https://github.com/vrknetha/symphony-forge/actions/runs/49192490385/attempts/1) | `success` | `success` | `success` | `success` | `miss` / `hit` | 54 | 26 | 15 | 5 | 4 | 12 | 116s (1.93m) | 136.65m | 139.47m / 139.92m | 46.50m / 46.95m |
| 6. PR #531 warm-cache code (broad, failed) | [#531](https://github.com/vrknetha/symphony-forge/pull/531) | [49183106336 (a1)](https://github.com/vrknetha/symphony-forge/actions/runs/49183106336/attempts/1) | `failure` | `failure` | `success` | `success` | `hit` / `hit` | 42 | 23 | 11 | 6 | 3 | 8 | 93s (1.55m) | 147.23m | 149.62m / 150.00m | 31.90m / 32.30m |
| 7. Version bump cold-cache (failed) | [#540](https://github.com/vrknetha/symphony-forge/pull/540) | [49176071364 (a1)](https://github.com/vrknetha/symphony-forge/actions/runs/49176071364/attempts/1) | `failure` | `failure` | `success` | `success` | `miss` / `hit` | 48 | 23 | 10 | 4 | 1 | 16 | 102s (1.70m) | 135.53m | 137.98m / 138.42m | 32.18m / 32.63m |
| 8. Workflow-file fix warm-cache (6g fast) | [#541](https://github.com/vrknetha/symphony-forge/pull/541) | [49179992531 (a1)](https://github.com/vrknetha/symphony-forge/actions/runs/49179992531/attempts/1) | `success` | `success` | `success` | `success` | `hit` / `hit` | 45 | 31 | 12 | 6 | 3 | 12 | 109s (1.82m) | 3.02m | 5.62m / 5.98m | 1.37m / 1.73m |
| 9. Single test-file fix warm-cache (6g fast) | [#539](https://github.com/vrknetha/symphony-forge/pull/539) | [49163171220 (a1)](https://github.com/vrknetha/symphony-forge/actions/runs/49163171220/attempts/1) | `success` | `success` | `success` | `success` | `hit` / `hit` | 46 | 29 | 15 | 5 | 3 | 12 | 110s (1.83m) | 3.92m | 6.50m / 6.77m | 1.67m / 1.95m |
| 10. Template/docs PR #474 (shared-input, 6g) | [#474](https://github.com/vrknetha/symphony-forge/pull/474) | [48921215417 (a1)](https://github.com/vrknetha/symphony-forge/actions/runs/48921215417/attempts/1) | `success` | `success` | `success` | `success` | `hit` / `hit` | 55 | 32 | 11 | 7 | 2 | 22 | 129s (2.15m) | 114.12m | 117.05m / 117.35m | 25.45m / 25.78m |

---

## 3. Comparison with Neon's estimate and trial decision

| Metric | Observed range across 10 runs | Share of Neon's 10–15 min estimate |
| --- | --- | --- |
| **Eligible upper bound:** repeated `uv tool install .` in 6 test groups | **4–7 runner seconds (0.07–0.12 min)** | 0.5%–1.2% |
| **Broader build/install bound:** adding ~0.35s × 6 `uv run --frozen` builds inside `forge test --change` | **~6–9 runner seconds (0.10–0.15 min)** | 0.7%–1.5% |
| **Excluded from bound:** `actions/checkout@v7` + `git remote set-head` across `forge.yml` | 42–55 runner seconds (0.70–0.92 min) | — |
| **Excluded from bound:** trusted `Review pull request` `uv tool install .` (`enable-cache: false`) | 0–2 runner seconds (0.00–0.03 min) | — |
| **All `forge.yml` setup + selection combined** (checkout + Python/uv + npm cache + builds/installs + selection) | **93–129 runner seconds (1.55–2.15 min)** | 10%–21% |
| **All `forge.yml` setup + selection + full `Review pull request` job** | **110–147 runner seconds (1.83–2.45 min)** | 12%–25% |

### Why a shared build is not worth trialing

1. **The repeated install itself is sub-second per job.** Detailed job logs (for example [test group 1 of 6 in run 49197589210](https://github.com/vrknetha/symphony-forge/actions/runs/49197589210/job/151347282763)) show `uv tool install .` resolving 4 packages in 568ms, building `symphony-forge` in 206ms, and installing in 3ms (~0.8s total). Across all 6 test groups, `uv tool install .` sums to **4–7 runner seconds**.
2. **Even without a `uv` cache, installing Forge takes 0–2 seconds.** Every `Review pull request` job runs `astral-sh/setup-uv@v6` with `enable-cache: false` and still completes `uv tool install .` in **0–2 seconds** across all 10 sampled runs.
3. **Transfer overhead would exceed the saving.** A shared wheel in `docs-check` must build the wheel, upload it via `actions/upload-artifact`, and download and install it via `actions/download-artifact` in each of the 6 test groups. Artifact upload + 6 downloads typically add 10–25 runner seconds and extra wall-clock latency in `docs-check` before test groups start — more than the 4–7 seconds spent on `uv tool install .` today.
4. **Checkout and trusted review are outside the bound.** Full-history checkout with tags (`fetch-depth: 0`) is required by release-map test selection (`src/forge/function_selection.py:110-122`), release tracing (`src/forge/fullrun.py:26-27`), and upgrade archive tests (`tests/test_score_upgrade.py:24-33`). Trusted review must stay on the default branch's Forge code and cannot consume an untrusted PR build artifact.
5. **Coverage gaps do not change the decision.** One-group, docs-only tests-skipped, and close-record reuse runs perform *fewer* test-group installs (1 or 0 instead of 6), so they would have an even smaller upper bound. A fork PR runs the same `ubuntu-24.04` steps and cannot multiply a 1-second pure-Python wheel build into 10–15 minutes.

### Bar for any future trial

Only reopen a shared-build trial if future packaging changes (for example adding compiled native extensions or heavy build backends) push repeated Forge builds in eligible test jobs into multi-minute territory. Any future trial must:

- Compare repeat runs with the **same runner type, cache state, pull request changes, and test workload**.
- Measure both **net runner minutes** (after wheel build, upload, download, and install) and **wall-clock elapsed minutes** until `tests` and `forge-pr-check` finish.
- Keep a shared build only if the net runner-time saving repeats and elapsed check time remains acceptable.

---

## 4. Check contract and verification requirements for any future workflow change

### Current checks, branch protection, and posting locations

- **`forge.toml` (`checks`):** `["tests", "forge-pr-check"]`.
- **GitHub branch protection on `main` (verified 2026-12-14, matching 2026-12-07):** Requires status check `forge-pr-check` (`strict: false`); applicable branch rulesets are empty (`[]`).
- **`tests` (Actions check run):** Produced by job `tests-passed` (display name `tests`) in `.github/workflows/forge.yml` on the `pull_request` (and `merge_group` / `push` on `forge-batch/**`) workflow run. It passes only when `docs-check` succeeded and either `needs.tests.result == 'success'` or (`docs-only == 'true'` and `needs.tests.result == 'skipped'`). In the 10 sampled runs, `tests` recorded `success` on 8 runs and `failure` on 2 runs ([49183106336](https://github.com/vrknetha/symphony-forge/actions/runs/49183106336/job/151311782776) and [49176071364](https://github.com/vrknetha/symphony-forge/actions/runs/49176071364/job/151288537474)).
- **`forge-pr-check` (commit status on PR head):** Posted by job `forge-pr-check` (display name `Review pull request`) in `.github/workflows/forge-review.yml`, triggered by `workflow_run` when `.github/workflows/forge.yml` completes. It writes `POST /repos/{owner}/{repo}/statuses/{head_sha}` with `context=forge-pr-check` and `target_url` pointing to the `Review pull request` job URL.
  - **Job conclusion vs. posted status:** In all 10 sampled runs, `Review pull request` exited `success` and its matched `forge-pr-check` commit status on `head_sha` was `success` — including on the 2 runs where `tests` failed, because review verification is independent of test results. When a pull request has no review yet, `.github/workflows/forge-review.yml:108-121` posts `state=pending` on `head_sha` and exits `0` (`success`), as verified by `tests/test_pull_request_review_pending.py:18-75`. Any audit must inspect the posted commit status on `head_sha` matched by `target_url`, not just the `Review pull request` job conclusion.

### What a future workflow trial must prove

1. **Same-repository and fork pull request parity:** Compare both check names (`tests` and `forge-pr-check`), target commits (`head_sha` for `forge-pr-check`, PR run for `tests`), and posted results on **both same-repository and fork pull requests**.
2. **Required scenario matrix:**
   - **Pass:** All selected groups pass and review is clean -> `tests = success`, `forge-pr-check = success`.
   - **Failed or cancelled group:** A required test group fails or is cancelled -> `tests = failure`; `forge-pr-check` still reflects review state.
   - **Docs-only skipping:** When `docs-only = true`, test groups are skipped and `tests = success` with `docs only: tests skipped`.
   - **Close-record reuse:** When `reuse = true`, test groups skip `uv tool install .` and `forge test --change` and reproduce the parent's `success` or `failure` conclusion.
   - **Reruns and fallback paths:** A full rerun builds and uses a fresh wheel; a failed-job rerun can use the earlier wheel (including when a group reused a parent result on attempt 1); a group that cannot fetch a required wheel fails loudly with a message to rerun all jobs; `merge_group` still installs from source when `docs-check` is skipped.
   - **Missing review stays pending:** Before a review is committed, `Review pull request` exits `0` while `forge-pr-check` on `head_sha` stays `pending`.
3. **Aggregate `tests` integrity:** Verify `tests` reflects both `docs-check` selection/result and every required group's result (`needs.tests.result`).
4. **Forge's own merge queue (not GitHub's separate merge queue):** Verify that Forge's merge flow (`forge land` / `forge merge`) consumes `tests` and `forge-pr-check` as intended and still retests combined changes when `main` advances. Existing proof starts with:
   - `tests/test_queue_land_all.py::test_1_one_run_starts_changes_oldest_first_and_merges_each`
   - `tests/test_merge_retests_combined_change.py`
5. **Trusted review isolation (`workflow_run`):** `.github/workflows/forge-review.yml` must continue to run on the default branch via `workflow_run`, check out and install only the default branch's Forge code (`ref: ${{ github.sha }}`, `uv tool install .`), and fetch `refs/pull/$PR/head` strictly as Git data. It must never execute code or install build artifacts produced by the untrusted `pull_request` workflow.

---

## 5. Per-job measurements

### 1. PR #542 warm-cache code (narrow) — [PR #542](https://github.com/vrknetha/symphony-forge/pull/542), [run 49197589210 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49197589210/attempts/1)

- **Head commit:** `c9bc035f95b3a1555ea3aaab3bd325d8d2a2a654` (`task/FORGE-ITEMTIME-1-DEPS`, repo `vrknetha/symphony-forge`)
- **Started at:** `2026-12-14T02:19:09Z` · **Runner:** `ubuntu-24.04`
- **Linked trusted review:** [run 49197939760 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49197939760/attempts/1), job [151348340941](https://github.com/vrknetha/symphony-forge/actions/runs/49197939760/job/151348340941) (`success`), posted `forge-pr-check` commit status: `success`
- **Totals:** `forge.yml` started jobs = **842s (14.03 runner min)**; with `Review pull request` = **860s (14.33 runner min)**; elapsed to `tests` = **183s (3.05 min)**; elapsed to `forge-pr-check` = **202s (3.37 min)**

| Job | Runner | Result | `uv` cache | npm cache | Job (s) | Checkout (s) | Python + uv (s) | npm cache (s) | Build + install (s) | Selection / combined (s) | Test / review exec (s) | Source builds (log) | Installs (log) |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [docs-check](https://github.com/vrknetha/symphony-forge/actions/runs/49197589210/job/151347190699) | `ubuntu-24.04` | `success` | `hit` | `n/a` | 13 | 4 | 3 | 0 | 0 | 3 (comb.) | 0 | 1 | 1 |
| [test group 1 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49197589210/job/151347282763) | `ubuntu-24.04` | `success` | `hit` | `hit` | 146 | 9 | 4 | 3 | 1 | 4 | 117 | 2 | 2 |
| [test group 2 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49197589210/job/151347282877) | `ubuntu-24.04` | `success` | `hit` | `hit` | 119 | 8 | 5 | 3 | 1 | 3 | 90 | 2 | 2 |
| [test group 3 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49197589210/job/151347282751) | `ubuntu-24.04` | `success` | `hit` | `hit` | 124 | 7 | 3 | 1 | 1 | 2 | 105 | 2 | 2 |
| [test group 4 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49197589210/job/151347282785) | `ubuntu-24.04` | `success` | `hit` | `hit` | 155 | 7 | 4 | 3 | 0 | 1 | 133 | 2 | 2 |
| [test group 5 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49197589210/job/151347282824) | `ubuntu-24.04` | `success` | `hit` | `hit` | 160 | 6 | 3 | 2 | 1 | 0 | 144 | 2 | 2 |
| [test group 6 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49197589210/job/151347282730) | `ubuntu-24.04` | `success` | `hit` | `hit` | 122 | 8 | 4 | 3 | 1 | 3 | 96 | 2 | 2 |
| [tests](https://github.com/vrknetha/symphony-forge/actions/runs/49197589210/job/151348286888) | `ubuntu-24.04` | `success` | `n/a` | `n/a` | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| [Review pull request](https://github.com/vrknetha/symphony-forge/actions/runs/49197939760/job/151348340941) | `ubuntu-24.04` | `success` | `disabled` | `n/a` | 18 | 5 | 2 | 0 | 1 | 0 | 3 | 0* | 0* |

### 2. PR #542 cold-cache code (narrow) — [PR #542](https://github.com/vrknetha/symphony-forge/pull/542), [run 49193058865 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49193058865/attempts/1)

- **Head commit:** `b966030d51675ac2e2b6f9de14a6dddad1806adc` (`task/FORGE-ITEMTIME-1-DEPS`, repo `vrknetha/symphony-forge`)
- **Started at:** `2026-12-14T01:38:38Z` · **Runner:** `ubuntu-24.04`
- **Linked trusted review:** [run 49195592308 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49195592308/attempts/1), job [151340641017](https://github.com/vrknetha/symphony-forge/actions/runs/49195592308/job/151340641017) (`success`), posted `forge-pr-check` commit status: `success`
- **Totals:** `forge.yml` started jobs = **797s (13.28 runner min)**; with `Review pull request` = **812s (13.53 runner min)**; elapsed to `tests` = **1377s (22.95 min)**; elapsed to `forge-pr-check` = **1392s (23.20 min)**

| Job | Runner | Result | `uv` cache | npm cache | Job (s) | Checkout (s) | Python + uv (s) | npm cache (s) | Build + install (s) | Selection / combined (s) | Test / review exec (s) | Source builds (log) | Installs (log) |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [docs-check](https://github.com/vrknetha/symphony-forge/actions/runs/49193058865/job/151332539106) | `ubuntu-24.04` | `success` | `miss` | `n/a` | 15 | 4 | 2 | 0 | 0 | 3 (comb.) | 0 | 1 | 1 |
| [test group 1 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49193058865/job/151333625097) | `ubuntu-24.04` | `success` | `hit` | `hit` | 141 | 9 | 2 | 1 | 1 | 3 | 120 | 2 | 2 |
| [test group 2 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49193058865/job/151333625124) | `ubuntu-24.04` | `success` | `hit` | `hit` | 145 | 6 | 3 | 1 | 1 | 1 | 129 | 2 | 2 |
| [test group 3 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49193058865/job/151333625082) | `ubuntu-24.04` | `success` | `hit` | `hit` | 129 | 7 | 4 | 3 | 1 | 2 | 105 | 2 | 2 |
| [test group 4 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49193058865/job/151333625118) | `ubuntu-24.04` | `success` | `hit` | `hit` | 110 | 7 | 4 | 3 | 1 | 3 | 84 | 2 | 2 |
| [test group 5 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49193058865/job/151333625147) | `ubuntu-24.04` | `success` | `hit` | `hit` | 106 | 8 | 5 | 3 | 1 | 4 | 77 | 2 | 2 |
| [test group 6 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49193058865/job/151333625092) | `ubuntu-24.04` | `success` | `hit` | `hit` | 148 | 6 | 3 | 1 | 1 | 1 | 131 | 2 | 2 |
| [tests](https://github.com/vrknetha/symphony-forge/actions/runs/49193058865/job/151340342001) | `ubuntu-24.04` | `success` | `n/a` | `n/a` | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| [Review pull request](https://github.com/vrknetha/symphony-forge/actions/runs/49195592308/job/151340641017) | `ubuntu-24.04` | `success` | `disabled` | `n/a` | 15 | 4 | 1 | 0 | 0 | 0 | 2 | 1 | 1 |

### 3. PR #543 warm-cache code (narrow) — [PR #543](https://github.com/vrknetha/symphony-forge/pull/543), [run 49196253981 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49196253981/attempts/1)

- **Head commit:** `1d88d5f966a00e3723959b8343ade24cdbf2b37a` (`fix/forge-looks-only-in-the-default-transcri`, repo `vrknetha/symphony-forge`)
- **Started at:** `2026-12-14T02:07:33Z` · **Runner:** `ubuntu-24.04`
- **Linked trusted review:** [run 49196573261 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49196573261/attempts/1), job [151343862522](https://github.com/vrknetha/symphony-forge/actions/runs/49196573261/job/151343862522) (`success`), posted `forge-pr-check` commit status: `success`
- **Totals:** `forge.yml` started jobs = **475s (7.92 runner min)**; with `Review pull request` = **497s (8.28 runner min)**; elapsed to `tests` = **164s (2.73 min)**; elapsed to `forge-pr-check` = **188s (3.13 min)**

| Job | Runner | Result | `uv` cache | npm cache | Job (s) | Checkout (s) | Python + uv (s) | npm cache (s) | Build + install (s) | Selection / combined (s) | Test / review exec (s) | Source builds (log) | Installs (log) |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [docs-check](https://github.com/vrknetha/symphony-forge/actions/runs/49196253981/job/151342824240) | `ubuntu-24.04` | `success` | `hit` | `n/a` | 25 | 7 | 4 | 0 | 0 | 9 (comb.) | 0 | 1 | 1 |
| [test group 1 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49196253981/job/151342990872) | `ubuntu-24.04` | `success` | `hit` | `hit` | 129 | 5 | 3 | 2 | 0 | 1 | 114 | 2 | 2 |
| [test group 2 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49196253981/job/151342990841) | `ubuntu-24.04` | `success` | `hit` | `hit` | 65 | 9 | 5 | 3 | 1 | 4 | 36 | 3 | 3 |
| [test group 3 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49196253981/job/151342990829) | `ubuntu-24.04` | `success` | `hit` | `hit` | 72 | 8 | 4 | 3 | 1 | 2 | 47 | 2 | 2 |
| [test group 4 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49196253981/job/151342990845) | `ubuntu-24.04` | `success` | `hit` | `hit` | 79 | 7 | 3 | 2 | 1 | 1 | 59 | 2 | 2 |
| [test group 5 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49196253981/job/151342990827) | `ubuntu-24.04` | `success` | `hit` | `hit` | 61 | 7 | 3 | 1 | 1 | 3 | 41 | 2 | 2 |
| [test group 6 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49196253981/job/151342990809) | `ubuntu-24.04` | `success` | `hit` | `hit` | 42 | 5 | 3 | 2 | 1 | 0 | 25 | 3 | 3 |
| [tests](https://github.com/vrknetha/symphony-forge/actions/runs/49196253981/job/151343811104) | `ubuntu-24.04` | `success` | `n/a` | `n/a` | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| [Review pull request](https://github.com/vrknetha/symphony-forge/actions/runs/49196573261/job/151343862522) | `ubuntu-24.04` | `success` | `disabled` | `n/a` | 22 | 4 | 4 | 0 | 1 | 0 | 3 | 1 | 1 |

### 4. PR #543 cold-cache code (narrow) — [PR #543](https://github.com/vrknetha/symphony-forge/pull/543), [run 49194316140 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49194316140/attempts/1)

- **Head commit:** `168c6c1e0a97192562c93ec71aac12fc0f086628` (`fix/forge-looks-only-in-the-default-transcri`, repo `vrknetha/symphony-forge`)
- **Started at:** `2026-12-14T01:50:09Z` · **Runner:** `ubuntu-24.04`
- **Linked trusted review:** [run 49195690039 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49195690039/attempts/1), job [151340958238](https://github.com/vrknetha/symphony-forge/actions/runs/49195690039/job/151340958238) (`success`), posted `forge-pr-check` commit status: `success`
- **Totals:** `forge.yml` started jobs = **412s (6.87 runner min)**; with `Review pull request` = **424s (7.07 runner min)**; elapsed to `tests` = **738s (12.30 min)**; elapsed to `forge-pr-check` = **752s (12.53 min)**

| Job | Runner | Result | `uv` cache | npm cache | Job (s) | Checkout (s) | Python + uv (s) | npm cache (s) | Build + install (s) | Selection / combined (s) | Test / review exec (s) | Source builds (log) | Installs (log) |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [docs-check](https://github.com/vrknetha/symphony-forge/actions/runs/49194316140/job/151336579096) | `ubuntu-24.04` | `success` | `miss` | `n/a` | 27 | 8 | 3 | 0 | 0 | 7 (comb.) | 0 | 1 | 1 |
| [test group 1 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49194316140/job/151338216558) | `ubuntu-24.04` | `success` | `hit` | `hit` | 102 | 8 | 3 | 1 | 1 | 4 | 80 | 3 | 3 |
| [test group 2 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49194316140/job/151338216468) | `ubuntu-24.04` | `success` | `hit` | `hit` | 55 | 6 | 2 | 2 | 0 | 1 | 39 | 3 | 3 |
| [test group 3 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49194316140/job/151338216565) | `ubuntu-24.04` | `success` | `hit` | `hit` | 58 | 9 | 3 | 2 | 1 | 3 | 35 | 3 | 3 |
| [test group 4 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49194316140/job/151338216489) | `ubuntu-24.04` | `success` | `hit` | `hit` | 62 | 6 | 2 | 2 | 1 | 0 | 46 | 3 | 3 |
| [test group 5 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49194316140/job/151338216531) | `ubuntu-24.04` | `success` | `hit` | `hit` | 56 | 9 | 5 | 3 | 1 | 4 | 27 | 3 | 3 |
| [test group 6 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49194316140/job/151338216546) | `ubuntu-24.04` | `success` | `hit` | `hit` | 50 | 5 | 3 | 2 | 0 | 1 | 36 | 3 | 3 |
| [tests](https://github.com/vrknetha/symphony-forge/actions/runs/49194316140/job/151340914504) | `ubuntu-24.04` | `success` | `n/a` | `n/a` | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| [Review pull request](https://github.com/vrknetha/symphony-forge/actions/runs/49195690039/job/151340958238) | `ubuntu-24.04` | `success` | `disabled` | `n/a` | 12 | 4 | 2 | 0 | 1 | 0 | 2 | 1 | 1 |

### 5. PR #531 cold-cache code (broad) — [PR #531](https://github.com/vrknetha/symphony-forge/pull/531), [run 49192490385 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49192490385/attempts/1)

- **Head commit:** `23e79fa33e99cf4294027052deea76b9a59f356c` (`task/FORGE-NOTES-1-CMD`, repo `vrknetha/symphony-forge`)
- **Started at:** `2026-12-14T01:33:31Z` · **Runner:** `ubuntu-24.04`
- **Linked trusted review:** [run 49197688231 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49197688231/attempts/1), job [151347520275](https://github.com/vrknetha/symphony-forge/actions/runs/49197688231/job/151347520275) (`success`), posted `forge-pr-check` commit status: `success`
- **Totals:** `forge.yml` started jobs = **8368s (139.47 runner min)**; with `Review pull request` = **8395s (139.92 runner min)**; elapsed to `tests` = **2790s (46.50 min)**; elapsed to `forge-pr-check` = **2817s (46.95 min)**

| Job | Runner | Result | `uv` cache | npm cache | Job (s) | Checkout (s) | Python + uv (s) | npm cache (s) | Build + install (s) | Selection / combined (s) | Test / review exec (s) | Source builds (log) | Installs (log) |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [docs-check](https://github.com/vrknetha/symphony-forge/actions/runs/49192490385/job/151330711132) | `ubuntu-24.04` | `success` | `miss` | `n/a` | 20 | 7 | 3 | 0 | 0 | 4 (comb.) | 0 | 1 | 1 |
| [test group 1 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49192490385/job/151330838241) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1964 | 10 | 4 | 3 | 0 | 1 | 1938 | 2 | 2 |
| [test group 2 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49192490385/job/151330838274) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1164 | 9 | 4 | 3 | 1 | 3 | 1135 | 2 | 2 |
| [test group 3 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49192490385/job/151330838277) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1214 | 8 | 5 | 3 | 1 | 3 | 1186 | 2 | 2 |
| [test group 4 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49192490385/job/151330838311) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1604 | 6 | 4 | 3 | 1 | 0 | 1583 | 2 | 2 |
| [test group 5 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49192490385/job/151330838267) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1171 | 6 | 3 | 2 | 1 | 1 | 1151 | 2 | 2 |
| [test group 6 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49192490385/job/151330838243) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1228 | 8 | 3 | 1 | 1 | 4 | 1206 | 2 | 2 |
| [tests](https://github.com/vrknetha/symphony-forge/actions/runs/49192490385/job/151347472760) | `ubuntu-24.04` | `success` | `n/a` | `n/a` | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| [Review pull request](https://github.com/vrknetha/symphony-forge/actions/runs/49197688231/job/151347520275) | `ubuntu-24.04` | `success` | `disabled` | `n/a` | 27 | 5 | 5 | 0 | 2 | 0 | 5 | 1 | 1 |

### 6. PR #531 warm-cache code (broad, failed) — [PR #531](https://github.com/vrknetha/symphony-forge/pull/531), [run 49183106336 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49183106336/attempts/1)

- **Head commit:** `547faa0a1a4f00a179bcd9833295ccb759d39c39` (`task/FORGE-NOTES-1-CMD`, repo `vrknetha/symphony-forge`)
- **Started at:** `2026-12-14T00:09:25Z` · **Runner:** `ubuntu-24.04`
- **Linked trusted review:** [run 49186668391 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49186668391/attempts/1), job [151311847502](https://github.com/vrknetha/symphony-forge/actions/runs/49186668391/job/151311847502) (`success`), posted `forge-pr-check` commit status: `success`
- **Totals:** `forge.yml` started jobs = **8977s (149.62 runner min)**; with `Review pull request` = **9000s (150.00 runner min)**; elapsed to `tests` = **1914s (31.90 min)**; elapsed to `forge-pr-check` = **1938s (32.30 min)**

| Job | Runner | Result | `uv` cache | npm cache | Job (s) | Checkout (s) | Python + uv (s) | npm cache (s) | Build + install (s) | Selection / combined (s) | Test / review exec (s) | Source builds (log) | Installs (log) |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [docs-check](https://github.com/vrknetha/symphony-forge/actions/runs/49183106336/job/151300424008) | `ubuntu-24.04` | `success` | `hit` | `n/a` | 21 | 6 | 5 | 0 | 0 | 3 (comb.) | 0 | 1 | 1 |
| [test group 1 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49183106336/job/151300563139) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1505 | 5 | 2 | 1 | 1 | 1 | 1490 | 2 | 2 |
| [test group 2 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49183106336/job/151300563129) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1880 | 5 | 3 | 1 | 1 | 1 | 1864 | 2 | 2 |
| [test group 3 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49183106336/job/151300563158) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1259 | 5 | 2 | 1 | 1 | 2 | 1243 | 2 | 2 |
| [test group 4 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49183106336/job/151300563115) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1219 | 8 | 5 | 3 | 1 | 3 | 1190 | 2 | 2 |
| [test group 5 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49183106336/job/151300563164) | `ubuntu-24.04` | `failure` | `hit` | `hit` | 1530 | 7 | 3 | 3 | 1 | 1 | 1507 | 2 | 2 |
| [test group 6 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49183106336/job/151300563127) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1558 | 6 | 3 | 2 | 1 | 0 | 1540 | 2 | 2 |
| [tests](https://github.com/vrknetha/symphony-forge/actions/runs/49183106336/job/151311782776) | `ubuntu-24.04` | `failure` | `n/a` | `n/a` | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| [Review pull request](https://github.com/vrknetha/symphony-forge/actions/runs/49186668391/job/151311847502) | `ubuntu-24.04` | `success` | `disabled` | `n/a` | 23 | 5 | 3 | 0 | 1 | 0 | 3 | 1 | 1 |

### 7. Version bump cold-cache (failed) — [PR #540](https://github.com/vrknetha/symphony-forge/pull/540), [run 49176071364 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49176071364/attempts/1)

- **Head commit:** `d3d11cf1079adb0173cc89fa0031eba8c6103440` (`fix/forge-reports-v1-2-61-and-has-no-v1-2-62`, repo `vrknetha/symphony-forge`)
- **Started at:** `2026-12-13T23:01:26Z` · **Runner:** `ubuntu-24.04`
- **Linked trusted review:** [run 49179455059 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49179455059/attempts/1), job [151288595268](https://github.com/vrknetha/symphony-forge/actions/runs/49179455059/job/151288595268) (`success`), posted `forge-pr-check` commit status: `success`
- **Totals:** `forge.yml` started jobs = **8279s (137.98 runner min)**; with `Review pull request` = **8305s (138.42 runner min)**; elapsed to `tests` = **1931s (32.18 min)**; elapsed to `forge-pr-check` = **1958s (32.63 min)**

| Job | Runner | Result | `uv` cache | npm cache | Job (s) | Checkout (s) | Python + uv (s) | npm cache (s) | Build + install (s) | Selection / combined (s) | Test / review exec (s) | Source builds (log) | Installs (log) |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [docs-check](https://github.com/vrknetha/symphony-forge/actions/runs/49176071364/job/151277773037) | `ubuntu-24.04` | `success` | `miss` | `n/a` | 15 | 5 | 3 | 0 | 0 | 1 (comb.) | 0 | 1 | 1 |
| [test group 1 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49176071364/job/151277873407) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1230 | 8 | 3 | 1 | 1 | 3 | 1210 | 2 | 2 |
| [test group 2 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49176071364/job/151277873465) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1125 | 7 | 4 | 1 | 0 | 3 | 1105 | 2 | 2 |
| [test group 3 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49176071364/job/151277873395) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1904 | 6 | 2 | 1 | 1 | 2 | 1887 | 2 | 2 |
| [test group 4 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49176071364/job/151277873426) | `ubuntu-24.04` | `failure` | `hit` | `hit` | 1232 | 8 | 3 | 1 | 1 | 4 | 1210 | 2 | 2 |
| [test group 5 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49176071364/job/151277873418) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1239 | 8 | 5 | 4 | 0 | 2 | 1212 | 2 | 2 |
| [test group 6 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49176071364/job/151277873481) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1529 | 6 | 3 | 2 | 1 | 2 | 1508 | 2 | 2 |
| [tests](https://github.com/vrknetha/symphony-forge/actions/runs/49176071364/job/151288537474) | `ubuntu-24.04` | `failure` | `n/a` | `n/a` | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| [Review pull request](https://github.com/vrknetha/symphony-forge/actions/runs/49179455059/job/151288595268) | `ubuntu-24.04` | `success` | `disabled` | `n/a` | 26 | 5 | 4 | 0 | 2 | 0 | 4 | 1 | 1 |

### 8. Workflow-file fix warm-cache (6g fast) — [PR #541](https://github.com/vrknetha/symphony-forge/pull/541), [run 49179992531 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49179992531/attempts/1)

- **Head commit:** `382d5fd0250c3db579e51cb38deb07feb9ea20fa` (`fix/the-default-branch-fails-these-tests-tes-25`, repo `vrknetha/symphony-forge`)
- **Started at:** `2026-12-13T23:39:00Z` · **Runner:** `ubuntu-24.04`
- **Linked trusted review:** [run 49180138230 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49180138230/attempts/1), job [151290795954](https://github.com/vrknetha/symphony-forge/actions/runs/49180138230/job/151290795954) (`success`), posted `forge-pr-check` commit status: `success`
- **Totals:** `forge.yml` started jobs = **337s (5.62 runner min)**; with `Review pull request` = **359s (5.98 runner min)**; elapsed to `tests` = **82s (1.37 min)**; elapsed to `forge-pr-check` = **104s (1.73 min)**

| Job | Runner | Result | `uv` cache | npm cache | Job (s) | Checkout (s) | Python + uv (s) | npm cache (s) | Build + install (s) | Selection / combined (s) | Test / review exec (s) | Source builds (log) | Installs (log) |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [docs-check](https://github.com/vrknetha/symphony-forge/actions/runs/49179992531/job/151290331037) | `ubuntu-24.04` | `success` | `hit` | `n/a` | 14 | 4 | 3 | 0 | 0 | 3 (comb.) | 0 | 1 | 1 |
| [test group 1 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49179992531/job/151290415581) | `ubuntu-24.04` | `success` | `hit` | `hit` | 49 | 6 | 3 | 1 | 1 | 2 | 30 | 3 | 3 |
| [test group 2 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49179992531/job/151290415504) | `ubuntu-24.04` | `success` | `hit` | `hit` | 55 | 9 | 4 | 3 | 1 | 3 | 28 | 3 | 3 |
| [test group 3 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49179992531/job/151290415550) | `ubuntu-24.04` | `success` | `hit` | `hit` | 52 | 7 | 3 | 1 | 1 | 2 | 33 | 3 | 3 |
| [test group 4 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49179992531/job/151290415582) | `ubuntu-24.04` | `success` | `hit` | `hit` | 52 | 5 | 4 | 2 | 1 | 0 | 35 | 3 | 3 |
| [test group 5 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49179992531/job/151290415583) | `ubuntu-24.04` | `success` | `hit` | `hit` | 56 | 9 | 5 | 3 | 1 | 4 | 26 | 3 | 3 |
| [test group 6 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49179992531/job/151290415546) | `ubuntu-24.04` | `success` | `hit` | `hit` | 54 | 5 | 9 | 2 | 1 | 1 | 29 | 3 | 3 |
| [tests](https://github.com/vrknetha/symphony-forge/actions/runs/49179992531/job/151290735499) | `ubuntu-24.04` | `success` | `n/a` | `n/a` | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| [Review pull request](https://github.com/vrknetha/symphony-forge/actions/runs/49180138230/job/151290795954) | `ubuntu-24.04` | `success` | `disabled` | `n/a` | 22 | 5 | 3 | 0 | 1 | 0 | 3 | 1 | 1 |

### 9. Single test-file fix warm-cache (6g fast) — [PR #539](https://github.com/vrknetha/symphony-forge/pull/539), [run 49163171220 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49163171220/attempts/1)

- **Head commit:** `d3771076d2035f49546310521ecdbc2a4be99b88` (`fix/the-default-branch-fails-these-tests-tes-24`, repo `vrknetha/symphony-forge`)
- **Started at:** `2026-12-13T21:00:21Z` · **Runner:** `ubuntu-24.04`
- **Linked trusted review:** [run 49163365499 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/49163365499/attempts/1), job [151237184486](https://github.com/vrknetha/symphony-forge/actions/runs/49163365499/job/151237184486) (`success`), posted `forge-pr-check` commit status: `success`
- **Totals:** `forge.yml` started jobs = **390s (6.50 runner min)**; with `Review pull request` = **406s (6.77 runner min)**; elapsed to `tests` = **100s (1.67 min)**; elapsed to `forge-pr-check` = **117s (1.95 min)**

| Job | Runner | Result | `uv` cache | npm cache | Job (s) | Checkout (s) | Python + uv (s) | npm cache (s) | Build + install (s) | Selection / combined (s) | Test / review exec (s) | Source builds (log) | Installs (log) |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [docs-check](https://github.com/vrknetha/symphony-forge/actions/runs/49163171220/job/151236592219) | `ubuntu-24.04` | `success` | `hit` | `n/a` | 14 | 5 | 3 | 0 | 0 | 3 (comb.) | 0 | 1 | 1 |
| [test group 1 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49163171220/job/151236691446) | `ubuntu-24.04` | `success` | `hit` | `hit` | 73 | 8 | 4 | 3 | 0 | 1 | 51 | 3 | 3 |
| [test group 2 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49163171220/job/151236691426) | `ubuntu-24.04` | `success` | `hit` | `hit` | 67 | 7 | 5 | 3 | 1 | 3 | 42 | 3 | 3 |
| [test group 3 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49163171220/job/151236691503) | `ubuntu-24.04` | `success` | `hit` | `hit` | 65 | 9 | 6 | 3 | 1 | 3 | 35 | 2 | 3 |
| [test group 4 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49163171220/job/151236691477) | `ubuntu-24.04` | `success` | `hit` | `hit` | 58 | 6 | 4 | 3 | 1 | 1 | 36 | 3 | 3 |
| [test group 5 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49163171220/job/151236691453) | `ubuntu-24.04` | `success` | `hit` | `hit` | 55 | 5 | 3 | 1 | 1 | 2 | 39 | 3 | 3 |
| [test group 6 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/49163171220/job/151236691466) | `ubuntu-24.04` | `success` | `hit` | `hit` | 54 | 6 | 4 | 2 | 1 | 2 | 32 | 3 | 3 |
| [tests](https://github.com/vrknetha/symphony-forge/actions/runs/49163171220/job/151237133232) | `ubuntu-24.04` | `success` | `n/a` | `n/a` | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| [Review pull request](https://github.com/vrknetha/symphony-forge/actions/runs/49163365499/job/151237184486) | `ubuntu-24.04` | `success` | `disabled` | `n/a` | 16 | 4 | 1 | 0 | 0 | 0 | 4 | 1 | 1 |

### 10. Template/docs PR #474 (shared-input, 6g) — [PR #474](https://github.com/vrknetha/symphony-forge/pull/474), [run 48921215417 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/48921215417/attempts/1)

- **Head commit:** `d99806781a968696087e1b7bcf23a3dc705e072f` (`task/FORGE-HEAVYMERGES-1-GUIDE`, repo `vrknetha/symphony-forge`)
- **Started at:** `2026-12-12T02:46:40Z` · **Runner:** `ubuntu-24.04`
- **Linked trusted review:** [run 48923706272 attempt 1](https://github.com/vrknetha/symphony-forge/actions/runs/48923706272/attempts/1), job [150468879829](https://github.com/vrknetha/symphony-forge/actions/runs/48923706272/job/150468879829) (`success`), posted `forge-pr-check` commit status: `success`
- **Totals:** `forge.yml` started jobs = **7023s (117.05 runner min)**; with `Review pull request` = **7041s (117.35 runner min)**; elapsed to `tests` = **1527s (25.45 min)**; elapsed to `forge-pr-check` = **1547s (25.78 min)**

| Job | Runner | Result | `uv` cache | npm cache | Job (s) | Checkout (s) | Python + uv (s) | npm cache (s) | Build + install (s) | Selection / combined (s) | Test / review exec (s) | Source builds (log) | Installs (log) |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [docs-check](https://github.com/vrknetha/symphony-forge/actions/runs/48921215417/job/150460615350) | `ubuntu-24.04` | `success` | `hit` | `n/a` | 14 | 6 | 3 | 0 | 0 | 2 (comb.) | 0 | 1 | 1 |
| [test group 1 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/48921215417/job/150460704403) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1502 | 7 | 6 | 2 | 1 | 7 | 1472 | 2 | 2 |
| [test group 2 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/48921215417/job/150460704405) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1103 | 9 | 5 | 3 | 1 | 3 | 1073 | 2 | 2 |
| [test group 3 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/48921215417/job/150460704436) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1143 | 10 | 6 | 3 | 1 | 4 | 1110 | 2 | 2 |
| [test group 4 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/48921215417/job/150460704503) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1118 | 9 | 4 | 1 | 2 | 2 | 1094 | 2 | 2 |
| [test group 5 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/48921215417/job/150460704451) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1112 | 9 | 3 | 1 | 1 | 3 | 1089 | 2 | 2 |
| [test group 6 of 6](https://github.com/vrknetha/symphony-forge/actions/runs/48921215417/job/150460704393) | `ubuntu-24.04` | `success` | `hit` | `hit` | 1028 | 5 | 5 | 1 | 1 | 3 | 1009 | 2 | 2 |
| [tests](https://github.com/vrknetha/symphony-forge/actions/runs/48921215417/job/150468833028) | `ubuntu-24.04` | `success` | `n/a` | `n/a` | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| [Review pull request](https://github.com/vrknetha/symphony-forge/actions/runs/48923706272/job/150468879829) | `ubuntu-24.04` | `success` | `disabled` | `n/a` | 18 | 5 | 3 | 0 | 1 | 0 | 4 | 1 | 1 |
