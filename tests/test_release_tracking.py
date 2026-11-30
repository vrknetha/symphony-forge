"""Release tracking through Forge next and the board with real Git history."""
import json
import subprocess
from pathlib import Path

import pytest

from conftest import ROOT
from test_board_counts import board
from test_idea_list import _commit, _next
from test_release_branch import _install_pre_push, _remote, _set_status

STORY = "FORGE-RELEASEBRANCH-1"


@pytest.mark.platform
def test_4_idea_list_and_board_read_merged_and_shipped_and_the_guide_has_the_switch_steps(repo, gh):
    production = repo.git("rev-parse", "HEAD")
    repo.git("switch", "-qc", "develop")
    repo.git("push", "-qu", "origin", "develop")
    remote = Path(repo.git("remote", "get-url", "origin"))
    subprocess.run(["git", "--git-dir", str(remote), "symbolic-ref", "HEAD",
                    "refs/heads/develop"], check=True, capture_output=True, timeout=60)
    repo.git("remote", "set-head", "origin", "--auto")
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "client"\n'
               'release_branch = "main"\nchecks = ["tests", "forge-pr-check"]\n')
    _commit(repo, repo.path, "Opt in to a production branch")

    item = "clear-help"
    title = "Make the help clearer"
    repo.git("switch", "-qc", f"fix/{item}")
    repo.write(f".factory/fixes/{item}.json", json.dumps({
        "kind": "fix", "why": title, "done_when": "Help is clear",
        "branch": f"fix/{item}", "status": "ready",
    }))
    _commit(repo, repo.path, title)
    repo.git("switch", "-q", "develop")
    repo.git("merge", "--no-ff", "-m", title, f"fix/{item}")
    repo.git("push", "-q", "origin", "develop")
    repo.git("branch", "-d", f"fix/{item}")
    assert _remote(repo, "refs/heads/main") == production
    assert f"Merged and waiting for a release: {title}" in _next(repo, repo.path)
    assert board(repo)["releases"] == []

    _install_pre_push(repo)
    _set_status(gh, repo.git("rev-parse", "HEAD"), "success")
    released = repo.forge("release", "v1.4.0")
    assert released.returncode == 0, released.stdout + released.stderr
    assert title not in _next(repo, repo.path)
    assert [(entry["tag"], entry["items"]) for entry in board(repo)["releases"]] == [
        ("v1.4.0", [item]),
    ]

    steps = (
        "point production automation at `main`",
        "Pause the runner and routine merges",
        "Create `develop` at the current production commit",
        "change the default branch on GitHub to `develop`",
        "`git remote set-head origin --auto`",
        "Retarget open pull requests from `main` to `develop` in place",
        "Keep stacked pull requests on their parent branches",
        "Configure the checks on `develop`",
        "merge the setting and the synced workflow through the normal checked path",
        "Anyone with write access can push directly to an unprotected release branch",
        "A refusal from GitHub's branch protection API gives no release proof",
        "only on the owner's explicit release instruction",
    )
    for guide in ("src/forge/templates/skill.md", ".claude/skills/forge/SKILL.md",
                  ".codex/skills/forge/SKILL.md"):
        words = " ".join((ROOT / guide).read_text("utf-8").split())
        for step in steps:
            assert step in words, (guide, step)
