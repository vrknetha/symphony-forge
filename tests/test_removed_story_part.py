"""Removed parts no longer reserve files or appear as active work."""

from test_task import DOC, story

STORY = "FIX-A-RETAINED-TASK-BRANCH-CAN-STILL-MAKE-FO"


def test_1_removed_part_releases_its_scope_and_names_its_branch(repo):
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nstack = "off"\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "-qm", "Configure Forge")
    repo.git("push", "-q", "origin", "main")
    story(repo)
    started = repo.forge("task", "start", "BOARD/API")
    assert started.returncode == 0, started.stderr
    branch = "task/BOARD-API"
    repo.git("push", "-q", "origin", branch)
    edited = "".join(line for line in DOC.splitlines(keepends=True) if not line.startswith("| API |"))
    story(repo, doc=edited)
    repo.git("worktree", "add", "-q", str(repo.path.parent / "story-BOARD"), "story/BOARD")

    shown = repo.forge("next")
    assert shown.returncode == 0, shown.stderr
    assert "Next: forge task start BOARD/ROUTES" in shown.stdout, shown.stdout
    assert "forge close BOARD/API" not in shown.stdout
    assert shown.stdout.count(branch) == 1, shown.stdout
    assert f"Delete the retained branch {branch}" in shown.stdout
    replacement = repo.forge("task", "start", "BOARD/ROUTES")
    assert replacement.returncode == 0, replacement.stderr
    assert repo.git("branch", "--list", branch).strip().endswith(branch)
