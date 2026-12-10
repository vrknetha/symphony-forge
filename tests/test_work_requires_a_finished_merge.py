"""Work hands a fully staged merge to the builder without changing the index.

Real command/git proof owns this regression; existing worker tests start clean.
The worker SDKs run with stubs at their external edges.
"""
import json
import os
import subprocess

import pytest

from test_codex_worker import _sent
from test_setup import _fresh_client
from test_task import story
from test_worker import calls, install_claude

STORY = "work-during-merge"


@pytest.mark.platform
@pytest.mark.parametrize("kind,worker,conflict", [
    pytest.param("task", "claude", "merge.txt", id="merge.txt-task-new-client"),
    pytest.param("task", "claude", "forge.toml", id="forge.toml-task-new-client"),
    pytest.param("fix", "claude", "merge.txt", id="merge.txt-fix-new-client"),
    pytest.param("fix", "claude", "forge.toml", id="forge.toml-fix-new-client"),
    pytest.param("fix", "codex", "merge.txt", id="merge.txt-fix-codex-new-client"),
])
def test_1_work_requires_resolving_and_committing_the_default_branch_merge(
        repo, gh, tmp_path, monkeypatch, isolated_codex_home, kind, worker, conflict):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.path = client
    repo.git("switch", "-qc", "fix/upgrade")
    if worker == "codex":
        settings = (client / "forge.toml").read_text("utf-8")
        repo.write("forge.toml", settings.replace('workers = "claude"', 'workers = "codex"'))
        repo.enable_codex_sdk()
        program = repo.bin / ("codex-app-server.cmd" if os.name == "nt" else "codex-app-server")
        monkeypatch.setenv("CODEX_BIN", str(program))
        # Ignore the stub's approval markers, as the standard repo fixture does.
        repo.write(".git/info/exclude", "ran-stub-ask-*\n")
        (isolated_codex_home / "config.toml").write_text(
            f'[projects.{json.dumps(str(client))}]\ntrust_level = "trusted"\n', "utf-8")
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    repo.git("add", "-A")
    # Seed an already landed upgrade, before a Forge item exists to own this setup.
    no_hooks = f"core.hooksPath={tmp_path / 'no-hooks'}"
    repo.git("-c", no_hooks, "commit", "--allow-empty", "-qm", "Upgrade client")
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--ff-only", "fix/upgrade")
    repo.git("-c", no_hooks, "push", "-q", "origin", "main")
    log = install_claude(repo) if worker == "claude" else repo.bin / "codex-app-server.jsonl"
    if kind == "task":
        story(repo)
        item = "BOARD/PAGE"
        started = repo.forge("task", "start", item)
    else:
        item = "login"
        started = repo.forge("fix", "start", "Fix login", "--done", "Login works",
                             "--slug", item, "--kind", "mechanical")
    assert started.returncode == 0, started.stdout + started.stderr
    folder = repo.path.parent / (f"{repo.path.name}-BOARD-PAGE" if kind == "task"
                                else f"{repo.path.name}-fix-{item}")
    settings = (folder / "forge.toml").read_text("utf-8")
    branch_text, default_text = "Branch work\n", "Default work\n"
    if conflict == "forge.toml":
        branch_text, default_text = settings + "# Branch work\n", settings + "# Default work\n"
    (folder / conflict).write_text(branch_text, "utf-8")
    repo.git("add", conflict, cwd=folder)
    repo.git("commit", "--allow-empty", "-qm", "Branch work", cwd=folder)
    repo.git("switch", "-qc", "fix/default-change")
    repo.write(conflict, default_text)
    repo.git("add", conflict)
    repo.git("-c", no_hooks, "commit", "--allow-empty", "-qm", "Default work")
    repo.git("-c", no_hooks, "push", "-q", "origin", "HEAD:main")
    merged = subprocess.run(["git", "merge", "--no-edit", "origin/main"], cwd=folder,
                            capture_output=True, text=True)
    assert merged.returncode == 1, merged.stdout + merged.stderr
    assert repo.git("diff", "--name-only", "--diff-filter=U", cwd=folder) == conflict
    head = repo.git("rev-parse", "HEAD", cwd=folder)
    # Keeping the current content makes the index clean, although the merge still needs a commit.
    (folder / conflict).write_text(branch_text, "utf-8")
    repo.git("add", conflict, cwd=folder)
    index = repo.git("ls-files", "--stage", cwd=folder)
    assert repo.git("status", "--porcelain", cwd=folder) == ""
    pending = repo.forge("work", item, cwd=folder)
    assert pending.returncode == 1
    assert "The merge still needs a commit." in pending.stderr, pending.stdout + pending.stderr
    assert f"Next: forge work {item}" in pending.stderr
    assert repo.git("rev-parse", "HEAD", cwd=folder) == head
    assert repo.git("rev-parse", "MERGE_HEAD", cwd=folder) == repo.git("rev-parse", "origin/main")
    assert repo.git("ls-files", "--stage", cwd=folder) == index
    if worker == "codex":
        recovery, = _sent(log, "turn/start")
        assert "Commit the merge" in recovery["input"][0]["text"]
    else:
        recovery, = calls(log)
        assert "Commit the merge" in recovery["brief"]
    repo.git("commit", "--allow-empty", "-qm", "Resolve the merge", cwd=folder)
    retried = repo.forge("work", item, cwd=folder)
    assert retried.returncode == 0, retried.stdout + retried.stderr
    assert len(_sent(log, "turn/start") if worker == "codex" else calls(log)) == 2
    for host in (".codex", ".claude"):
        skill = (repo.path / host / "skills/forge/run-reference.md").read_text("utf-8")
        assert "Forge asks the same builder once" in skill
