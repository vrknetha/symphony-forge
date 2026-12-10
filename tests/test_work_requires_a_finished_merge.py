"""Work hands a fully staged merge to the builder without changing the index.

Real command/git proof owns this regression; existing worker tests start clean.
Only Claude is faked at its external edge, with no production test seam.
"""
import subprocess

import pytest

from test_setup import _fresh_client, _version
from test_task import story
from test_worker import calls, install_claude

STORY = "work-during-merge"


@pytest.mark.parametrize("adopted", [False], ids=["new-client"])
@pytest.mark.parametrize("kind", ["task", "fix"])
@pytest.mark.parametrize("conflict", ["merge.txt", "forge.toml"])
def test_1_work_requires_resolving_and_committing_the_default_branch_merge(
        repo, gh, tmp_path, adopted, kind, conflict):
    version = _version(repo)
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.path = client
    repo.git("switch", "-qc", "fix/upgrade")
    repo.write("forge.toml", f'version = "{version}"\nworkers = "claude"\n'
               'models.build = { model = "sonnet", effort = "medium" }\n'
               'models.lite = { model = "sonnet", effort = "medium" }\n')
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    for host in (".codex", ".claude"):
        skill = (repo.path / host / "skills/forge/run-reference.md").read_text("utf-8")
        assert "Forge asks the same builder once" in skill
    repo.git("add", "-A")
    # Seed an already landed upgrade, before a Forge item exists to own this setup.
    no_hooks = f"core.hooksPath={tmp_path / 'no-hooks'}"
    repo.git("-c", no_hooks, "commit", "--allow-empty", "-qm", "Upgrade client")
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--ff-only", "fix/upgrade")
    repo.git("-c", no_hooks, "push", "-q", "origin", "main")
    log = install_claude(repo)
    if kind == "task":
        story(repo)
        item = "BOARD/PAGE"
        started = repo.forge("task", "start", item)
    else:
        item = "login"
        started = repo.forge("fix", "start", "Fix login", "--done", "Login works",
                             "--slug", item)
    assert started.returncode == 0, started.stdout + started.stderr
    folder = repo.path.parent / (f"{repo.path.name}-BOARD-PAGE" if kind == "task"
                                else f"{repo.path.name}-fix-{item}")
    settings = (folder / "forge.toml").read_text("utf-8")
    branch_text = (settings.replace('effort = "medium"', 'effort = "high"')
                   if conflict == "forge.toml" else "Branch work\n")
    default_text = (settings.replace('effort = "medium"', 'effort = "low"')
                    if conflict == "forge.toml" else "Default work\n")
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
    assert "The merge still needs a commit." in pending.stderr
    assert f"Next: forge work {item}" in pending.stderr
    assert repo.git("rev-parse", "HEAD", cwd=folder) == head
    assert repo.git("rev-parse", "MERGE_HEAD", cwd=folder) == repo.git("rev-parse", "origin/main")
    assert repo.git("ls-files", "--stage", cwd=folder) == index
    recovery, = calls(log)
    assert "Commit the merge" in recovery["brief"]
    repo.git("commit", "--allow-empty", "-qm", "Resolve the merge", cwd=folder)
    retried = repo.forge("work", item, cwd=folder)
    assert retried.returncode == 0, retried.stdout + retried.stderr
    assert len(calls(log)) == 2
