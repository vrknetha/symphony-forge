"""Jest test runs report per-case results for plan read-note proof and failure summaries."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from test_close import STORY_DOC, approve_story
from test_close import env as env  # noqa: F401 -- pytest fixture
from test_story import worktree

STORY = "FIX-JEST-PROOF-CAPTURE"
pytestmark = pytest.mark.platform


def test_1_jest_reporter_captures_plan_note_proof_and_failures(env, monkeypatch):
    # Test audit:
    # 1. Contract: node_workers.cjs captures Jest cases for subfolder suites (e.g.
    #    mobile/__tests__/next-screen.test.ts) across both @jest/core ReporterDispatcher
    #    (preserving project-configured reporters without CLI override) and CLI --reporters
    #    fallback, skips --changedSince when FORGE_NOTE_PROOF_RESULTS=1, handles Jest's real
    #    TestScheduler lifecycle (where results.success is still false during onRunComplete),
    #    and feeds passed/skipped/failed/absent outcomes into both `forge test --change` and
    #    `forge close` proof checks and Failed tests.
    # 2. Regression: checking unfinished results.success during onRunComplete marks every
    #    passing/skipped run incomplete; omitting Jest from node_workers.cjs/fullrun.py leaves
    #    passing Jest read-note proof tests reported as "did not run" (#800); passing
    #    --reporters when ReporterDispatcher is available overrides jest.config.js reporters.
    # 3. Choice: new; closest tests/test_sharded_js_plan_proof.py covers only Vitest and Playwright,
    #    never Jest's ReporterDispatcher / --reporters protocol or fasttest.close_tests's Jest branch.
    # 4. No production seam: runs real `forge test --change` and `forge close` with the real
    #    node_workers.cjs preload and a third-party-edge Node `jest` CLI script.
    assert shutil.which("node"), "This test requires Node.js"
    repo = env.repo
    repo.write("mobile/node_modules/@jest/core/build/ReporterDispatcher.js", """class ReporterDispatcher {
  constructor() { this._reporters = []; }
  register(reporter) { this._reporters.push(reporter); }
  onRunStart(results, options) {
    for (const r of this._reporters) if (typeof r.onRunStart === "function") r.onRunStart(results, options);
  }
  onRunComplete(contexts, results) {
    for (const r of this._reporters) if (typeof r.onRunComplete === "function") r.onRunComplete(contexts, results);
  }
}
module.exports = { default: ReporterDispatcher };
""")
    repo.write("mobile/node_modules/jest/bin/jest.js", """const fs = require("node:fs");
const path = require("node:path");
const args = process.argv.slice(2);
const mode = process.env.JEST_PROOF_MODE || "passed";
const assertions = mode === "absent" ? [] : [{
  ancestorTitles: ["NextScreen"],
  title: "renders next screen",
  fullName: "NextScreen renders next screen",
  status: mode === "passed" ? "passed" : mode === "failed" ? "failed" : "pending",
}];
const testResults = mode === "absent" ? [] : [{
  testFilePath: path.resolve("mobile/__tests__/next-screen.test.ts"),
  testResults: assertions,
}];
// Real Jest TestScheduler initializes success=false and only updates it AFTER onRunComplete.
const aggregated = {
  wasInterrupted: false,
  numRuntimeErrorTestSuites: 0,
  numFailedTestSuites: mode === "failed" ? 1 : 0,
  numFailedTests: mode === "failed" ? 1 : 0,
  success: false,
  testResults,
};
let projectReporterRan = false;
const hasCliReporters = args.some(a => a === "--reporters" || a.startsWith("--reporters="));
const Dispatcher = require("@jest/core/build/ReporterDispatcher").default;
const dispatcher = new Dispatcher();
if (!hasCliReporters) {
  dispatcher.register({
    onRunComplete() { projectReporterRan = true; },
  });
} else {
  for (let i = 0; i < args.length; i++) {
    const value = args[i] === "--reporters" ? args[++i]
      : args[i].startsWith("--reporters=") ? args[i].slice("--reporters=".length) : "";
    if (value && value !== "default") {
      const Reporter = require(value);
      dispatcher.register(new Reporter({}, {}));
    }
  }
}
dispatcher.onRunStart(aggregated, {});
dispatcher.onRunComplete(new Set(), aggregated);
if (process.env.JEST_ARGS_LOG) {
  fs.writeFileSync(process.env.JEST_ARGS_LOG, JSON.stringify({
    args,
    proof: process.env.FORGE_NOTE_PROOF_RESULTS || "",
    projectReporterRan,
  }));
}
process.exit(mode === "failed" ? 1 : 0);
""")
    repo.write("mobile/__tests__/next-screen.test.ts",
               'describe("NextScreen", () => { test("renders next screen", () => {}); });\n')
    config = (repo.path / "forge.toml").read_text("utf-8")
    kept = [line for line in config.splitlines()
            if not line.startswith(("test =", "fast_test =", "test_place ="))]
    command = "node mobile/node_modules/jest/bin/jest.js"
    kept.insert(1, 'test_place = "local"')
    kept.insert(1, f"test = {json.dumps(command)}")
    repo.write("forge.toml", "\n".join(kept) + "\n")
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Add Jest test command")
    repo.git("push", "-q", "origin", "main")

    approve_story(repo, STORY_DOC)
    story = worktree(repo, "story/SHOP")
    notes = story / "plans/SHOP.read.md"
    header = notes.read_text("utf-8").partition("\n## Round 1")[0]
    notes.write_text(
        header + "\n\n## Owner decisions\n\n"
        "1. A Jest test must prove that NextScreen renders.\n"
        "   Disposition: keep - must prove T1: NextScreen renders\n\n"
        "## Round 1\n\nNo findings.\n",
        encoding="utf-8",
    )
    repo.git("add", "plans/SHOP.read.md", cwd=story)
    repo.git("commit", "-q", "-m", "Assign the Jest plan proof", cwd=story)
    repo.git("merge", "-q", "--ff-only", "story/SHOP")
    repo.git("push", "-q", "origin", "main")

    started = repo.forge("task", "start", "SHOP/T1")
    assert started.returncode == 0, started.stdout + started.stderr
    branch = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    named = "mobile/__tests__/next-screen.test.ts"
    (branch / "app.py").write_text("saved = True\n", encoding="utf-8")
    repo.git("add", "app.py", cwd=branch)
    repo.git(
        "commit", "-q", "-m", "Name the Jest plan proof",
        "-m", f"Proof list:\n- 1: `{named}` (new; closest none; proves NextScreen)\n- note 1: `{named}`\n",
        cwd=branch,
    )

    def run_cmd(mode: str, *cmd: str):
        label = "-".join(cmd).replace("/", "-")
        args_log = env.tmp / f"jest-args-{mode}-{label}.json"
        args_log.unlink(missing_ok=True)
        with monkeypatch.context() as ctx:
            ctx.setenv("JEST_PROOF_MODE", mode)
            ctx.setenv("JEST_ARGS_LOG", args_log.as_posix())
            res = repo.forge(*cmd, cwd=branch)
        info = json.loads(args_log.read_text("utf-8")) if args_log.is_file() else {}
        return res, info

    # 1. Passing Jest test proves the plan read note via ReporterDispatcher without overriding
    #    project-configured reporters or passing --changedSince, even with success=false in onRunComplete.
    passed, info = run_cmd("passed", "test", "--change")
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert info.get("proof") == "1", info
    assert info.get("projectReporterRan") is True, info
    assert "--changedSince" not in info.get("args", []), info
    assert not any(arg.startswith("--reporters") for arg in info.get("args", [])), info

    # 2. Skipped Jest test fails proof with the skip reason.
    skipped, _ = run_cmd("skipped", "test", "--change")
    skipped_out = skipped.stdout + skipped.stderr
    assert skipped.returncode == 1, skipped_out
    assert f"Done-when proof: {named} was skipped in this test run." in skipped_out, skipped_out

    # 3. Absent Jest test fails proof with the missing-run reason.
    absent, _ = run_cmd("absent", "test", "--change")
    absent_out = absent.stdout + absent.stderr
    assert absent.returncode == 1, absent_out
    assert f"Done-when proof: {named} did not run in this test run." in absent_out, absent_out

    # 4. Failed Jest test fails proof, produces a complete case report, and surfaces the exact failure name.
    failed, _ = run_cmd("failed", "test", "--change")
    failed_out = failed.stdout + failed.stderr
    assert failed.returncode == 1, failed_out
    assert f"Done-when proof: {named} failed in this test run." in failed_out, failed_out
    assert "mobile/__tests__/next-screen.test.ts::NextScreen > renders next screen (jest)" in failed_out, failed_out
    assert '"complete":true' in failed_out, failed_out

    # 5. Also verify the real `forge close` boundary: fails on failed Jest test and succeeds on passing Jest test.
    closed_fail, _ = run_cmd("failed", "close", "SHOP/T1")
    closed_fail_out = closed_fail.stdout + closed_fail.stderr
    assert closed_fail.returncode == 1, closed_fail_out
    assert f"Done-when proof: {named} failed in this test run." in closed_fail_out, closed_fail_out

    closed_ok, _ = run_cmd("passed", "close", "SHOP/T1")
    assert closed_ok.returncode == 0, closed_ok.stdout + closed_ok.stderr
