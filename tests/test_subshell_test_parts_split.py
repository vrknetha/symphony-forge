"""Bracketed subshells stay intact when close splits a test command at &&."""
from __future__ import annotations

import json
import sys

import pytest

from conftest import _install
from test_close import env  # noqa: F401 -- pytest fixture

STORY = "FIX-SUBSHELL-TEST-PARTS-SPLIT"
pytestmark = pytest.mark.platform


def test_1_close_and_doctor_keep_bracketed_subshells_intact(env):
    # Test audit:
    # 1. Contract: forge close runs a test command that chains a top-level JS runner with a
    #    bracketed subshell (cd mobile && ... && npx vitest run) without splitting inside (...)
    #    or appending runner flags outside the closing bracket; forge doctor preserves the
    #    subshell verbatim in its suggested fast_test.
    # 2. Regression: splitting at && inside (...) produces unbalanced brackets and /bin/sh syntax
    #    errors; classifying a subshell mentioning vitest/jest as a direct runner appends
    #    --changed/--changedSince outside the closing bracket.
    # 3. Choice: new; closest tests/test_quick_test_suggestions.py covers flat && commands and
    #    never runs forge close with a bracketed subshell containing &&.
    # 4. No production seam: runs real forge close and forge doctor on a repo with a real
    #    subfolder and stubbed npm/npx commands at the third-party boundary.
    repo = env.repo
    log = env.tmp / "subshell-calls.jsonl"
    _install(repo.bin, "npm", f"""#!{sys.executable}
import json, os, pathlib, sys
with pathlib.Path({log.as_posix()!r}).open("a", encoding="utf-8") as out:
    out.write(json.dumps({{"tool": "npm", "cwd": os.path.basename(os.getcwd()), "args": sys.argv[1:]}}) + "\\n")
""")
    _install(repo.bin, "npx", f"""#!{sys.executable}
import json, os, pathlib, sys
with pathlib.Path({log.as_posix()!r}).open("a", encoding="utf-8") as out:
    out.write(json.dumps({{"tool": "npx", "cwd": os.path.basename(os.getcwd()), "args": sys.argv[1:]}}) + "\\n")
""")
    repo.write("package.json", json.dumps({"scripts": {"test": "vitest run"}}))
    repo.write("mobile/package.json", json.dumps({"scripts": {"test": "vitest run"}}))
    command = "npm ci && npm test && (cd mobile && npm ci && npx vitest run)"
    config = (repo.path / "forge.toml").read_text("utf-8")
    kept = [line for line in config.splitlines()
            if not line.startswith(("test =", "fast_test =", "test_place ="))]
    kept.insert(1, 'test_place = "local"')
    kept.insert(1, f"test = {json.dumps(command)}")
    repo.write("forge.toml", "\n".join(kept) + "\n")
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Add subshell test command")
    repo.git("push", "-q", "origin", "main")

    doctor = repo.forge("doctor")
    suggested = [line.strip() for line in doctor.stdout.splitlines() if line.strip().startswith("fast_test =")]
    assert suggested == [
        "fast_test = " + json.dumps(
            "npm ci && npm test -- --changed {base} --passWithNoTests && (cd mobile && npm ci && npx vitest run)"
        )
    ], doctor.stdout + doctor.stderr

    item, where = env.start_fix({"src/app.js": "export const ok = true;\n"}, review={"status": "clean", "findings": []})
    repo.git("commit", "--amend", "-q", "-m", "Update notes", "-m",
             "Proof list:\n- Done when: check: verified subshell test run", cwd=where)
    log.unlink(missing_ok=True)

    closed = repo.forge("close", item, cwd=where)
    output = closed.stdout + closed.stderr
    assert closed.returncode == 0, output
    assert "syntax error" not in output.lower(), output

    calls = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
    assert calls[0]["tool"] == "npm" and calls[0]["args"] == ["ci"], calls
    assert calls[1]["tool"] == "npm" and calls[1]["args"][:2] == ["test", "--"], calls
    assert "--changed" in calls[1]["args"], calls
    assert calls[2] == {"tool": "npm", "cwd": "mobile", "args": ["ci"]}, calls
    assert calls[3]["tool"] == "npx" and calls[3]["cwd"] == "mobile", calls
    assert calls[3]["args"][:2] == ["vitest", "run"], calls
    assert "--changed" not in calls[3]["args"], calls
