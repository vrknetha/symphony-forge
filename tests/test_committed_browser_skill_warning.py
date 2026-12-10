"""Doctor preserves a committed browser skill edit and warns that sync can overwrite it."""
from __future__ import annotations

import json

import pytest

from test_doctor_fix_files import _client, _land, _set
from test_setup import _hooks_folder, _stub_forge
from test_setup import doctor_sdks, sdk_data  # noqa: F401

pytestmark = pytest.mark.platform

STORY = "FIX-DOCTOR-TREATS-A-COMMITTED-EDIT-TO-A-SHIP"


def test_1_committed_browser_skill_edit_warns_and_allows_hook_repair(
        repo, gh, tmp_path, monkeypatch, request):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    client = _client(repo, gh, tmp_path, monkeypatch)
    request.getfixturevalue("doctor_sdks")
    _set(tmp_path / "codex-home", "config.toml",
         f'[projects.{json.dumps(str(client))}]\ntrust_level = "trusted"\n')
    _stub_forge(tmp_path, monkeypatch)
    rel = ".claude/skills/playwright-tests/SKILL.md"
    skill = client / rel
    edited = skill.read_text(encoding="utf-8") + "\nUse the team's browser test environment.\n"
    _land(repo, client, "Keep our browser instructions", lambda folder: _set(folder, rel, edited))

    checked = repo.forge("doctor", cwd=client)
    assert checked.returncode == 0, checked.stdout + checked.stderr
    warning = next(line for line in checked.stdout.splitlines() if line.startswith(f"- Warning: {rel}"))
    assert "forge doctor --fix can install Git hooks and keep this edit" in warning
    assert "forge sync can overwrite it" in warning
    assert "move your change out of this file" not in checked.stdout

    hook = _hooks_folder(client) / "pre-push"
    hook.unlink()
    repaired = repo.forge("doctor", "--fix", cwd=client)
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    assert hook.is_file()
    assert skill.read_text(encoding="utf-8") == edited
    assert repo.git("status", "--porcelain", cwd=client) == ""
