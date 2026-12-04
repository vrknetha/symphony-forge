"""Forge's CI checks report an old Git before running checkout checks."""
import json
import os
import shutil
import sys

import pytest

from conftest import FORGE_SHIM, ROOT, Repo, _install

STORY = "issue-251-on-a-ci-runner-with-git-older"


@pytest.mark.parametrize("command", [
    ("hook", "pr-check", "--base", "base", "--head", "head", "--branch", "fix/example"),
    ("test", "--change"),
    ("doctor",),
])
@pytest.mark.parametrize(("version", "supported"), [
    ("2.34.1", False),
    ("2.37.9", False),
    ("2.38.0", True),
    ("2.47.1.windows.1", True),
])
def test_1_ci_commands_require_supported_git(tmp_path, monkeypatch, command, version, supported):
    real_git = shutil.which("git")
    _install(tmp_path, "forge", FORGE_SHIM.format(python=sys.executable, src=str(ROOT / "src")))
    _install(tmp_path, "git", f'''#!{sys.executable}
import json, pathlib, subprocess, sys
args = sys.argv[1:]
with pathlib.Path("git-calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
if args == ["--version"]:
    print("git version {version}")
else:
    sys.exit(subprocess.run([{real_git!r}, *args]).returncode)
''')
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))

    result = Repo(tmp_path, tmp_path).forge(*command)

    assert result.returncode == 1
    calls = [json.loads(line) for line in (tmp_path / "git-calls.jsonl").read_text("utf-8").splitlines()]
    assert calls[0] == ["--version"]
    assert calls.count(["--version"]) == 1
    if supported:
        assert "git repo" in result.stderr.lower(), result.stderr
    else:
        assert version in result.stderr, result.stderr
        assert "Git 2.38 or newer" in result.stderr
        assert "ppa:git-core/ppa" in result.stderr
        assert len(result.stderr.splitlines()) == 1
        assert not result.stdout
        assert calls == [["--version"]]
