"""The doctor command describes the access used by each Forge tool."""
from __future__ import annotations

import json
import re
from pathlib import Path

STORY = "FORGE-HOST-ACCESS"


def host_access_block(output: str) -> str:
    """Return the one report block printed by doctor and init."""
    heading = "\nHost access\n"
    assert output.count(heading) == 1, output
    return output.split(heading, 1)[1].partition("\n\n")[0]


def without_host_access(output: str) -> str:
    """Keep readiness and other existing output separate from the new report."""
    return re.sub(r"(?m)^Host access\n(?:  (?:Builds|Reviews|Cold reads|Asks): .*\n)+\n?", "", output)


def _rows(output: str) -> dict[str, str]:
    block = host_access_block(output)
    rows = dict(line.removeprefix("  ").split(": ", 1) for line in block.splitlines())
    assert set(rows) == {"Builds", "Reviews", "Cold reads", "Asks"}, block
    return rows


def _doctor(repo, client: Path, local: str):
    (client / "forge.local.toml").write_text(local, encoding="utf-8")
    return repo.forge("doctor", cwd=client)


def test_1_doctor_reports_host_routes(repo, gh, tmp_path, monkeypatch):
    from test_fix_new_repos_get_claude_as_their_worker_by import _new_repo

    version = repo.forge("--version").stdout.split()[-1]
    client = _new_repo(repo, gh, tmp_path, f'version = "{version}"\ncodex_fast = "needed"\n'
                       'review_backup = "claude"\nboxes = "ssh"\n')
    initialized = repo.forge("init", "--actions", "yes", cwd=client)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    mixed = _doctor(repo, client, 'tools = "both"\nworkers = "split"\n')
    rows = _rows(mixed.stdout)
    assert "user-facing work, Claude Code runs in the background" in rows["Builds"]
    assert "bypasses permission prompts" in rows["Builds"]
    assert "other work, Codex runs as a native agent" in rows["Builds"]
    assert "full host access" in rows["Builds"] and "full-access sandbox" in rows["Builds"]
    for name in ("Builds", "Reviews", "Cold reads"):
        assert "remote Linux" in rows[name] and "local fallback" in rows[name]
    assert "on this machine" in rows["Asks"]
    assert "Autoreview" in rows["Reviews"] and "Codex" in rows["Reviews"]
    assert "Configured backup: Claude Code" in rows["Reviews"]
    assert "restricted" in rows["Reviews"] and "web search" in rows["Reviews"]
    assert "An available saved reader takes priority" in rows["Cold reads"]
    assert "A coordinator must start the read." in rows["Cold reads"]
    assert "With Codex coordinating, Claude Code" in rows["Cold reads"]
    assert "plan mode" in rows["Cold reads"]
    assert rows["Asks"].startswith("Claude Code (session default")
    assert "Antigravity" not in rows["Asks"]
    assert "--model overrides this choice for one call." in rows["Asks"]

    monkeypatch.delenv("CODEX_THREAD_ID")
    single = _doctor(repo, client, 'tools = "claude"\nworkers = "codex"\n')
    rows = _rows(single.stdout)
    for name in ("Builds", "Reviews", "Cold reads"):
        assert "Claude Code" in rows[name] and "Codex" not in rows[name]
    assert rows["Asks"].startswith("Codex (session default")
    assert "read-only" in rows["Asks"]

    repo.git("checkout", "-b", "task/SHOP-T1", cwd=client)
    state = client / ".factory/stories/SHOP/tasks/T1.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"branch": "task/SHOP-T1", "tool": "claude"}), encoding="utf-8")
    item = _doctor(repo, client, 'workers = "codex"\nreviews = "codex"\n'
                   '[models.ask]\nmodel = "gemini-4-neon"\neffort = "high"\n')
    rows = _rows(item.stdout)
    assert rows["Builds"].startswith("For this item, Claude Code")
    assert "excludes current and earlier builders" in rows["Reviews"]
    assert rows["Asks"].startswith("Antigravity (configured model")


def test_2_doctor_explains_antigravity_read_reach(repo, gh, tmp_path):
    from test_setup import _fresh_client

    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    gh.respond("auth", "status", exit=1)
    checked = _doctor(repo, client, 'workers = "antigravity"\nreviews = "antigravity"\n'
                      '[models.ask]\nmodel = "gemini-4-neon"\neffort = "high"\n')
    assert checked.returncode == 1 and "gh is not signed in to GitHub" in checked.stdout
    rows = _rows(checked.stdout)
    assert "full profile" in rows["Builds"] and "command guard" in rows["Builds"]
    for row in (rows["Reviews"], rows["Cold reads"], rows["Asks"]):
        assert "Antigravity" in row and "disposable checkout copy" in row
        assert "read files outside the copy" in row
        assert "direct write tools, built-in web tools and connected tool servers are blocked" in row
        assert "Allowed shell commands can write files outside the copy and reach the network" in row
        assert "host permissions" in row and "command guard" in row


def test_4_synced_guides_explain_when_to_relay_host_access(repo):
    from test_tools_guide import sync_guides

    sync_guides(repo)
    for host in (".claude", ".codex"):
        guides = repo.path / host / "skills/forge"

        def section(file, title):
            body = (guides / file).read_text("utf-8").split(f"## {title}\n", 1)[1]
            return " ".join(body.partition("\n## ")[0].split())

        laptop = section("SKILL.md", "Laptop setup and after cloning")
        setup = section("settings-reference.md", "Set up or repair Forge")
        tools = section("settings-reference.md", "Change tests, tools or reviewers")
        for instructions in (laptop, setup):
            assert "At setup, show the user the exact Host access block from `forge init` or `forge doctor`" in instructions
        for instructions in (laptop, tools):
            assert "After a tool change takes effect, run `forge doctor`" in instructions
            assert "Show the user the exact Host access block from that run" in instructions
