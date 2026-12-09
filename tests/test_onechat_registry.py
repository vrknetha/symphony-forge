"""Forge remembers the main checkout after a successful setup or next command."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from test_setup import _fresh_client

import pytest

STORY = "FORGE-ONECHAT-1"


@pytest.mark.platform
def test_2_successful_commands_remember_one_main_checkout(repo, gh, tmp_path, monkeypatch):
    config = tmp_path / "config"
    monkeypatch.setenv("APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME", str(config))
    registry = config / "forge" / "repos"

    # A successful command before forge.toml exists cannot register a repo.
    assert repo.forge("next").returncode == 0
    assert not registry.exists()

    client, init = _fresh_client(repo, gh, tmp_path)
    assert init.returncode == 0, init.stderr
    assert registry.read_text(encoding="utf-8").splitlines() == [str(client.resolve())]

    repo.git("worktree", "add", "-q", "-b", "task/remember", str(tmp_path / "other-tree"),
             cwd=client)
    tree = tmp_path / "other-tree"
    assert repo.forge("next", cwd=tree).returncode == 0
    assert registry.read_text(encoding="utf-8").splitlines() == [str(client.resolve())]

    registry.unlink()
    synced = repo.forge("sync", cwd=tree)
    assert synced.returncode == 0, synced.stderr
    assert registry.read_text(encoding="utf-8").splitlines() == [str(client.resolve())]

    registry.unlink()
    assert repo.forge("sync", "--not-a-flag", cwd=tree).returncode != 0
    assert not registry.exists()
    assert repo.forge("next", cwd=tree).returncode == 0
    assert registry.read_text(encoding="utf-8").splitlines() == [str(client.resolve())]

    no_config = tmp_path / "no-config"
    no_config.mkdir()
    registry.write_text("\n".join((str(client), str(tmp_path / "missing"),
                                    str(no_config), str(client))) + "\n", encoding="utf-8")
    # APPROVE is the first command that will consume the reader; exercise its exported file
    # boundary now without adding a test-only Forge command.
    src = Path(__file__).resolve().parents[1] / "src"
    read = subprocess.run(
        [sys.executable, "-c", "import json, sys; sys.path.insert(0, sys.argv[1]); "
         "from forge.machine import remembered; "
         "print(json.dumps([str(path) for path in remembered()]))", str(src)],
        capture_output=True, text=True, check=True)
    assert json.loads(read.stdout) == [str(client.resolve())]

    registry.unlink()
    registry.mkdir()
    assert repo.forge("next").returncode == 0

    if os.name != "nt":
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        fallback = home / ".config" / "forge" / "repos"
        next_step = repo.forge("next", cwd=tree)
        assert next_step.returncode == 0, next_step.stderr
        assert fallback.read_text(encoding="utf-8").splitlines() == [str(client.resolve())]
