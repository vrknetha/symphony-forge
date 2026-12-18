"""Clients receive setup and advisory PR-size guidance at init or adoption, with no migration guide."""
import os
import re
import subprocess
import zipfile
from pathlib import Path

import pytest

from conftest import ROOT
from test_setup import _fresh_client

STORY = "FIX-CLIENT-SETUP-AND-MIGRATION"


@pytest.mark.platform
@pytest.mark.parametrize("case", ["new", "adopt", "adopt with alternate path spelling"])
def test_1_init_and_sync_ship_setup_migration_and_advisory_pr_size(repo, gh, tmp_path, case):
    if case == "new":
        client, done = _fresh_client(repo, gh, tmp_path)
    elif case.startswith("adopt"):
        done = repo.forge("init", "--actions", "yes", "--test", "true", "--checks", "tests",
                          "--interfaces", "**/routes/**", "--approver", "Owner",
                          "--merger", "Owner")
        if case == "adopt with alternate path spelling":
            # Git and pathlib spell Windows separators differently; exercise an equivalent
            # spelling on every platform without faking Git's worktree output.
            repo.path = repo.path / ".." / repo.path.name
        client = next(Path(block.splitlines()[0].removeprefix("worktree "))
                      for block in repo.git("worktree", "list", "--porcelain").split("\n\n")
                      if "branch refs/heads/fix/adopt-forge" in block.splitlines())
    assert done.returncode == 0, done.stdout + done.stderr

    for host in (".claude", ".codex"):
        folder = client / host / "skills/forge"
        skill = (folder / "SKILL.md").read_text(encoding="utf-8")
        setup = skill.split("## Laptop setup and after cloning\n", 1)[1].split("\n## ", 1)[0]
        assert "forge.toml" in setup and "pinned" in setup
        assert "uv tool install symphony-forge==<release>" in setup
        assert setup.index("forge sync") < setup.index("forge doctor --fix")
        for installer in ("install-mac.sh", "install-windows.ps1"):
            assert f"https://raw.githubusercontent.com/vrknetha/symphony-forge/main/scripts/{installer}" in setup
        # Old contract shipped migrate-skill.md and linked to it from SKILL.md.
        # New contract retires the migration guide and its directions for init and adoption.
        assert "forge migrate" not in skill
        assert "migrate-skill.md" not in skill
        assert not (folder / "migrate-skill.md").exists()
        settings_ref = (folder / "settings-reference.md").read_text(encoding="utf-8")
        assert "Initial adoption keeps its new settings until its first pull request merges." in settings_ref
        assert "Initial migration" not in settings_ref

    workflow = (client / ".github/workflows/forge-review.yml").read_text(encoding="utf-8")
    step = workflow.split("      - name: Report pull request size\n", 1)[1]
    assert "continue-on-error: true" in step and "if: always()" in step
    assert "BASE_SHA: ${{ steps.pull.outputs.base }}" in step
    assert "HEAD_SHA: ${{ steps.pull.outputs.head }}" in step
    script = re.search(r"        run: \|\n((?:          .*\n)+)", step)[1]
    script = "\n".join(line[10:] for line in script.splitlines())
    if os.name != "nt":
        # Execute the shipped step against actual commits; no fake supplies the totals.
        repo.git("init", "-q", str(tmp_path / "diff"))
        diff = tmp_path / "diff"
        file = diff / "lines.txt"
        file.write_text("keep\nremove\n", encoding="utf-8")
        repo.git("add", ".", cwd=diff)
        repo.git("commit", "-qm", "Before", cwd=diff)
        base = repo.git("rev-parse", "HEAD", cwd=diff)
        file.write_text("keep\nadd one\nadd two\n", encoding="utf-8")
        repo.git("add", ".", cwd=diff)
        repo.git("commit", "-qm", "After", cwd=diff)
        summary = tmp_path / "summary"
        result = subprocess.run(["bash", "-c", script], cwd=diff, capture_output=True,
                                text=True, env={**os.environ, "BASE_SHA": base,
                                "HEAD_SHA": "HEAD", "GITHUB_STEP_SUMMARY": str(summary)})
        assert result.returncode == 0, result.stderr
        assert "Net lines: +1 (2 added, 1 removed)" in summary.read_text(encoding="utf-8")

    if case == "new":
        # The retired migration guide must stay out of the packaged wheel as well.
        dist = tmp_path / "dist"
        subprocess.run(["uv", "build", "--wheel", "--out-dir", str(dist), str(ROOT)],
                       check=True, capture_output=True, text=True)
        with zipfile.ZipFile(next(dist.glob("*.whl"))) as wheel:
            assert "forge/templates/migrate-skill.md" not in wheel.namelist()
