"""The worker: forge work runs the Claude Agent SDK with the whole brief."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

from test_task import story

import pytest

pytestmark = pytest.mark.platform

ROOT = Path(__file__).resolve().parents[1]
WALKS_ALL = ("in every round, fix rounds included, it walks every Done-when item this\n"
             "part covers, not only what the round changed.")


def install_claude(repo, *, worker=True) -> Path:
    """Install the reader CLI stub and the SDK used by workers or cold reads."""
    repo.enable_claude_sdk()
    stub = repo.bin / "claude"
    shutil.copy(ROOT / "tests" / "stubs" / "claude", stub)
    stub.chmod(0o755)
    if os.name == "nt":
        (repo.bin / "claude.cmd").write_text(f'@"{sys.executable}" "%~dp0claude" %*\n',
                                             encoding="utf-8")
    return repo.bin / ("claude-sdk-calls.jsonl" if worker else "claude-calls.jsonl")


def calls(log: Path) -> list[dict]:
    records = [json.loads(line) for line in log.read_text("utf-8").splitlines()] if log.exists() else []
    # Prompt assertions are shared with reader CLI tests; the SDK receives prompt directly.
    for record in records:
        if "options" in record:
            record["brief"] = record["prompt"]
    return records


def referenced_standards(brief: str) -> Path:
    """Open the standards page the worker is directed to read."""
    reference = re.search(r"(?m)^Open `([^`\n]*standards\.md)`", brief)
    assert reference, "The brief does not tell the worker where to read the standards"
    return Path(reference[1])


def test_17_worker(repo, gh, monkeypatch):
    log = install_claude(repo)
    version = repo.forge("--version").stdout.split()[-1]
    # This tests the configured Claude route; client design routing has its own command test.
    # PAGE is user-facing, and with workers = claude a source repo builds it on the design model.
    repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\n'
                             'workers = "claude"\ntest = "pytest -q"\n'
                             'models.build = { model = "sonnet", effort = "medium" }\n'
                             'models.design.claude = { model = "sonnet", effort = "medium" }\n'
                             'models.lite = { model = "sonnet", effort = "medium" }\n')
    # Tests already in the repo: one names a file in PAGE's Scope, the other doesn't, and one sits
    # next to its code.
    repo.write("tests/test_old_board.py", "from web import board\n")
    repo.write("tests/test_help_text.py", "from web import help\n")
    repo.write("web/test_board.py", "from web import board\n")
    repo.git("add", "forge.toml", "tests", "web")
    repo.git("commit", "--allow-empty", "-q", "-m", "Pin Forge")
    repo.git("push", "-q", "origin", "main")
    story(repo)

    refused = repo.forge("work", "BOARD/PAGE")
    assert refused.stderr == "BOARD/PAGE has no checkout here, so it hasn't been started.\nNext: forge next\n"
    assert repo.forge("task", "start", "BOARD/PAGE").returncode == 0
    folder = repo.path.parent / "repo-BOARD-PAGE"

    # First build: the story's sections, the task row, moving parts, risks, notes, standards.
    built = repo.forge("work", "BOARD/PAGE")
    assert built.returncode == 0, built.stderr
    assert "stub claude: built it" in built.stdout
    call = calls(log)[-1]
    assert (call["options"]["model"], call["options"]["effort"]) == ("sonnet", "medium")
    assert call["options"]["permission_mode"] == "bypassPermissions"
    assert not call["options"].get("allowed_tools")  # full access; the deny hook guards
    assert Path(call["cwd"]).resolve() == folder.resolve()
    brief = call["brief"]
    for text in ("Board shows each story in plain English", "Anyone can open one page",
                 "People keep asking", "1. The board shows every story.",
                 "2. Each story has a state sentence.",
                 "| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |",
                 "| PAGE | The page | The board page | 1 | `web/board.py`, `web/templates/` |",
                 "New moving parts: none", "Risks: none", "Reuse the old board's look.",
                 "Functional check", WALKS_ALL):
        assert text in brief, text
    assert "Fix round" not in brief and "$" not in brief.split("## Standards")[0]
    standards = ROOT / "src" / "forge" / "standards.md"
    if standards.is_file():
        assert f"`{standards.as_posix()}`" in brief
    # The existing tests that name the Scope, and the shipped conventions the worker may read.
    assert ("Existing tests that name a file or folder in your Scope, which must still pass: "
            "`tests/test_old_board.py`, `web/test_board.py`.") in brief
    conventions = ROOT / "src" / "forge" / "templates" / "conventions"
    assert f"`{conventions}`" in brief and (conventions / "stack.md").is_file()
    assert call["options"]["add_dirs"][0] == str(conventions)

    # The log sits in .git/forge/, where git never commits it.
    logs = list((repo.path / ".git" / "forge").glob("*.log"))
    assert [p.name for p in logs] == ["work-BOARD-PAGE.log"]
    assert "stub claude: built it" in logs[0].read_text(encoding="utf-8")
    assert repo.git("status", "--porcelain", "--ignored", cwd=folder) == ""

    # A fix round adds the open serious findings and the failing checks with their log tails.
    state_file = folder / ".factory" / "stories" / "BOARD" / "tasks" / "PAGE.json"
    state = json.loads(state_file.read_text(encoding="utf-8"))
    state["review"] = {"commit": "0" * 40, "tree": "1" * 40, "status": "blocked",
                       "dismissals": [{"finding": 3, "because": "web/board.py:3 not real"}],
                       "findings": [
        {"priority": "P1", "title": "Archived stories are missing", "body": "Show them too.",
         "file": "web/board.py", "line": 12},
        {"priority": "P2", "title": "Simpler: drop the cache", "body": "Unneeded.",
         "file": "web/board.py", "line": 20},
        {"priority": "P0", "title": "Dismissed finding", "body": "Not real.", "file": "web/board.py",
         "line": 3}]}
    state_file.write_text(json.dumps(state), encoding="utf-8")
    gh.respond("pr", "checks", exit=1, stdout=json.dumps([
        {"name": "tests", "bucket": "fail", "link": "https://github.com/o/r/actions/runs/1/job/22"},
        {"name": "forge-pr-check", "bucket": "pass", "link": ""}]))
    gh.respond("run", "view", stdout="collected 3 items\nFAILED tests/test_board.py::test_page\n")
    assert repo.forge("work", "BOARD/PAGE").returncode == 0
    brief = calls(log)[-1]["brief"]
    assert "- P1 Archived stories are missing (web/board.py:12): Show them too." in brief
    # The fix round continues the first round's Claude session, so it no longer repeats the whole
    # brief: the Functional check that walks every Done-when item comes from the earlier brief.
    assert WALKS_ALL not in brief
    assert "The earlier brief in this conversation still applies." in brief
    assert "### tests" in brief and "FAILED tests/test_board.py::test_page" in brief
    # The round's changes follow, as for a continued Codex conversation; this test's hand-written
    # review sits in them, so only the findings and checks it lists must leave out the rest.
    listed = brief.split("## Since your last turn")[0]
    for text in ("Simpler: drop the cache", "Dismissed finding", "forge-pr-check"):
        assert text not in listed, text
    assert ["run", "view", "--job", "22", "--log-failed"] in gh.calls()

    # A fix's brief holds its why and done-when lines.
    started = repo.forge("fix", "start", "Fix the login typo", "--done", "The login page says Log in")
    assert started.returncode == 0, started.stderr
    fix_record = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1]) / ".factory/fixes/fix-the-login-typo.json"
    fix_record.write_text(json.dumps({**json.loads(fix_record.read_text("utf-8")), "scope": ["login.txt"]}), "utf-8")
    assert repo.forge("work", "fix-the-login-typo").returncode == 0
    brief = calls(log)[-1]["brief"]
    assert "Why: Fix the login typo" in brief and "Done when: The login page says Log in" in brief
    assert "Your task" not in brief

    monkeypatch.setenv("STUB_CLAUDE_EXIT", "3")
    failed = repo.forge("work", "fix-the-login-typo")
    assert failed.returncode == 1
    assert failed.stderr.startswith("The worker stopped with exit code 3; its log is ")
    assert failed.stderr.endswith("work-fix-the-login-typo.log.\nNext: forge work fix-the-login-typo\n")
