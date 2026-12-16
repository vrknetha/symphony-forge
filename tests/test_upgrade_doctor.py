STORY = "FORGE-UPGRADE-1"
"""Doctor says which Forge version it compares the synced files with.

Each test is named test_<n>_ after the story's Done-when item it proves.
"""
import json
import os
import re
import sys

import pytest

from conftest import _install, machine_cores

from test_doctor_fix_files import _land, _set
from test_host_access import without_host_access
from test_setup import _autoreview, _fresh_client, _stub_forge, _version
from test_setup import doctor_sdks, sdk_data  # noqa: F401
from test_runs_wait_for_machine_load import runner_process_list

INSTALL = "uv tool install symphony-forge=={pin}"


def _compared(installed: str, pinned: str) -> str:
    if pinned == installed:
        return f"- Note: doctor compared the synced files with the installed Forge {installed}.\n"
    return (f"- Note: doctor compared the synced files with the installed Forge {installed}, not "
            f"the pinned {pinned}.\n  To check with {pinned}: {INSTALL.format(pin=pinned.removeprefix('v'))}, then "
            "run forge doctor again.\n")


# Old contract: the comparison note appeared only when the pin differed from the installed Forge,
# so a failing doctor with a matching pin never said which version it compared with. New
# contract: it says so whenever it compared, drifted or clean, whatever else fails, and says it
# couldn't compare, and why, when forge sync can't work out what it would write.
@pytest.mark.platform
@pytest.mark.parametrize("case", ["clean", "drifted", "old pin clean", "old pin drifted",
                                  "all is well", "can't compare"])
def test_5_doctor_says_which_forge_version_it_compares_with(repo, gh, tmp_path, monkeypatch,
                                                            case, request):
    machine_cores(repo, 6)
    # The exact-output contract describes a machine without a runner, including on CI hosts.
    if os.name != "nt":
        runner_process_list(repo).write_text("", encoding="utf-8")
    client, init = _fresh_client(repo, gh, tmp_path)
    assert init.returncode == 0, init.stderr
    gh.respond("auth", "status")
    _autoreview(tmp_path, monkeypatch)
    installed = "v" + _version(repo).removeprefix("v")
    toml = client / "forge.toml"
    pinned = "v0.0.1" if case.startswith("old pin") else installed
    drift = case.endswith("drifted")
    if drift:  # an older Forge's file on the default branch; a change by hand would be held back
        _land(repo, client, "Upgrade Forge", lambda folder: _set(
            folder, ".claude/skills/remote-approval/SKILL.md", "old\n"), forge=True)
    # Land before the local pin edit: Windows writes CRLF, so the helper's remote pin commits
    # can change forge.toml's bytes even when the final version is unchanged.
    toml.write_text(re.sub(r'version = ".*"', f'version = "{pinned}"',
                           toml.read_text(encoding="utf-8"), count=1), encoding="utf-8",
                    newline="\r\n")
    if case == "can't compare":  # a broken Forge block stops forge sync working out its files
        (client / "AGENTS.md").write_text("<!-- forge:end -->\nOurs.\n<!-- forge:begin -->\n",
                                          encoding="utf-8")
    if case == "all is well":
        request.getfixturevalue("doctor_sdks")
        toml.write_text(toml.read_text(encoding="utf-8").replace(
            'workers = "claude"', 'tools = "claude"\nworkers = "claude"', 1), encoding="utf-8")
        (tmp_path / "home").mkdir()
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
        codex_home = tmp_path / "codex"
        codex_home.mkdir()
        monkeypatch.setenv("CODEX_HOME", str(codex_home))
        (codex_home / "config.toml").write_text(
            f'[projects.{json.dumps(str(client))}]\ntrust_level = "trusted"\n', encoding="utf-8")
        _install(repo.bin, "claude", f"#!{sys.executable}\nprint('2.1.291 (Claude Code)')\n")
        _stub_forge(tmp_path, monkeypatch)
    else:
        gh.respond("auth", "status", exit=1)  # another check fails too

    done = repo.forge("doctor", cwd=client)

    if case == "all is well":
        assert done.returncode == 0, done.stdout + done.stderr
        # The Claude-only verdict includes comparison and machine details without Codex speed.
        assert without_host_access(done.stdout) == (f"Everything checks out for Forge {installed}.\n"
                               + _compared(installed, installed)
                               + "This machine: 6 cores, so 3 agents at once and 3 test processes shared by all runs.\n"
                               + "Memory: 8.0 GB free, floor 1.6 GB.\n"
                               + "Test processes in use: 0. Busy runners: 0 (0 cores reserved).\n"), done.stdout
        return
    assert done.returncode == 1, done.stdout + done.stderr
    assert "- gh is not signed in to GitHub.\n  Fix: gh auth login\n" in done.stdout, done.stdout
    if case == "can't compare":
        assert ("- doctor couldn't compare the synced files with what forge sync writes: "
                "AGENTS.md has a broken Forge block; keep one <!-- forge:begin --> line and, after "
                "it, one <!-- forge:end --> line.\n  Fix: forge sync\n") in done.stdout, done.stdout
        assert "compared the synced files with the installed Forge" not in done.stdout, done.stdout
        assert "differs from what forge sync writes" not in done.stdout, done.stdout
        return
    assert _compared(installed, pinned) in done.stdout, done.stdout
    # Old contract: the drift row's fix was forge sync. New: doctor --fix repairs it.
    row = (f".claude/skills/remote-approval/SKILL.md differs from what forge sync writes for "
           f"the installed Forge {installed}.\n  Fix: forge doctor --fix\n")
    assert (row in done.stdout) == drift, done.stdout
