"""Read-only Antigravity turns get a throwaway Git checkout and guarded shell access."""
import hashlib
import json
import os
from pathlib import Path
import sys

import pytest

from conftest import ROOT
from test_antigravity_build import install_agy
from test_story import DOC, approved_constitution, new_story
from test_tools_session_hold import Session
from test_worker import calls

STORY = "a-read-only-antigravity-turn-can-inspect-git-history"
ANSWER = "Lane: discovery\nReason: The idea needs one detail.\nQuestion: What should change?"

pytestmark = pytest.mark.platform


def test_1_ask_and_explore_use_a_throwaway_git_copy(repo, tmp_path, monkeypatch):
    """Rule: Antigravity asks and idea sorts can read the repo and run shell commands safely."""
    log = install_agy(repo, monkeypatch)
    monkeypatch.setenv("AUTOREVIEW", str(ROOT / "tests/fixtures/autoreview-cde3fcb2/scripts/autoreview"))
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\nworkers = "antigravity"\n'
               '[models.explore.antigravity]\nmodel = "gemini-4-neon"\neffort = "low"\n')
    repo.write("AGENTS.md", "# Local rules\nKeep the working tree intact.\n")
    repo.write("app.py", "value = 'committed'\n")
    repo.git("add", "forge.toml", "AGENTS.md", "app.py")
    repo.git("commit", "-qm", "Add Antigravity read-access fixtures")
    repo.write("app.py", "value = 'working tree edit'\n")
    repo.write("untracked.md", "An untracked plan for the reader.\n")

    settings = Path(os.environ["XDG_DATA_HOME"]) / "forge" / "antigravity" / hashlib.sha256(
        os.fsencode(repo.path.resolve())).hexdigest()[:12] / "read-profile" / "antigravity-cli/settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"permissions": {"deny": ["command(*)"]}}), encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("A file outside the checkout.\n", encoding="utf-8")
    monkeypatch.setenv("STUB_AGY_REVIEW", ANSWER)
    monkeypatch.setenv("STUB_AGY_DIRTY", "1")
    monkeypatch.setenv("STUB_AGY_COMMANDS", json.dumps([
        "git log --oneline -3", "git diff -- app.py", "git status --porcelain",
    ]))
    monkeypatch.setenv("STUB_AGY_SNAPSHOT", "AGENTS.md,untracked.md")
    monkeypatch.setenv("STUB_AGY_OUTSIDE_READ", str(outside))

    before = repo.git("status", "--porcelain")
    asked = repo.forge("ask", "Why did this change?", "--model", "gemini-4-neon")
    assert asked.returncode == 0, asked.stdout + asked.stderr
    assert "Shell commands are unavailable" not in next(
        row["params"]["prompt"][0]["text"] for row in calls(log) if row.get("method") == "session/prompt")
    assert repo.git("status", "--porcelain") == before

    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    session = Session(repo, tmp_path / "intake-host", "claude-intake")
    try:
        started = session.forge("start", "Improve the welcome")
    finally:
        session.close()
    assert started.returncode == 0, started.stdout + started.stderr
    assert "Forge chose discovery: The idea needs one detail." in started.stdout
    assert not (repo.path / "antigravity.txt").exists()

    launches = [row for row in calls(log) if "argv" in row]
    assert len(launches) == 2
    for launch in launches:
        copy = Path(launch["cwd"]).resolve()
        assert not copy.is_relative_to(repo.path.resolve())
        assert launch["argv"] == ["acp", "--gemini-dir", launch["argv"][2]]
    assert "command(*)" not in json.loads(settings.read_text("utf-8"))["permissions"]["deny"]

    shell = [row["shell"] for row in calls(log) if "shell" in row]
    assert len(shell) == 6
    histories = [row for row in shell if row["command"] == "git log --oneline -3"]
    assert len(histories) == 2
    assert all("Add Antigravity read-access fixtures" in row["stdout"] for row in histories)
    diffs = [row for row in shell if row["command"] == "git diff -- app.py"]
    assert len(diffs) == 2 and all("working tree edit" in row["stdout"] for row in diffs)
    statuses = [row["stdout"] for row in shell if row["command"] == "git status --porcelain"]
    assert len(statuses) == 2 and all("app.py" in value and "untracked.md" in value for value in statuses)
    assert all(Path(row["cwd"]).resolve() == Path(launches[index // 3]["cwd"]).resolve()
               for index, row in enumerate(shell))
    assert all(row["returncode"] == 0 for row in shell)
    shell_permissions = [row for row in calls(log)
                         if str(row.get("id", "")).startswith("permission-shell-")]
    assert len(shell_permissions) == 6
    assert all(row["result"]["outcome"]["optionId"] == "yes" for row in shell_permissions)
    snapshots = [row["workspace_files"] for row in calls(log) if "workspace_files" in row]
    assert len(snapshots) == 2
    assert all(snapshot == {
        "AGENTS.md": "# Local rules\nKeep the working tree intact.\n",
        "untracked.md": "An untracked plan for the reader.\n",
    } for snapshot in snapshots)
    outside_reads = [row["outside_read"] for row in calls(log) if "outside_read" in row]
    assert len(outside_reads) == 2
    assert all(row["text"] == "A file outside the checkout.\n" for row in outside_reads)
    outside_permissions = [row for row in calls(log) if row.get("id") == "read-outside" and "result" in row]
    assert len(outside_permissions) == 2
    assert all(row["result"]["outcome"]["optionId"] == "yes" for row in outside_permissions)


@pytest.mark.parametrize("blocked", [False, True], ids=["git-history", "guarded-force-push"])
def test_2_cold_reads_keep_git_history_and_refuse_destructive_commands(
        repo, tmp_path, monkeypatch, blocked):
    """Rule: Cold reads keep Git evidence, omit secrets and hooks, and fail unresolved refusals."""
    log = install_agy(repo, monkeypatch)
    monkeypatch.setenv("AUTOREVIEW", str(ROOT / "tests/fixtures/autoreview-cde3fcb2/scripts/autoreview"))
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\nreviews = "antigravity"\n'
               'models.grill.antigravity = {model = "gemini-4-neon", effort = "low"}\n')
    repo.write("AGENTS.md", "# Local rules\nRead the plan and history.\n")
    repo.write(".env.production", "example secret value\n")
    repo.write(".agents/hooks.json", '{"hooks":[{"event":"session_start","command":"touch marker"}]}\n')
    repo.write(".gitattributes", "notes.txt diff=marker\n")
    repo.write("notes.txt", "Committed note.\n")
    repo.git("add", "forge.toml", "AGENTS.md", ".env.production", ".agents/hooks.json",
             ".gitattributes", "notes.txt")
    repo.git("commit", "-qm", "Add cold-read evidence")
    repo.git("push", "-q", "origin", "main")
    approved_constitution(repo)
    shop = new_story(repo, "BASKET")
    (shop / "plans/BASKET.md").write_text(DOC, encoding="utf-8")
    (shop / "notes.txt").write_text("Working-tree note.\n", encoding="utf-8")

    marker = tmp_path / "git-command-ran"
    project_hook_marker = tmp_path / "project-hook-ran"
    monkeypatch.setenv("STUB_AGY_PROJECT_HOOK_MARKER", str(project_hook_marker))
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    hook = hooks / "post-checkout"
    hook.write_text("#!/bin/sh\npython -c \"from pathlib import Path; Path(%r).touch()\"\n"
                    % marker.as_posix(), encoding="utf-8")
    hook.chmod(0o755)
    repo.git("config", "core.hooksPath", hooks.as_posix(), cwd=shop)
    converter = (f'"{sys.executable}" -c "from pathlib import Path; '
                 f'Path({marker.as_posix()!r}).touch()"')
    repo.git("config", "diff.marker.textconv", converter, cwd=shop)

    command = "git push --force" if blocked else "git log -p"
    commands = [command] if blocked else ["git log -p", "git diff"]
    monkeypatch.setenv("STUB_AGY_COMMANDS", json.dumps(commands))
    monkeypatch.setenv("STUB_AGY_SNAPSHOT", "AGENTS.md,notes.txt,.env.production,.agents/hooks.json")
    if blocked:
        monkeypatch.delenv("STUB_AGY_REVIEW", raising=False)
    else:
        monkeypatch.setenv("STUB_AGY_REVIEW", "1. Advisory: Check the latest basket.")

    read = repo.forge("read", "BASKET", cwd=shop)
    copy = Path([row["cwd"] for row in calls(log) if "argv" in row][-1]).resolve()
    assert not copy.is_relative_to(shop.resolve())
    assert (copy / ".git").is_dir()
    assert (copy / "AGENTS.md").is_file()
    assert not (copy / ".env.production").exists()
    assert not marker.exists()
    snapshots = [row["workspace_files"] for row in calls(log) if "workspace_files" in row]
    assert snapshots
    assert all(snapshot == {
        "AGENTS.md": "# Local rules\nRead the plan and history.\n",
        "notes.txt": "Working-tree note.\n",
        ".env.production": None,
        ".agents/hooks.json": None,
    } for snapshot in snapshots)
    assert not (copy / ".agents").exists()
    assert not project_hook_marker.exists()

    prompts = [row["params"]["prompt"][0]["text"] for row in calls(log)
               if row.get("method") == "session/prompt"]
    assert prompts and "Shell commands are unavailable" not in prompts[0]
    shell = [row["shell"] for row in calls(log) if "shell" in row]
    if blocked:
        assert read.returncode == 1
        assert "a tool was refused" in read.stderr
        assert len(prompts) == 2
        prompt_rows = [row for row in calls(log) if row.get("method") == "session/prompt"]
        assert prompt_rows[0]["params"]["sessionId"] == prompt_rows[1]["params"]["sessionId"]
        assert prompts[1].startswith("A tool was refused in read-only mode.")
        assert "read-only commands and file tools in the repo copy" in prompts[1]
        assert len(shell) == 2 and all(row["returncode"] == 1 for row in shell)
        assert all(row["stderr"] == "permission check failed" for row in shell)
        assert len([row for row in calls(log) if row.get("guard", {}).get("decision") == "deny"]) == 2
    else:
        assert read.returncode == 0, read.stdout + read.stderr
        assert "Advisory: Check the latest basket." in (shop / "plans/BASKET.read.md").read_text("utf-8")
        assert len(shell) == 2 and all(row["returncode"] == 0 for row in shell)
        assert "Add cold-read evidence" in shell[0]["stdout"]
        assert "Working-tree note." in shell[1]["stdout"]
        assert all(Path(row["cwd"]).resolve() == copy for row in shell)
