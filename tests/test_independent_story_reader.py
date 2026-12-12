"""A story gets an independent reader even when the author is the default reviewer."""
import sys

import pytest

from conftest import ROOT, _install
from test_antigravity_build import install_agy
from test_readloop_rounds import _setup
from test_worker import calls

STORY = "FIX-FORGE-STOPS-AND-ASKS-THE-OWNER-TO-EDIT-F"


@pytest.mark.platform
@pytest.mark.parametrize("backup, unavailable, expected", [
    ("antigravity", "", "antigravity"),
    ("claude", "claude", "antigravity"),
    ("antigravity", "antigravity", "claude"),
    ("antigravity", "missing", "claude"),
    ("codex", "", "claude"),
    ("claude", "both", ""),
])
def test_1_story_uses_the_first_signed_in_independent_reader(
        repo, monkeypatch, tmp_path, sdk_data, backup, unavailable, expected):
    reader = _setup(repo, monkeypatch, tmp_path, sdk_data, "claude")
    # The backup landed after this story started. The local reviewer still takes priority.
    settings = (repo.path / "forge.toml").read_text("utf-8")
    repo.write("forge.toml", f'review_backup = "{backup}"\n' + settings)
    repo.git("commit", "-qam", "Choose a backup")
    repo.git("push", "-q", "origin", "main")
    repo.write("forge.local.toml", 'reviews = "codex"\n')
    log = install_agy(repo, monkeypatch)
    monkeypatch.setenv("AUTOREVIEW", str(ROOT / "tests/fixtures/autoreview-cde3fcb2/scripts/autoreview"))
    monkeypatch.setenv("STUB_AGY_REVIEW", "No findings.")
    if unavailable == "missing":
        monkeypatch.setenv("AGY_BIN", str(tmp_path / "missing-agy"))
    if unavailable in ("antigravity", "both"):
        monkeypatch.setenv("STUB_AGY_SIGNED_OUT", "1")
    status = "false" if unavailable in ("claude", "both") else "true"
    _install(repo.bin, "claude", f"""#!{sys.executable}
print('{{"loggedIn": {status}}}')
""")
    result = reader.read()
    if expected:
        assert result.returncode == 0, result.stdout + result.stderr
        assert "cold read of plans/SHOP.md found nothing" in result.stdout
    else:
        assert result.returncode == 1
        assert "Claude Code is signed out" in result.stderr
        assert "Antigravity is signed out" in result.stderr
        assert "forge doctor" in result.stderr
    assert bool(reader.calls()) == (expected == "claude")
    assert any(row.get("method") == "session/prompt" for row in calls(log)) == (expected == "antigravity")
