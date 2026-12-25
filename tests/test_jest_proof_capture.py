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
    # 1. Contract: node_workers.cjs injects Forge's Jest custom reporter on real Jest invocations
    #    (including subfolder suites like mobile/__tests__/next-screen.test.ts), skips --changedSince
    #    when FORGE_NOTE_PROOF_RESULTS=1, and feeds passing/skipped/failed Jest outcomes into
    #    proof.check and Failed tests.
    # 2. Regression: omitting Jest from node_workers.cjs or fullrun.py leaves passing Jest read-note
    #    proof tests reported as "did not run" (#800) and hides Jest failure names; keeping
    #    --changedSince during note-proof runs skips unchanged proof files.
    # 3. Choice: new; closest tests/test_sharded_js_plan_proof.py covers only Vitest and Playwright,
    #    never Jest's --reporters protocol or fasttest.close_tests's Jest branch.
    # 4. No production seam: runs real `forge test --change` with the real node_workers.cjs preload
    #    and a third-party-edge Node `jest` CLI script that instantiates the injected reporter.
    assert shutil.which("node"), "This test requires Node.js"
    repo = env.repo
    repo.write("mobile/node_modules/jest/bin/jest.js", """const fs = require("node:fs");
const path = require("node:path");
const args = process.argv.slice(2);
if (process.env.JEST_ARGS_LOG) {
  fs.writeFileSync(process.env.JEST_ARGS_LOG, JSON.stringify({
    args,
    proof: process.env.FORGE_NOTE_PROOF_RESULTS || "",
  }));
}
const reporters = [];
for (let i = 0; i < args.length; i++) {
  if (args[i] === "--reporters" && args[i + 1]) reporters.push(args[++i]);
  else if (args[i].startsWith("--reporters=")) reporters.push(args[i].slice("--reporters=".length));
}
const mode = process.env.JEST_PROOF_MODE || "passed";
const custom = reporters.filter(r => r !== "default");
for (const entry of custom) {
  const Reporter = require(entry);
  const reporter = new Reporter({}, {});
  if (typeof reporter.onRunStart === "function") reporter.onRunStart({}, {});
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
  if (typeof reporter.onRunComplete === "function") {
    reporter.onRunComplete(new Set(), {
      wasInterrupted: false,
      numRuntimeErrorTestSuites: 0,
      success: mode !== "failed",
      testResults,
    });
  }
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
    repo.git(
        "commit", "--allow-empty", "-q", "-m", "Name the Jest plan proof",
        "-m", f"Proof list:\n- 1: `{named}` (new; closest none; proves NextScreen)\n- note 1: `{named}`\n",
        cwd=branch,
    )

    def run_change(mode: str):
        args_log = env.tmp / f"jest-args-{mode}.json"
        args_log.unlink(missing_ok=True)
        with monkeypatch.context() as ctx:
            ctx.setenv("JEST_PROOF_MODE", mode)
            ctx.setenv("JEST_ARGS_LOG", args_log.as_posix())
            res = repo.forge("test", "--change", cwd=branch)
        info = json.loads(args_log.read_text("utf-8")) if args_log.is_file() else {}
        return res, info

    # 1. Passing Jest test proves the plan read note and does not pass --changedSince.
    passed, info = run_change("passed")
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert info.get("proof") == "1", info
    assert "--changedSince" not in info.get("args", []), info
    assert "--reporters=default" in info.get("args", []), info
    assert any(arg.startswith("--reporters=") and arg.endswith("node_workers.cjs")
               for arg in info.get("args", [])), info

    # 2. Skipped Jest test fails proof with the skip reason.
    skipped, _ = run_change("skipped")
    skipped_out = skipped.stdout + skipped.stderr
    assert skipped.returncode == 1, skipped_out
    assert f"Done-when proof: {named} was skipped in this test run." in skipped_out, skipped_out

    # 3. Absent Jest test fails proof with the missing-run reason.
    absent, _ = run_change("absent")
    absent_out = absent.stdout + absent.stderr
    assert absent.returncode == 1, absent_out
    assert f"Done-when proof: {named} did not run in this test run." in absent_out, absent_out

    # 4. Failed Jest test fails proof and surfaces the exact failed test name under Failed tests.
    failed, _ = run_change("failed")
    failed_out = failed.stdout + failed.stderr
    assert failed.returncode == 1, failed_out
    assert "mobile/__tests__/next-screen.test.ts::NextScreen > renders next screen (jest)" in failed_out, failed_out
