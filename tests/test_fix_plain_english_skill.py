"""New repos do not ship simplified-technical-english, and sync removes retired copies."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from conftest import ROOT
from test_setup import _fresh_client

STORY = "FIX-PLAIN-ENGLISH-SKILL"
SKILL = "skills/simplified-technical-english"
RETIRED_FILES = ("SKILL.md", "LICENSE", "NOTICE.md", "references/writing-rules.md",
                 "references/substitutions.md", "examples/before-after.md", "scripts/ste_check.py")


BUNDLED_SKILL_MARKER = (
    "<!-- Forge bundles this skill from github.com/0xpili/simplified-technical-english -->\n"
)
BUNDLED_NOTICE_MARKER = (
    "Forge note: Forge ships this skill without references/word-list.md, the words from the\n"
    "ASD-STE100 dictionary. Get the official dictionary free of charge from https://www.asd-ste100.org.\n"
)


def _link_dir(link: Path, target: Path) -> None:
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                       check=True, capture_output=True, text=True)
    else:
        link.symlink_to(target, target_is_directory=True)


def _unlink_dir(link: Path) -> None:
    if not link.exists() and not link.is_symlink():
        return
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "rmdir", str(link)], check=True, capture_output=True)
    else:
        link.unlink()


@pytest.mark.platform
def test_1_clients_do_not_get_retired_skill_and_sync_removes_it(repo, gh, tmp_path):
    client, made = _fresh_client(repo, gh, tmp_path)
    assert made.returncode == 0, made.stdout + made.stderr

    for host in (".claude", ".codex"):
        # Old contract shipped simplified-technical-english to both hosts and told agents to use it.
        # New contract omits it, keeps security-audit, and keeps the plain-English rule in AGENTS.md.
        assert not (client / host / SKILL).exists()
        assert (client / host / "skills/security-audit/SKILL.md").is_file()
        guide = (client / host / "skills/forge/SKILL.md").read_text(encoding="utf-8")
        assert "simplified-technical-english" not in guide

    brief = (ROOT / "src/forge/templates/brief.md").read_text(encoding="utf-8")
    assert "simplified-technical-english" not in brief
    agents = (client / "AGENTS.md").read_text(encoding="utf-8")
    assert "Write replies, summaries and questions in plain English" in agents

    # Simulate an existing client repo with a regular Forge-bundled copy and a symlinked/junctioned copy.
    repo.git("checkout", "-q", "-b", "fix/retire-plain-english", cwd=client)
    shared = tmp_path / "shared-ste"
    for name, text in (("SKILL.md", BUNDLED_SKILL_MARKER), ("references/writing-rules.md", "# shared rules\n")):
        shared_file = shared / name
        shared_file.parent.mkdir(parents=True, exist_ok=True)
        shared_file.write_text(text, encoding="utf-8")
    linked = client / ".claude" / SKILL
    _link_dir(linked, shared)
    try:
        for name in RETIRED_FILES:
            target = client / ".codex" / SKILL / name
            target.parent.mkdir(parents=True, exist_ok=True)
            text = (BUNDLED_SKILL_MARKER if name == "SKILL.md"
                    else BUNDLED_NOTICE_MARKER if name in ("LICENSE", "NOTICE.md")
                    else "# retired skill\n")
            target.write_text(text, encoding="utf-8")
        assert (client / ".codex" / SKILL / "scripts/ste_check.py").is_file()

        synced = repo.forge("sync", cwd=client)
        assert synced.returncode == 0, synced.stdout + synced.stderr
        assert linked.exists()
        if os.name != "nt":
            assert linked.is_symlink()
        assert (shared / "SKILL.md").read_text(encoding="utf-8") == BUNDLED_SKILL_MARKER
        assert (shared / "references/writing-rules.md").read_text(encoding="utf-8") == "# shared rules\n"
        assert not (client / ".codex" / SKILL).exists(), f".codex/{SKILL} folder should be removed"
        for host in (".claude", ".codex"):
            assert (client / host / "skills/security-audit/SKILL.md").is_file()
        assert not (Path(ROOT) / "src/forge/templates" / SKILL).exists()
    finally:
        _unlink_dir(linked)

    # An independently authored/installed copy without Forge's SKILL.md marker stays intact,
    # even alongside a Forge-marked LICENSE, while partial leftovers without SKILL.md are removed.
    custom = client / ".claude" / SKILL
    for name, text in (("SKILL.md", "# Our own writing skill\n"),
                       ("LICENSE", BUNDLED_NOTICE_MARKER),
                       ("references/writing-rules.md", "# Our own rules\n")):
        target = custom / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    partial = client / ".codex" / SKILL
    for name, text in (("LICENSE", BUNDLED_NOTICE_MARKER),
                       ("references/writing-rules.md", "# leftover rules\n")):
        target = partial / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    synced_again = repo.forge("sync", cwd=client)
    assert synced_again.returncode == 0, synced_again.stdout + synced_again.stderr
    assert (custom / "SKILL.md").read_text(encoding="utf-8") == "# Our own writing skill\n"
    assert (custom / "LICENSE").read_text(encoding="utf-8") == BUNDLED_NOTICE_MARKER
    assert (custom / "references/writing-rules.md").read_text(encoding="utf-8") == "# Our own rules\n"
    assert not partial.exists(), f"partial Forge-bundled .codex/{SKILL} folder should be removed"

    # Verify refresh_merged_guides()'s inline guard preserves files behind a symlink (POSIX) or junction (Windows).
    shared_refresh = tmp_path / "shared-ste-refresh"
    shared_refresh.mkdir()
    (shared_refresh / "SKILL.md").write_text("# shared refresh\n", encoding="utf-8")
    old_forge = tmp_path / "old-forge-link"
    repo.git("init", "-b", "main", str(old_forge))
    (old_forge / "forge.toml").write_text('version = "1.0.0"\nrepo = "forge-source"\n', encoding="utf-8")
    (old_forge / "src" / "forge").mkdir(parents=True)
    (old_forge / "src" / "forge" / "__init__.py").write_text("", encoding="utf-8")
    (old_forge / "src" / "forge" / "repo.py").write_text(
        "import subprocess\nfrom pathlib import Path\n"
        "def root():\n"
        "    return Path(subprocess.check_output(['git', 'rev-parse', '--show-toplevel'], text=True).strip())\n"
        "def git(*args, cwd=None):\n"
        "    return subprocess.check_output(['git', *args], cwd=cwd, text=True)\n"
        "def config(top):\n"
        "    return {'repo': 'forge-source'}\n",
        encoding="utf-8",
    )
    (old_forge / "src" / "forge" / "sync.py").write_text(
        f"def files(top, cfg):\n    return {{'.claude/{SKILL}/SKILL.md': ''}}\n"
        "def differing(top, wanted):\n    return list(wanted)\n"
        "def write_file(top, rel, text):\n    raise AssertionError('unexpected write')\n",
        encoding="utf-8",
    )
    refresh_skill = old_forge / ".claude" / SKILL
    (refresh_skill / "SKILL.md").parent.mkdir(parents=True)
    (refresh_skill / "SKILL.md").write_text("# tracked\n", encoding="utf-8")
    repo.git("add", ".", cwd=old_forge)
    repo.git("commit", "-q", "-m", "initial", cwd=old_forge)
    before = repo.git("rev-parse", "HEAD", cwd=old_forge).strip()

    shutil.rmtree(refresh_skill)
    _link_dir(refresh_skill, shared_refresh)
    try:
        template = old_forge / "src" / "forge" / "templates" / "skill.md"
        template.parent.mkdir(parents=True)
        template.write_text("new\n", encoding="utf-8")
        repo.git("add", "src/forge/templates/skill.md", cwd=old_forge)
        repo.git("commit", "-q", "-m", "change template", cwd=old_forge)
        refresh_check = subprocess.run(
            [
                sys.executable,
                "-c",
                "from pathlib import Path; from forge.workflows import sync_output; "
                f"sync_output.refresh_merged_guides(Path({json.dumps(old_forge.as_posix())}), "
                f"{json.dumps(before)})",
            ],
            cwd=old_forge,
            capture_output=True,
            text=True,
        )
        assert refresh_check.returncode == 0, refresh_check.stdout + refresh_check.stderr
        assert (shared_refresh / "SKILL.md").read_text(encoding="utf-8") == "# shared refresh\n"
    finally:
        _unlink_dir(refresh_skill)
