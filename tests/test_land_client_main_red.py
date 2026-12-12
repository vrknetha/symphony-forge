"""forge land holds a client PR only when every named JS case fails on main."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import patient, prepared_npm_environment
from test_close import STORY_DOC, approve_story
from test_close import env as env
from test_land import ITEM, RUNS, _agent, _fix, _queue, _runs, _workers, land
from test_land_checks import GREEN, LINK, RED, _failing
from test_story import worktree

pytestmark = pytest.mark.platform
STORY = "FORGE-PRTEST-1"

TEST_COMMAND = "npm ci --no-audit --no-fund && npm test -- --shard={group}/{groups} " \
    "--outputFile.json=artifacts/vitest-override.json"
MATCHING = {"alpha": "red", "beta": "red", "playwright": "red"}


def _state(alpha: str, beta: str, playwright: str) -> str:
    return json.dumps({"projects": {"alpha": alpha, "beta": beta}, "playwright": playwright}) + "\n"


def _client_files(env, main_state: str, test_command: str, monkeypatch) -> None:
    repo = env.repo
    package = {"name": "forge-main-red-client", "private": True, "type": "module",
               "scripts": {"test": "node scripts/test.mjs"},
               "devDependencies": {"@playwright/test": "1.64.0", "vitest": "3.2.4"}}
    repo.write("package.json", json.dumps(package) + "\n")
    repo.write(".gitignore", "node_modules/\nartifacts/\n")
    repo.write("state.json", main_state)
    repo.write("vitest.config.mjs", '''export default {
  test: {
    reporters: ["default", ["junit", { outputFile: "artifacts/vitest-config.xml" }], "json"],
    // A reporter-local outputFile takes precedence over --outputFile.json.
    outputFile: { json: "artifacts/vitest-config.json" },
    projects: [
      { test: { name: "alpha", include: ["tests/vitest/project-case.test.mjs"],
                setupFiles: ["tests/vitest/alpha.mjs"] } },
      { test: { name: "beta", include: ["tests/vitest/project-case.test.mjs"],
                setupFiles: ["tests/vitest/beta.mjs"] } },
      { test: { name: "plain", include: ["tests/vitest/pass-*.test.mjs",
                                         "tests/vitest/plan-proof.test.mjs"] } },
    ],
  },
};
''')
    repo.write("playwright.config.mjs", '''import { fileURLToPath } from "node:url";

export default {
  testDir: "./tests/browser",
  reporter: [["json", {
    outputFile: fileURLToPath(new URL("./artifacts/playwright-config.json", import.meta.url)),
  }]],
};
''')
    repo.write("tests/vitest/alpha.mjs", 'globalThis.forgeProject = "alpha";\n')
    repo.write("tests/vitest/beta.mjs", 'globalThis.forgeProject = "beta";\n')
    repo.write("tests/vitest/project-case.test.mjs", '''import { expect, test } from "vitest";
import { readFileSync } from "node:fs";

test("the shared project case", () => {
  const state = JSON.parse(readFileSync("state.json", "utf8"));
  expect(state.projects[globalThis.forgeProject]).toBe("green");
});
''')
    repo.write("tests/vitest/pass-2.test.mjs", 'import { expect, test } from "vitest";\n'
               'test("second group is healthy", () => expect(true).toBe(true));\n')
    repo.write("tests/vitest/pass-3.test.mjs", 'import { expect, test } from "vitest";\n'
               'test("third group is healthy", () => expect(true).toBe(true));\n')
    repo.write("tests/vitest/plan-proof.test.mjs", 'import { expect, test } from "vitest";\n'
               'import { readFileSync } from "node:fs";\n'
               'test("the saved item is readable", () => {\n'
               '  const item = JSON.parse(readFileSync("saved-item.json", "utf8"));\n'
               '  expect(item.name).toBe("saved basket");\n'
               '});\n')
    repo.write("saved-item.json", '{"name":"saved basket"}\n')
    repo.write("tests/browser/fail.spec.mjs", '''import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

test("the browserless saved item assertion", () => {
  expect(JSON.parse(readFileSync("state.json", "utf8")).playwright).toBe("green");
});
''')
    repo.write("tests/browser/pass.spec.mjs", '''import { expect, test } from "@playwright/test";

test("the browserless passing assertion", () => expect(true).toBe(true));
''')
    repo.write("scripts/test.mjs", '''import { appendFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { execFileSync } from "node:child_process";

const args = process.argv.slice(2);
const shard = args.find((value) => value.startsWith("--shard="))?.slice(8) ?? "1/1";
const [groupText, groupsText] = shard.split("/");
const group = Number(groupText);
const groups = Number(groupsText);
const proof = process.env.FORGE_NOTE_PROOF_RESULTS === "1";
const all = proof && group === 1;
const selected = all ? [] : group === 1
  ? ["tests/vitest/project-case.test.mjs"]
  : group === 2 ? ["tests/vitest/pass-2.test.mjs"] : ["tests/vitest/pass-3.test.mjs"];
const browser = all ? ["tests/browser/fail.spec.mjs", "tests/browser/pass.spec.mjs"]
  : group === 2 ? ["tests/browser/fail.spec.mjs"]
  : group === 3 ? ["tests/browser/pass.spec.mjs"] : [];
const output = args.find((value) => value.startsWith("--outputFile.json="));
const vitestArgs = ["node_modules/vitest/vitest.mjs", "run", ...selected, "--shard=1/1"];
if (output && group === 1) vitestArgs.push(output);
const browserArgs = ["node_modules/@playwright/test/cli.js", "test", ...browser,
                     "--config=playwright.config.mjs", "--shard=1/1"];
const run = (command, commandArgs) => spawnSync(process.execPath, [command, ...commandArgs],
  { stdio: "inherit" }).status ?? 1;
const vitest = run(vitestArgs[0], vitestArgs.slice(1));
let playwright = null;
if (!vitest) playwright = run(browserArgs[0], browserArgs.slice(1));
const receipt = {
  branch: execFileSync("git", ["branch", "--show-current"], { encoding: "utf8" }).trim(),
  group, groups, proof, unsharded: all, vitest, playwright,
};
if (process.env.CLIENT_TEST_RECEIPTS)
  appendFileSync(process.env.CLIENT_TEST_RECEIPTS, JSON.stringify(receipt) + "\\n");
process.exit(vitest || playwright || 0);
''')
    npm = shutil.which("npm")
    assert npm, "The client runner regression requires npm."
    for name in list(os.environ):
        if name.lower().startswith("npm_config_"):
            monkeypatch.delenv(name)
    monkeypatch.delenv("PW_TEST_REPORTER", raising=False)
    # This Playwright override takes precedence over the config-file reporter's path.
    monkeypatch.delenv("PLAYWRIGHT_JSON_OUTPUT_FILE", raising=False)
    for name, value in prepared_npm_environment(env.tmp).items():
        monkeypatch.setenv(name, value)
    for kind in ("user", "global"):
        config_file = env.tmp / f"main-red-npm-{kind}.rc"
        config_file.write_text("", encoding="utf-8")
        monkeypatch.setenv(f"NPM_CONFIG_{kind.upper()}CONFIG", config_file.as_posix())
    installed = subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=repo.path,
                               capture_output=True, text=True, timeout=240)
    assert installed.returncode == 0, installed.stdout + installed.stderr
    config = (repo.path / "forge.toml").read_text("utf-8")
    config += (f'\ntest_place = "ci"\ngroups = 3\n'
               f"test = {json.dumps(test_command)}\nfast_test = {json.dumps(test_command)}\n")
    repo.write("forge.toml", config)
    repo.git("add", "-A")
    repo.git("commit", "--allow-empty", "-q", "-m", "Add the pinned client test runners")
    repo.git("push", "-q", "origin", "main")


def _case_report(output: str) -> dict:
    line = next((line for line in output.splitlines() if "Forge test cases: " in line), "")
    assert line, output
    return json.loads(line.split("Forge test cases: ", 1)[1])


def _run_group(repo, branch: Path, group: int, monkeypatch, *, plan_proof: bool = False):
    with monkeypatch.context() as ci:
        ci.setenv("GITHUB_ACTIONS", "true")
        ci.setenv("GITHUB_EVENT_NAME", "pull_request")
        ci.setenv("FORGE_PR_SHARED_INPUTS", "true")
        ci.setenv("FORGE_GROUP", str(group))
        ci.setenv("FORGE_GROUPS", "3")
        if plan_proof:
            ci.setenv("GITHUB_HEAD_REF", "task/SHOP-T1")
        else:
            ci.delenv("GITHUB_HEAD_REF", raising=False)
        return repo.forge("test", "--change", cwd=branch, timeout=300)


def _actions_log(group: int, output: str) -> str:
    stamp = "2026-12-12T10:00:00.0000000Z "
    prefix = f"test group {group} of 3\tRun tests\t{stamp}"
    lines = [prefix + line for line in output.splitlines()]
    lines.extend(prefix + f"Actions output tail {line}" for line in range(50))
    return "\n".join(lines) + "\n"


def _receipts(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()] if path.exists() else []


def _check_playwright_report(branch: Path, output: str) -> None:
    path = branch / "artifacts/playwright-config.json"
    assert path.is_file(), output
    contents = path.read_text("utf-8")
    assert "the browserless saved item assertion" in contents, contents
    assert json.loads(contents)["stats"]["unexpected"] == 1, contents


def _task_plan_proof(env, monkeypatch, reports_path: Path) -> None:
    repo = env.repo
    approve_story(repo, STORY_DOC)
    story = worktree(repo, "story/SHOP")
    notes = story / "plans/SHOP.read.md"
    header = notes.read_text("utf-8").partition("\n## Round 1")[0]
    notes.write_text(header + "\n\n## Owner decisions\n\n"
                     "1. A test must prove that the saved item can be read.\n"
                     "   Disposition: keep - must prove T1: read the saved item in the test run\n\n"
                     "## Round 1\n\nNo findings.\n", encoding="utf-8")
    repo.git("add", "plans/SHOP.read.md", cwd=story)
    repo.git("commit", "-q", "-m", "Assign the runner proof", cwd=story)
    repo.git("merge", "-q", "--ff-only", "story/SHOP")
    repo.git("push", "-q", "origin", "main")
    started = repo.forge("task", "start", "SHOP/T1")
    assert started.returncode == 0, started.stdout + started.stderr
    branch = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    env.repo.git("commit", "--allow-empty", "-q", "-m", "Name the plan test", "-m",
                 "Proof list:\n- 1: `tests/vitest/plan-proof.test.mjs::the saved item is readable` "
                 "(new; closest none; proves a saved item can be read)\n"
                 "- note 1: `tests/vitest/plan-proof.test.mjs::the saved item is readable`\n",
                 cwd=branch)
    result = _run_group(env.repo, branch, 1, monkeypatch, plan_proof=True)
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    report = _case_report(output)
    assert report["complete"] is True and report["unsharded"] is True, report
    assert any(case[0] == "playwright" and "browserless saved item assertion" in case[3]
               for case in report["failed"]), report
    assert "Done-when proof:" not in output, output
    results = (env.repo.path / ".git/forge/test-results-SHOP-T1.txt").read_text("utf-8")
    assert any(line.startswith("passed tests/vitest/plan-proof.test.mjs::")
               and "the saved item is readable" in line for line in results.splitlines()), results
    assert "tests/vitest/plan-proof.test.mjs::the saved item is readable failed" not in output
    assert (branch / "artifacts/vitest-config.xml").is_file()
    assert (branch / "artifacts/vitest-override.json").is_file(), output
    _check_playwright_report(branch, output)
    assert any(row["branch"] == "task/SHOP-T1" and row["proof"] and row["unsharded"]
               for row in _receipts(reports_path))


@pytest.mark.timeout(900)
@pytest.mark.parametrize("case", ["matches", "partial", "projects", "missing-report",
                                  "other-check", "fixed-main"], ids=["all-match", "partial-match",
                                                                       "project-identity", "missing-report",
                                                                       "unrelated-check", "fixed-layout"])
def test_2_client_failures_hold_only_when_main_matches_every_case(land, case, monkeypatch):
    # Test audit:
    # 1. Contract: land holds only when every actual Vitest or Playwright failure, including its
    #    project identity, is named and reproduced by the configured default-branch test script.
    # 2. Regression: a missing report, an extra main failure, a matching title from another
    #    project, or an unrelated failed job is mistaken for proof; a different shard layout
    #    replays only the pull request's failed groups.
    # 3. Choice: new; closest tests/test_land_main_red.py::test_2_unexplained_checks_go_to_the_builder,
    #    which covers pytest reports but not real JS runners, project identity, or shard replay.
    # 4. No production seam: invoke forge test --change and forge land with actual pinned runners;
    #    only GitHub's check and log delivery is stubbed.
    repo = land.repo
    receipts_path = land.tmp / "client-test-receipts.jsonl"
    monkeypatch.setenv("CLIENT_TEST_RECEIPTS", receipts_path.as_posix())
    proof_state = _state("green", "green", "red")
    main_state = {
        "partial": _state("red", "red", "green"),
        "projects": _state("green", "red", "red"),
    }.get(case, _state(**MATCHING))
    main_command = TEST_COMMAND.replace("{group}/{groups}", "{group}/3") if case == "fixed-main" else TEST_COMMAND
    _client_files(land, main_state, main_command, monkeypatch)

    if case == "matches":
        # The plan run proves a passing named Vitest case and reports an unrelated Playwright
        # failure in the same unsharded runner invocation.
        land.commit(repo.path, "state.json", proof_state, "Make the plan test pass")
        repo.git("push", "-q", "origin", "main")
        _task_plan_proof(land, monkeypatch, receipts_path)
        land.commit(repo.path, "state.json", _state(**MATCHING), "Restore the matching main failures")
        repo.git("push", "-q", "origin", "main")

    _agent(land)
    settings_change = {"done_when": "The full test command in forge.toml uses dynamic groups"}
    status = "waiting for checks" if case == "matches" else "working"
    first = _fix(land, status, worked=True, **(settings_change if case == "fixed-main" else {}))
    pr_state = _state("red", "green", "red") if case in ("partial", "projects") else _state(**MATCHING)
    land.commit(first, "state.json", pr_state, "Set pull request test outcomes")
    if case == "fixed-main":
        config = (first / "forge.toml").read_text("utf-8")
        config = config.replace("--shard={group}/3", "--shard={group}/{groups}")
        land.commit(first, "forge.toml", config, "Use dynamic pull request groups")

    if case == "matches":
        # The matching Vitest and Playwright cases wait on one shared repair for both branches.
        second = land.tmp / "repo-fix-second-change"
        repo.git("worktree", "add", "-q", "-b", "fix/second-change", str(second))
        state = {"branch": "fix/second-change", "status": "waiting for checks", "kind": "fix",
                 "why": "Add a second greeting", "done_when": "The second greeting is ready"}
        land.commit(second, ".factory/fixes/second-change.json", json.dumps(state), "Start second fix")
        land.commit(second, "second.py", "x = 2\n", "Worker round\n\nProof list:\n"
                    f"- Done when: check: {state['done_when']}\n")

    # Group one fails in Vitest. Group two passes Vitest, then fails in a browserless Playwright
    # assertion. Group three passes both runners. Each log below is actual Forge CLI output.
    outputs = [_run_group(repo, first, group, monkeypatch) for group in (1, 2)]
    assert outputs[0].returncode == 1, outputs[0].stdout + outputs[0].stderr
    assert "the shared project case" in outputs[0].stdout
    assert "browserless saved item assertion" not in outputs[0].stdout
    assert outputs[1].returncode == 1, outputs[1].stdout + outputs[1].stderr
    assert "browserless saved item assertion" in outputs[1].stdout
    _check_playwright_report(first, outputs[1].stdout + outputs[1].stderr)
    passing = _run_group(repo, first, 3, monkeypatch)
    assert passing.returncode == 0, passing.stdout + passing.stderr
    assert (first / "artifacts/vitest-override.json").is_file(), outputs[0].stdout + outputs[0].stderr
    assert (first / "artifacts/vitest-config.xml").is_file()
    assert (first / "artifacts/vitest-config.json").is_file()
    pr_reports = [_case_report(outputs[group - 1].stdout + outputs[group - 1].stderr)
                  for group in (1, 2)]
    assert all(report["complete"] for report in pr_reports), pr_reports
    if case == "projects":
        alpha = next(row for row in pr_reports[0]["failed"]
                     if row[0] == "vitest" and row[1].split(" @ ", 1)[0] == "alpha")
        assert alpha[2:] == ["tests/vitest/project-case.test.mjs", "the shared project case"], alpha
        assert not any(row[0] == "vitest" and row[1].split(" @ ", 1)[0] == "beta"
                       for row in pr_reports[0]["failed"])

    group_one_log = _actions_log(1, outputs[0].stdout + outputs[0].stderr)
    group_two_log = _actions_log(2, outputs[1].stdout + outputs[1].stderr)
    if case == "missing-report":
        group_one_log = "\n".join(line for line in group_one_log.splitlines()
                                    if "Forge test cases: " not in line) + "\n"
    checks = [
        ("tests", LINK.format(9), "Process exited with code 1\n"),
        ("test group 1 of 3", LINK.format(10), group_one_log),
        ("test group 2 of 3", LINK.format(11), group_two_log),
    ]
    if case == "other-check":
        checks.append(("lint", LINK.format(12), "lint failed\n"))
    if case in ("matches", "fixed-main"):
        land.gh.respond(*RUNS, stdout=_runs(RED)[0])
    else:
        _queue(land, RUNS, *_runs(RED, GREEN))
    if case == "matches":
        _failing(land, *checks, attempts=())
        # Multi-item land starts Python children directly, bypassing the launcher's idle load reading.
        patient(lambda: (repo.bin / "sitecustomize.py").write_text(
            "import os\nif hasattr(os, 'getloadavg'):\n"
            "    os.getloadavg = lambda: (0.0, 0.0, 0.0)\n", encoding="utf-8"))
        done = repo.forge("land", ITEM, "second-change")
        assert done.returncode == 0, done.stdout + done.stderr
        first_state = json.loads((first / ".factory/fixes/tidy-readme.json").read_text("utf-8"))
        second_state = json.loads((second / ".factory/fixes/second-change.json").read_text("utf-8"))
        assert "waits for" in done.stdout, done.stdout
        assert first_state["main_red_fix"] == second_state["main_red_fix"]
        repairs = [name for name in repo.git("branch", "--list", "fix/*", "--format=%(refname:short)").splitlines()
                   if name not in {"fix/tidy-readme", "fix/second-change"}]
        assert repairs == [f"fix/{first_state['main_red_fix']}"]
        main_receipts = [row for row in _receipts(receipts_path) if not row["branch"]]
        assert [row["group"] for row in main_receipts] == [1, 2, 1, 2], main_receipts
        assert [(row["vitest"], row["playwright"]) for row in main_receipts] == [
            (1, None), (0, 1), (1, None), (0, 1)], main_receipts
    else:
        _failing(land, *checks)
        before = len([row for row in _receipts(receipts_path) if not row["branch"]])
        done = repo.forge("land", ITEM)
        assert done.returncode == 0, done.stdout + done.stderr
        if case == "fixed-main":
            assert "waits for" in done.stdout, done.stdout
            main_receipts = [row for row in _receipts(receipts_path) if not row["branch"]]
            assert [row["group"] for row in main_receipts[before:]] == [1, 2, 3], main_receipts
            assert [(row["vitest"], row["playwright"]) for row in main_receipts[before:]] == [
                (1, None), (0, 1), (0, 0)], main_receipts
        else:
            after = len([row for row in _receipts(receipts_path) if not row["branch"]])
            if case in ("partial", "projects"):
                assert "waits for" not in done.stdout, done.stdout
                assert len(_workers(land)) == 1
                main_receipts = [row for row in _receipts(receipts_path) if not row["branch"]]
                assert [row["group"] for row in main_receipts[before:]] == [1, 2], main_receipts
                expected = [(1, None), (0, 0)] if case == "partial" else [(1, None), (0, 1)]
                assert [(row["vitest"], row["playwright"]) for row in main_receipts[before:]] == expected, main_receipts
            else:
                assert "waits for" not in done.stdout, done.stdout
                assert len(_workers(land)) == 1
                assert after == before, _receipts(receipts_path)
