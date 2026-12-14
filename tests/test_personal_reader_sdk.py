"""A local reviewer gets its SDK from doctor and sync when tools names the other family."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

import pytest

from conftest import _install, patient
from test_antigravity_setup import _install_autoreview
from test_close import CLEAN, GREEN, Forge
from test_setup import _fresh_client
from test_story import DOC, approved_constitution, new_story

STORY = "who-reviews-or-cold-reads-cannot-be-swit"
pytestmark = pytest.mark.platform

UV_STUB = r"""#!{python}
import json, pathlib, shutil, subprocess, sys

here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
with (here / "uv-sdk-calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\n")
if args[0] == "venv":
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", args[-1]], check=True)
else:
    env = pathlib.Path(args[args.index("--python") + 1]).parent.parent
    shutil.rmtree(env)
    shutil.copytree({seed!r}, env, symlinks=True)
"""


@pytest.mark.parametrize("tools,reader,command", [
    ("codex", "claude", ("doctor", "--fix")),
    ("claude", "codex", ("doctor", "--fix")),
    ("codex", "claude", ("sync",)),
    ("claude", "codex", ("sync",)),
])
def test_3_local_reviews_installs_the_reader_sdk(repo, gh, tmp_path, monkeypatch,
                                                  tools, reader, command):
    repo.enable_sdks()
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    (client / "forge.local.toml").write_text(
        f'tools = "{tools}"\nworkers = "{tools}"\nreviews = "{reader}"\n',
        encoding="utf-8")

    data = Path(os.environ["XDG_DATA_HOME"])
    sdk_root = data / "forge" / ("codex-sdk" if reader == "codex" else "claude-sdk")
    sdk_env, = (path for path in sdk_root.iterdir() if path.is_dir())
    sdk_pin = (sdk_env / "forge-sdk-ready").read_text(encoding="utf-8").strip()
    seed = tmp_path / "sdk-seed"
    shutil.copytree(sdk_env, seed, symlinks=True)
    (seed / "forge-sdk-ready").unlink()
    patient(lambda: shutil.rmtree(sdk_env))

    uv_stub = UV_STUB.replace("{python}", sys.executable).replace(
        "{seed!r}", repr(seed.as_posix()))
    _install(repo.bin, "uv", uv_stub)
    calls_path = repo.bin / "uv-sdk-calls.jsonl"
    calls_path.write_text("", encoding="utf-8")
    if reader == "codex":
        gh.respond("auth", "status")
        codex_home = tmp_path / "codex-home"
        codex_home.mkdir()
        (codex_home / "config.toml").write_text(
            f'[projects.{json.dumps(str(client.resolve()))}]\ntrust_level = "trusted"\n',
            encoding="utf-8")
        monkeypatch.setenv("CODEX_HOME", str(codex_home))
        program = repo.bin / ("doctor-codex.cmd" if os.name == "nt" else "doctor-codex")
        _install(repo.bin, "doctor-codex", f'#!{sys.executable}\nimport sys\n'
                 f'print("codex-cli {sdk_pin}" if sys.argv[1:] == ["--version"] '
                 'else "Logged in using ChatGPT")\n')
        monkeypatch.setenv("CODEX_BIN", str(program))

    result = repo.forge(*command, cwd=client)

    package = "openai-codex" if reader == "codex" else "claude-agent-sdk"
    calls = [json.loads(line) for line in calls_path.read_text(encoding="utf-8").splitlines()]
    assert any(call[-1] == f"{package}=={sdk_pin}" for call in calls), result.stdout + result.stderr
    label = "Codex" if reader == "codex" else "Claude Agent"
    assert f"Installed the {label} SDK {sdk_pin}" in result.stdout, result.stdout + result.stderr
    if command == ("sync",):
        assert result.returncode == 0, result.stdout + result.stderr


TWO_SDK_UV_STUB = r"""#!{python}
import json, pathlib, shutil, subprocess, sys

here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
with (here / "uv-sdk-calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\n")
if args[0] == "venv":
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", args[-1]], check=True)
elif args[:2] == ["pip", "install"]:
    env = pathlib.Path(args[args.index("--python") + 1]).parent.parent
    seeds = {seeds!r}
    package = args[-1].split("==", 1)[0]
    shutil.rmtree(env)
    shutil.copytree(seeds[package], env, symlinks=True)
"""


def test_4_setup_prepares_only_selected_routes(repo, gh, tmp_path, monkeypatch):
    # Audit: protects selective SDK setup from initial forge init through sync/doctor,
    # CLI-backed Autoreview without SDKs, explicit reader SDK repair + forge read,
    # background Claude SDK, and two-tool cold reads.
    # Regression: installing an unused SDK at init/sync/doctor when the other CLI is on PATH,
    # or skipping a needed SDK.
    # Closest: test_3_local_reviews_installs_the_reader_sdk (does not cover init/native no-SDK
    # routes, CLI Autoreview without SDKs, background Claude route, or two-tool Claude->Codex read).
    # No production seam needed; exercises real init, sync, doctor, close, and read commands.
    repo.enable_sdks()
    source_data = Path(os.environ["XDG_DATA_HOME"])
    clean_data = tmp_path / "clean-data"
    seeds = {}
    pins = {}
    sdk_envs = {}
    for family, folder, package in (
        ("codex", "codex-sdk", "openai-codex"),
        ("claude", "claude-sdk", "claude-agent-sdk"),
    ):
        sdk_root = source_data / "forge" / folder
        sdk_env, = (path for path in sdk_root.iterdir() if path.is_dir())
        pins[family] = (sdk_env / "forge-sdk-ready").read_text(encoding="utf-8").strip()
        seed = tmp_path / f"seed-{family}"
        shutil.copytree(sdk_env, seed, symlinks=True)
        (seed / "forge-sdk-ready").unlink()
        seeds[package] = seed.as_posix()
        sdk_envs[family] = clean_data / "forge" / folder / sdk_env.name
    monkeypatch.setenv("XDG_DATA_HOME", str(clean_data))

    _install(
        repo.bin, "uv",
        TWO_SDK_UV_STUB.replace("{python}", sys.executable).replace("{seeds!r}", repr(seeds)),
    )
    calls_path = repo.bin / "uv-sdk-calls.jsonl"
    calls_path.write_text("", encoding="utf-8")
    _install(repo.bin, "claude", f'#!{sys.executable}\nimport sys\n'
             'print("2.1.300 (Claude Code)" if sys.argv[1:] == ["--version"] else "Logged in")\n')
    _install(repo.bin, "codex", f'#!{sys.executable}\nimport sys\n'
             f'print("codex-cli {pins["codex"]}" if sys.argv[1:] == ["--version"] '
             'else "Logged in using ChatGPT")\n')
    monkeypatch.delenv("CODEX_BIN", raising=False)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    _install_autoreview(tmp_path, monkeypatch)

    def clear_sdks():
        for env_dir in sdk_envs.values():
            if env_dir.exists():
                patient(lambda p=env_dir: shutil.rmtree(p))
        calls_path.write_text("", encoding="utf-8")

    def uv_installs():
        return [
            json.loads(line)[-1]
            for line in calls_path.read_text(encoding="utf-8").splitlines()
            if json.loads(line)[:2] == ["pip", "install"]
        ]

    # 1. Fresh repo setup in a Claude coordinating chat with tools="claude", workers="claude",
    # no reviews, FORGE_NO_RUNNER=1, both CLIs on PATH, and neither private SDK installed:
    # init, sync, and doctor keep both SDKs absent.
    assert not sdk_envs["codex"].exists()
    assert not sdk_envs["claude"].exists()
    gh.respond("auth", "status")
    client, initialized = _fresh_client(repo, gh, tmp_path, "--tools", "claude")
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    assert uv_installs() == []
    assert not sdk_envs["codex"].exists()
    assert not sdk_envs["claude"].exists()
    for host in (".claude", ".codex"):
        guide = (client / host / "skills/forge/SKILL.md").read_text(encoding="utf-8")
        assert "install a private Codex or Claude Agent SDK only for configured routes that use it" in guide
        assert "existing repos get them when upgraded with `forge upgrade <release>`" in guide
        assert "pass a mechanical review check without calling a model" in guide

    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    (codex_home / "config.toml").write_text(
        f'[projects.{json.dumps(str(client.resolve()))}]\ntrust_level = "trusted"\n',
        encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    for cmd in (("sync",), ("doctor",), ("doctor", "--fix")):
        done = repo.forge(*cmd, cwd=client)
        assert done.returncode == 0, f"{cmd}: {done.stdout}\n{done.stderr}"
    assert uv_installs() == []
    assert not sdk_envs["codex"].exists()
    assert not sdk_envs["claude"].exists()

    # Native Codex work with codex_fast = "needed" in a Codex chat also needs neither SDK.
    config_path = client / "forge.toml"
    original_toml = config_path.read_text(encoding="utf-8")
    head_before = repo.git("rev-parse", "HEAD", cwd=client)
    config_path.write_text(
        re.sub(r'^codex_fast = ".*"$', 'codex_fast = "needed"', original_toml, flags=re.M)
        if 'codex_fast =' in original_toml else 'codex_fast = "needed"\n' + original_toml,
        encoding="utf-8",
    )
    no_hooks = tmp_path / "no-hooks"
    no_hooks.mkdir()
    repo.git("add", "forge.toml", cwd=client)
    repo.git("-c", f"core.hooksPath={no_hooks}", "commit", "-q", "-m", "Enable codex_fast needed", cwd=client)
    repo.git("-c", f"core.hooksPath={no_hooks}", "push", "-q", "origin", "main", cwd=client)
    (client / "forge.local.toml").write_text('tools = "codex"\nworkers = "codex"\n', encoding="utf-8")
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "codex-native-chat")
    for cmd in (("sync",), ("doctor", "--fix")):
        done = repo.forge(*cmd, cwd=client)
        assert done.returncode == 0, f"{cmd}: {done.stdout}\n{done.stderr}"
    assert uv_installs() == []
    assert not sdk_envs["codex"].exists()
    assert not sdk_envs["claude"].exists()

    # Restore Claude coordinating chat and switch to live stage so a code fix can close.
    repo.git("reset", "--hard", "-q", head_before, cwd=client)
    live_toml = re.sub(r'^stage = "prototype"$', 'stage = "live"', original_toml, flags=re.M)
    config_path.write_text(live_toml, encoding="utf-8")
    repo.git("add", "forge.toml", cwd=client)
    repo.git("-c", f"core.hooksPath={no_hooks}", "commit", "-q", "-m", "Mark repo live", cwd=client)
    repo.git("-c", f"core.hooksPath={no_hooks}", "push", "-q", "--force", "origin", "main", cwd=client)
    (client / "forge.local.toml").write_text('tools = "claude"\nworkers = "claude"\n', encoding="utf-8")
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")

    # 2. Claude-built code fix closed with --reviewer codex uses pinned Autoreview CLI without SDKs.
    client_repo = type(repo)(client, repo.bin)
    fixture = Forge(client_repo, gh, tmp_path)
    fixture.reviews(CLEAN)
    fixture.checks(GREEN)
    gh.respond("pr", "list", stdout="[]")
    gh.respond("pr", "create", stdout="https://github.com/acme/client/pull/12\n")
    gh.respond("pr", "edit")
    gh.respond("pr", "ready")
    started = repo.forge("fix", "start", "Add status helper", "--done",
                         "The helper returns ok", cwd=client)
    assert started.returncode == 0, started.stdout + started.stderr
    first = started.stdout.splitlines()[0]
    item = re.search(r"Started fix ([a-z0-9-]+) on fix/", first)[1]
    where = Path(first.rsplit(" in ", 1)[1].rstrip("."))
    state_file = where / f".factory/fixes/{item}.json"
    state = json.loads(state_file.read_text(encoding="utf-8"))
    state["steps"].append({"step": "work", "tool": "claude", "at": "2026-12-14T00:00:00+00:00"})
    state_file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    (where / "helper.py").write_text("def status():\n    return 'ok'\n", encoding="utf-8")
    repo.git("add", "helper.py", str(state_file.relative_to(where)), cwd=where)
    repo.git(
        "-c", f"core.hooksPath={no_hooks}", "commit", "-q",
        "-m", "Add helper",
        "-m", "Proof list:\n- Done when: check: helper returns ok",
        cwd=where,
    )
    closed = repo.forge("close", item, "--reviewer", "codex", cwd=where)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    [review_call] = fixture.review_calls()
    assert review_call["args"][review_call["args"].index("--engine") + 1] == "codex"
    assert not sdk_envs["codex"].exists()
    assert not sdk_envs["claude"].exists()

    # 3. Explicit reviews = "codex": sync and doctor prepare only Codex SDK, and forge read works.
    (client / "forge.local.toml").write_text(
        'tools = "claude"\nworkers = "claude"\nreviews = "codex"\n', encoding="utf-8")
    checked = repo.forge("doctor", cwd=client)
    assert checked.returncode == 1, checked.stdout + checked.stderr
    assert f"The Codex SDK {pins['codex']} isn't installed" in checked.stdout
    assert "Claude Agent SDK" not in checked.stdout

    repaired = repo.forge("doctor", "--fix", cwd=client)
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    assert uv_installs() == [f"openai-codex=={pins['codex']}"]
    assert sdk_envs["codex"].exists()
    assert not sdk_envs["claude"].exists()

    clear_sdks()
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    assert uv_installs() == [f"openai-codex=={pins['codex']}"]
    assert sdk_envs["codex"].exists()
    assert not sdk_envs["claude"].exists()

    # Seed a story and run forge read using the repaired Codex SDK while Claude SDK stays absent.
    approved_constitution(client_repo)
    repo.git("-c", f"core.hooksPath={no_hooks}", "push", "-q", "origin", "main", cwd=client)
    story_dir = new_story(client_repo, "ROUTES")
    (story_dir / "plans/ROUTES.md").write_text(DOC, encoding="utf-8")
    codex_server = repo.bin / ("codex-app-server.cmd" if os.name == "nt" else "codex-app-server")
    monkeypatch.setenv("CODEX_BIN", str(codex_server))
    read_one = repo.forge("read", "ROUTES", cwd=story_dir)
    assert read_one.returncode == 0, read_one.stdout + read_one.stderr
    assert not sdk_envs["claude"].exists()

    # 4. Configured background Claude route requires Claude Agent SDK only.
    clear_sdks()
    (client / "forge.local.toml").write_text('tools = "claude"\nworkers = "claude"\n', encoding="utf-8")
    monkeypatch.setenv("FORGE_RUNNER", "1")
    bg_check = repo.forge("doctor", cwd=client)
    assert bg_check.returncode == 1, bg_check.stdout + bg_check.stderr
    assert f"The Claude Agent SDK {pins['claude']} isn't installed" in bg_check.stdout
    assert "Codex SDK" not in bg_check.stdout
    bg_fix = repo.forge("doctor", "--fix", cwd=client)
    assert bg_fix.returncode == 0, bg_fix.stdout + bg_fix.stderr
    assert uv_installs() == [f"claude-agent-sdk=={pins['claude']}"]
    assert sdk_envs["claude"].exists()
    assert not sdk_envs["codex"].exists()

    # 5. tools = "both" with workers = "claude" prepares both SDKs and supports Codex read from Claude.
    monkeypatch.delenv("FORGE_RUNNER", raising=False)
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    clear_sdks()
    (client / "forge.local.toml").write_text('tools = "both"\nworkers = "claude"\n', encoding="utf-8")
    synced_both = repo.forge("sync", cwd=client)
    assert synced_both.returncode == 0, synced_both.stdout + synced_both.stderr
    assert uv_installs() == [
        f"openai-codex=={pins['codex']}",
        f"claude-agent-sdk=={pins['claude']}",
    ]
    assert sdk_envs["codex"].exists()
    assert sdk_envs["claude"].exists()
    checked_both = repo.forge("doctor", cwd=client)
    assert checked_both.returncode == 0, checked_both.stdout + checked_both.stderr
    both_story_dir = new_story(client_repo, "BOTH")
    (both_story_dir / "plans/BOTH.md").write_text(DOC, encoding="utf-8")
    read_both = repo.forge("read", "BOTH", cwd=both_story_dir)
    assert read_both.returncode == 0, read_both.stdout + read_both.stderr
