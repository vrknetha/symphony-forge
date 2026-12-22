"""Codex workers' setup: forge doctor checks the pinned Codex SDK and the project's trust, and
forge doctor --fix installs the SDK.

Each test is named test_<n>_<rule> after the Done-when item of STORY it proves.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

from conftest import _install
from test_close import STORY_DOC, approve_story
from test_setup import _autoreview, _fresh_client, _stub_forge

import pytest

pytestmark = pytest.mark.platform

STORY = "FORGE-WARM-1"
PIN = "0.179.0"
UNTRUSTED = "- Codex doesn't trust this project"
APPROVE = "- Note: when Codex asks you to approve Forge's hooks, approve them"

# Stub uv: logs each call. `venv` makes a real, empty environment with the standard library's venv
# (offline, nothing installed), and `pip install` writes a stand-in SDK into it: the modules and
# the two package versions that forge doctor's probe reads, a client with the approval handler
# Forge replaces, and the test's program standing in for the bundled Codex program.
UV_STUB = """#!{python}
import json, pathlib, subprocess, sys
args = sys.argv[1:]
with open(pathlib.Path(__file__).resolve().parent / "uv-calls.jsonl", "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
if args[0] == "venv":
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", args[-1]], check=True)
else:
    site = pathlib.Path(subprocess.run(
        [args[args.index("--python") + 1], "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        capture_output=True, text=True, check=True).stdout.strip())
    (site / "openai_codex").mkdir()
    (site / "openai_codex" / "__init__.py").write_text("", encoding="utf-8")
    (site / "openai_codex" / "client.py").write_text(
        "class CodexClient:\\n    def __init__(self):\\n        self._approval_handler = None\\n",
        encoding="utf-8")
    (site / "codex_cli_bin.py").write_text(
        "def bundled_codex_path(): return " + repr({program!r}) + "\\n", encoding="utf-8")
    for name in ("openai-codex", "openai-codex-cli-bin"):
        info = site / (name.replace("-", "_") + "-{pin}.dist-info")
        info.mkdir()
        (info / "METADATA").write_text("Name: " + name + "\\nVersion: {pin}\\n", encoding="utf-8")
"""


def _program(path: Path, line: str) -> None:
    """The stand-in bundled Codex program: it runs one line, in sh (cmd on Windows)."""
    path.write_text(f"@{line}\n" if os.name == "nt" else f"#!/bin/sh\n{line}\n", encoding="utf-8")
    path.chmod(0o755)


def _workers(top: Path, kind: str) -> None:
    toml = top / "forge.toml"
    toml.write_text(re.sub(r'workers = "\w+"', f'workers = "{kind}"',
                           toml.read_text(encoding="utf-8")), encoding="utf-8")


def _signed_in_codex(repo) -> None:
    # These SDK/trust tests require a signed-in CLI, independent of the host machine.
    _install(repo.bin, "codex", f"#!{sys.executable}\nimport sys\n"
             "if sys.argv[1:] == ['login', 'status']:\n"
             "    print('Logged in using ChatGPT')\n"
             "    sys.exit(0)\n"
             "sys.exit(2)\n")


def test_11_codex_doctor(repo, gh, tmp_path, monkeypatch):
    repo.enable_sdks()
    _signed_in_codex(repo)
    client, init = _fresh_client(repo, gh, tmp_path)
    assert init.returncode == 0, init.stderr
    gh.respond("auth", "status")
    _autoreview(tmp_path, monkeypatch)
    codex_home = tmp_path / "codex"  # the user's Codex config, which records trusted projects
    codex_home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    # Both required UI skills, where each worker reads skills; test_29 covers impeccable's absence.
    claude_home = tmp_path / "claude"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_home))
    for home in (codex_home, claude_home):
        for name in ("impeccable", "emil-design-eng"):
            (home / "skills" / name).mkdir(parents=True)
            (home / "skills" / name / "SKILL.md").write_text(f"{name}\n", encoding="utf-8")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))  # never the real SDK environment
    env = tmp_path / "data" / "forge" / "codex-sdk" / f"openai-codex-{PIN}"
    shutil.rmtree(env)
    program = tmp_path / ("bundled-codex.cmd" if os.name == "nt" else "bundled-codex")
    _program(program, f"echo codex-cli {PIN}")
    hooks = _stub_forge(tmp_path, monkeypatch)
    _workers(client, "codex")
    # Default-branch file repairs now require a clean checkout at origin/main. Land the
    # worker setting so this SDK test still isolates SDK and trust problems.
    repo.git("add", "forge.toml", cwd=client)
    repo.git("commit", "--allow-empty", "-q", "-m", "Use Codex workers", cwd=client)
    repo.git("push", "-q", "origin", "main", cwd=client)

    def trust(level: str) -> None:
        (codex_home / "config.toml").write_text(
            f'[projects.{json.dumps(str(client))}]\ntrust_level = "{level}"\n', encoding="utf-8")

    # No SDK, a project Codex's config doesn't list, and no uv anywhere on PATH, even on a machine
    # that has it: --fix installs nothing and doctor gives its rows. The hook health check still
    # runs, and the note says to approve Forge's hooks.
    path = os.environ["PATH"]
    monkeypatch.setenv("PATH", os.pathsep.join(
        folder for folder in path.split(os.pathsep) if not shutil.which("uv", path=folder)))
    first = repo.forge("doctor", "--fix", cwd=client)
    assert first.returncode == 1
    assert "Installing" not in first.stdout and "Traceback" not in first.stderr
    assert first.stderr.startswith("forge doctor found 3 problem(s)"), first.stderr
    for row in ("- uv is not installed or not on PATH.\n  Fix: ",
                f"- The Codex SDK {PIN} isn't installed in {env}.\n  Fix: forge doctor --fix\n",
                UNTRUSTED, APPROVE):
        assert row in first.stdout, first.stdout
    assert not env.exists()
    # The shared event/command pairs run once, plus Codex prompt and Claude SubagentStop hooks.
    calls = hooks.read_text(encoding="utf-8")
    assert calls.count('"hook_event_name"') == 7
    assert calls.count('"hook_event_name": "SubagentStop"') == 1
    assert calls.count('"hook_event_name": "UserPromptSubmit"') == 1
    assert calls.count('"SessionEnd"') == 1
    assert calls.count("hook handoff\n") == 1
    assert calls.count("hook approval\n") == 2
    monkeypatch.setenv("PATH", path)
    _install(repo.bin, "uv", UV_STUB.format(python=sys.executable, pin=PIN, program=str(program)))

    # --fix installs the pinned SDK with uv into a fresh environment, marks it ready and checks.
    trust("trusted")
    fixed = repo.forge("doctor", "--fix", cwd=client)
    assert fixed.returncode == 0, fixed.stdout + fixed.stderr
    assert "Everything checks out" in fixed.stdout
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    calls = (repo.bin / "uv-calls.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(call) for call in calls] == [
        ["venv", "--python", "3.11", str(env)],
        ["pip", "install", "--python", str(python), f"openai-codex=={PIN}"]]
    assert (env / "forge-sdk-ready").read_text(encoding="utf-8") == f"{PIN}\n"

    # A wrong SDK version fails, and so does a bundled Codex program that says another version or
    # exits non-zero, and an SDK client with no approval handler for Forge to replace.
    metadata = next(env.rglob("openai_codex-*.dist-info")) / "METADATA"
    metadata.write_text("Name: openai-codex\nVersion: 0.150.0\n", encoding="utf-8")
    wrong_sdk = repo.forge("doctor", cwd=client)
    metadata.write_text(f"Name: openai-codex\nVersion: {PIN}\n", encoding="utf-8")
    _program(program, "echo codex-cli 0.150.0")
    wrong_program = repo.forge("doctor", cwd=client)
    _program(program, "exit 3")
    failing_program = repo.forge("doctor", cwd=client)
    _program(program, f"echo codex-cli {PIN}")
    sdk_client = next(env.rglob("openai_codex/client.py"))
    handler = sdk_client.read_text(encoding="utf-8")
    sdk_client.write_text("class CodexClient:\n    pass\n", encoding="utf-8")
    moved_handler = repo.forge("doctor", cwd=client)
    sdk_client.write_text(handler, encoding="utf-8")
    for done, said in (
            (wrong_sdk, f"openai-codex 0.150.0, openai-codex-cli-bin {PIN}, codex-cli {PIN}"),
            (wrong_program, f"openai-codex {PIN}, openai-codex-cli-bin {PIN}, codex-cli 0.150.0"),
            (failing_program, "returned non-zero exit status 3."),
            (moved_handler, "the SDK client has no _approval_handler for Forge to replace")):
        assert done.returncode == 1
        assert (f"- The Codex SDK in {env} should be openai-codex {PIN}, openai-codex-cli-bin "
                f"{PIN}, codex-cli {PIN}, but its Python says: ") in done.stdout, done.stdout
        assert f"{said}\n  Fix: forge doctor --fix\n" in done.stdout, done.stdout

    # A project marked untrusted fails doctor, and forge work refuses to start Codex in it before
    # it records any status. A task worktree gets its trusted main repo's trust.
    # The task starts the real way: from an approved story.
    doc = STORY_DOC.replace("T1", "CART")
    approve_story(repo, doc, cwd=client)
    started = repo.forge("task", "start", "SHOP/CART", cwd=client)
    assert started.returncode == 0, started.stderr
    worktree = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    _workers(worktree, "codex")  # forge init wrote the [models] table
    head = repo.git("rev-parse", "HEAD", cwd=worktree)
    refused = "Codex doesn't trust this project, so it would skip Forge's hooks; Forge starts no Codex turn here.\nNext: "
    # Only a parent folder trusted: work refuses and names the main checkout's entry to add.
    (codex_home / "config.toml").write_text(
        f'[projects.{json.dumps(str(client.parent))}]\ntrust_level = "trusted"\n', encoding="utf-8")
    parent_only = repo.forge("work", "SHOP/CART", cwd=worktree)
    assert parent_only.returncode == 1 and parent_only.stderr.startswith(
        refused + 'open Codex here and trust the project, or add trust_level = "trusted" '
        f'under [projects.{json.dumps(str(client))}] in {codex_home / "config.toml"}, the main checkout'), parent_only.stderr
    assert "a parent folder's entry does not count" in parent_only.stderr
    assert repo.git("rev-parse", "HEAD", cwd=worktree) == head
    # An untrusted entry blocks: the Next line names it.
    trust("untrusted")
    untrusted = repo.forge("doctor", cwd=client)
    assert untrusted.returncode == 1 and UNTRUSTED in untrusted.stdout, untrusted.stdout
    blocked = repo.forge("work", "SHOP/CART", cwd=worktree)
    assert blocked.stderr == (refused + f'set trust_level = "trusted" under [projects.{json.dumps(str(client))}] '
                              f'in {codex_home / "config.toml"}; a parent folder\'s entry does not count\n'), blocked.stderr
    assert repo.git("rev-parse", "HEAD", cwd=worktree) == head
    trust("trusted")
    in_worktree = repo.forge("doctor", cwd=worktree)
    assert in_worktree.returncode == 0, in_worktree.stdout + in_worktree.stderr

    # A Claude-only repo: no Codex rows or approval note, even with no SDK or trust entry, and
    # --fix installs nothing.
    shutil.rmtree(env)
    (codex_home / "config.toml").unlink()
    _workers(client, "claude")
    config = client / "forge.toml"
    config.write_text(config.read_text("utf-8").replace(
        'workers = "claude"', 'workers = "claude"\ntools = "claude"'), encoding="utf-8")
    repo.git("add", "forge.toml", cwd=client)
    repo.git("commit", "--allow-empty", "-q", "-m", "Use Claude workers", cwd=client)
    repo.git("push", "-q", "origin", "main", cwd=client)
    _install(repo.bin, "claude", "#!/bin/sh\n")
    claude = repo.forge("doctor", "--fix", cwd=client)
    assert claude.returncode == 0, claude.stdout + claude.stderr
    assert "Codex SDK" not in claude.stdout and APPROVE not in claude.stdout
    # Outside a Forge project it refuses as ever, before installing anything.
    outside = repo.forge("doctor", "--fix")
    assert outside.stderr == "This repo has no forge.toml.\nNext: forge init\n"
    assert not env.exists()
    assert len((repo.bin / "uv-calls.jsonl").read_text(encoding="utf-8").splitlines()) == 2

    # Permit both tools again: a Codex cold read needs its SDK, and reviews need trust.
    trust("trusted")
    config.write_text(config.read_text("utf-8").replace('tools = "claude"', 'tools = "both"'), "utf-8")
    repo.git("add", "forge.toml", cwd=client)
    repo.git("commit", "--allow-empty", "-q", "-m", "Permit both tools", cwd=client)
    repo.git("push", "-q", "origin", "main", cwd=client)
    _install(repo.bin, "codex", "#!/bin/sh\n")
    monkeypatch.setenv("CLAUDECODE", "1")
    reader = repo.forge("doctor", cwd=client)
    assert reader.returncode == 1
    assert f"- The Codex SDK {PIN} isn't installed in {env}.\n  Fix: forge doctor --fix\n" in (
        reader.stdout)
    fixed = repo.forge("doctor", "--fix", cwd=client)
    assert fixed.returncode == 0, fixed.stdout + fixed.stderr
    assert (env / "forge-sdk-ready").read_text(encoding="utf-8") == f"{PIN}\n"
