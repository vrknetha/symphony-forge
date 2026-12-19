"""Sharded CI group 1 keeps --shard arguments and follows pytest's multi-group JS proof rule."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from test_close import STORY_DOC, approve_story
from test_close import env as env
from test_story import worktree

STORY = "FIX-NODE-WORKERS-KEEP-SHARD-ON-GROUP-1"

TEST_COMMAND = (
    "node bin/vitest.mjs run --shard={group}/{groups} && "
    "node node_modules/@playwright/test/cli.js test --shard {group}/{groups}"
)


@pytest.mark.platform
def test_1_group_one_preserves_shard_flags_and_matches_pytest_group_rule(env, monkeypatch):
    # Test audit:
    # 1. Contract: node_workers.cjs preserves --shard=1/6 and --shard 1/6 on group 1 when
    #    FORGE_NOTE_PROOF_RESULTS=1 and FORGE_GROUPS > 1; proof.check requires named JS proof
    #    tests to appear only when FORGE_GROUPS == 1 while still failing any group where a named
    #    JS proof test fails or is skipped.
    # 2. Regression: stripping --shard or --shard=... on group 1, or requiring named JS proof
    #    tests on group 1 when FORGE_GROUPS > 1, fails the group-1 assertions; dropping single-group
    #    presence or skip/failure checks fails the corresponding assertions.
    # 3. Choice: new; closest tests/test_land_client_main_red.py::
    #    test_2_client_failures_hold_only_when_main_matches_every_case; proves --shard=1/6 and
    #    --shard 1/6 stay intact on group 1 with FORGE_NOTE_PROOF_RESULTS=1 and multi-group JS
    #    proof checks match pytest's FORGE_GROUPS == 1 rule.
    # 4. No production seam: invokes forge test --change end-to-end with the real node_workers.cjs
    #    preload and PW_TEST_REPORTER contract.
    assert shutil.which("node"), "This test requires Node.js"
    repo = env.repo
    repo.write("bin/vitest.mjs", """import { appendFileSync } from "node:fs";
const entry = {
  runner: "vitest",
  args: process.argv.slice(2),
  proof: process.env.FORGE_NOTE_PROOF_RESULTS || "",
};
if (process.env.SHARD_LOG) appendFileSync(process.env.SHARD_LOG, JSON.stringify(entry) + "\\n");
""")
    repo.write("node_modules/@playwright/test/cli.js", """const fs = require("node:fs");
const path = require("node:path");
const entry = {
  runner: "playwright",
  args: process.argv.slice(2),
  proof: process.env.FORGE_NOTE_PROOF_RESULTS || "",
};
if (process.env.SHARD_LOG) fs.appendFileSync(process.env.SHARD_LOG, JSON.stringify(entry) + "\\n");
const mode = process.env.JS_PROOF_MODE || "absent";
if (mode !== "absent" && process.env.PW_TEST_REPORTER) {
  const Reporter = require(process.env.PW_TEST_REPORTER);
  const reporter = new Reporter();
  reporter.onConfigure({ configFile: "" });
  const outcome = mode === "passed" ? "expected" : mode === "failed" ? "unexpected" : "skipped";
  const suite = {
    allTests: () => [{
      title: "saved basket stays visible",
      location: { file: path.resolve("tests/basket.spec.ts") },
      parent: { type: "file", title: "", parent: null, project: () => null },
      outcome: () => outcome,
    }],
  };
  reporter.onBegin(suite);
  reporter.onEnd({ status: mode === "failed" ? "failed" : "passed" });
}
process.exit(mode === "failed" ? 1 : 0);
""")
    repo.write("tests/basket.spec.ts", 'test("saved basket stays visible", () => {});\n')
    config = (repo.path / "forge.toml").read_text("utf-8")
    config += (f'\ntest_place = "ci"\ngroups = 6\n'
               f"test = {json.dumps(TEST_COMMAND)}\nfast_test = {json.dumps(TEST_COMMAND)}\n")
    repo.write("forge.toml", config)
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Add sharded JS test runners")
    repo.git("push", "-q", "origin", "main")

    approve_story(repo, STORY_DOC)
    story = worktree(repo, "story/SHOP")
    notes = story / "plans/SHOP.read.md"
    header = notes.read_text("utf-8").partition("\n## Round 1")[0]
    notes.write_text(
        header + "\n\n## Owner decisions\n\n"
        "1. A test must prove that the saved basket stays visible.\n"
        "   Disposition: keep - must prove T1: saved basket stays visible\n\n"
        "## Round 1\n\nNo findings.\n",
        encoding="utf-8",
    )
    repo.git("add", "plans/SHOP.read.md", cwd=story)
    repo.git("commit", "-q", "-m", "Assign the JS plan proof", cwd=story)
    repo.git("merge", "-q", "--ff-only", "story/SHOP")
    repo.git("push", "-q", "origin", "main")

    started = repo.forge("task", "start", "SHOP/T1")
    assert started.returncode == 0, started.stdout + started.stderr
    branch = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    named = "tests/basket.spec.ts::saved basket stays visible"
    repo.git(
        "commit", "--allow-empty", "-q", "-m", "Name the JS plan proof",
        "-m", f"Proof list:\n- 1: `{named}` (new; closest none; proves saved basket)\n- note 1: `{named}`\n",
        cwd=branch,
    )

    def run_ci(group: int, groups: int, mode: str):
        log = env.tmp / f"shard-{group}-{groups}-{mode}.jsonl"
        log.unlink(missing_ok=True)
        with monkeypatch.context() as ci:
            ci.setenv("GITHUB_ACTIONS", "true")
            ci.setenv("GITHUB_EVENT_NAME", "pull_request")
            ci.setenv("GITHUB_HEAD_REF", "task/SHOP-T1")
            ci.setenv("FORGE_PR_SHARED_INPUTS", "true")
            ci.setenv("FORGE_GROUP", str(group))
            ci.setenv("FORGE_GROUPS", str(groups))
            ci.setenv("SHARD_LOG", log.as_posix())
            ci.setenv("JS_PROOF_MODE", mode)
            ci.delenv("PW_TEST_REPORTER", raising=False)
            result = repo.forge("test", "--change", cwd=branch)
        rows = [json.loads(line) for line in log.read_text("utf-8").splitlines()] if log.is_file() else []
        return result, rows

    # 1. A multi-group run fails if the named JS proof test is skipped or fails in that group.
    multi_skipped, _ = run_ci(1, 6, "skipped")
    skipped_out = multi_skipped.stdout + multi_skipped.stderr
    assert multi_skipped.returncode == 1, skipped_out
    assert f"Done-when proof: {named} was skipped in this test run." in skipped_out, skipped_out

    multi_failed, _ = run_ci(2, 6, "failed")
    failed_out = multi_failed.stdout + multi_failed.stderr
    assert multi_failed.returncode == 1, failed_out
    assert f"Done-when proof: {named} failed in this test run." in failed_out, failed_out

    # 2. Group 1 of 6 keeps both --shard=1/6 and --shard 1/6 with FORGE_NOTE_PROOF_RESULTS=1,
    #    and passes even when the named JS proof test lives in another shard.
    multi_absent, rows = run_ci(1, 6, "absent")
    output = multi_absent.stdout + multi_absent.stderr
    assert multi_absent.returncode == 0, output
    assert len(rows) == 2, rows
    assert rows[0]["runner"] == "vitest" and rows[0]["proof"] == "1"
    assert "--shard=1/6" in rows[0]["args"], rows[0]
    assert rows[1]["runner"] == "playwright" and rows[1]["proof"] == "1"
    assert ["--shard", "1/6"] == [
        rows[1]["args"][rows[1]["args"].index("--shard")],
        rows[1]["args"][rows[1]["args"].index("--shard") + 1],
    ], rows[1]

    # 3. A single-group run (FORGE_GROUPS=1) still requires the named JS proof test to appear and pass.
    single_absent, _ = run_ci(1, 1, "absent")
    single_absent_out = single_absent.stdout + single_absent.stderr
    assert single_absent.returncode == 1, single_absent_out
    assert f"Done-when proof: {named} did not run in this test run." in single_absent_out, single_absent_out

    single_passed, _ = run_ci(1, 1, "passed")
    assert single_passed.returncode == 0, single_passed.stdout + single_passed.stderr
