"""Both project skills discover the same guide in a fresh clone."""
import re
import shutil
from pathlib import Path

from conftest import ROOT

STORY = "FORGE-SOURCES-1"


def test_1_fresh_clone_opens_one_forge_guide_before_sync(repo, tmp_path):
    # Client sync tests cannot detect broken project discovery before sync.
    body = Path("src/forge/templates/skill.md")
    for host in (".claude", ".codex"):
        folder = Path(host) / "skills/forge"
        shutil.copytree(ROOT / folder, repo.path / folder, symlinks=True)
    (repo.path / body).parent.mkdir(parents=True)
    shutil.copyfile(ROOT / body, repo.path / body)
    repo.git("add", ".claude", ".codex", "src")
    repo.git("commit", "-m", "Keep project guide")
    clone = tmp_path / "clone"
    repo.git("clone", "-c", "core.symlinks=false", repo.path.as_posix(), clone.as_posix())
    canonical = clone / body
    canonical.write_text(canonical.read_text("utf-8") + "\nA body-only edit before sync.\n", encoding="utf-8")
    for host in (".claude", ".codex"):
        entry = clone / host / "skills/forge/SKILL.md"
        rel = entry.relative_to(clone).as_posix()
        assert repo.git("ls-files", "-s", rel, cwd=clone).startswith("100644 ")
        text = entry.read_text("utf-8")
        assert "name: forge\n" in text and "description: Run Forge" in text
        link = re.search(r"\]\(([^)]+/templates/skill\.md)\)", text)
        assert link, f"{rel} must link to the shared body"
        guide = (entry.parent / link[1]).resolve()
        assert guide == canonical.resolve()
        content = guide.read_text("utf-8")
        assert "A body-only edit before sync." in content
        companion = re.search(r"\]\(([^)#]+-reference\.md)(?:#[^)]*)?\)", content)
        assert companion and (entry.parent / companion[1]).is_file()
        assert "## Known Forge issues\n" in text
