"""Mismatched forge.local.toml model overrides run through the kit instead of spawning unloaded native roles."""
import json
import os
import re
from pathlib import Path

import pytest

from conftest import ROOT, _install
from test_conflicting_pull_requests_stop_check_waits import _publish_default
from test_setup import _fresh_client
from test_task import story
from test_tools_session_hold import Session
from test_worker import calls, install_claude

STORY = "fix/review-finding-left-open-by-forge-tools"

SHARED_MODELS = {
    "claude": (
        '[models.build.claude]\nmodel = "sonnet"\neffort = "medium"\n'
        '[models.fix.claude]\nmodel = "sonnet"\neffort = "low"\n'
        '[models.lite.claude]\nmodel = "haiku"\neffort = "low"\n'
        '[models.design.claude]\nmodel = "sonnet"\neffort = "high"\n'
    ),
    "codex": (
        '[models.build.codex]\nmodel = "gpt-6-sol"\neffort = "high"\n'
        '[models.fix.codex]\nmodel = "gpt-6-sol"\neffort = "low"\n'
        '[models.lite.codex]\nmodel = "gpt-6-mini"\neffort = "medium"\n'
        '[models.design.codex]\nmodel = "gpt-6-sol"\neffort = "medium"\n'
    ),
}

LOCAL_MODELS = {
    "claude": {
        "worker": ("build", "claude-opus-5-5", "high", "sonnet", "medium"),
        "fixer": ("lite", "opus", "low", "haiku", "low"),
        "frontend": ("design", "claude-haiku-5-5", "medium", "sonnet", "high"),
    },
    "codex": {
        "worker": ("build", "gpt-6.3-astra", "low", "gpt-6-sol", "high"),
        "fixer": ("lite", "gpt-6.1-terra", "high", "gpt-6-mini", "medium"),
        "frontend": ("design", "gpt-6-luna", "low", "gpt-6-sol", "medium"),
    },
}


def _codex_turns(log: Path) -> list[tuple[str | None, str | None]]:
    if not log.exists():
        return []
    model = effort = None
    turns: list[tuple[str | None, str | None]] = []
    for line in log.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        method = entry.get("method")
        params = entry.get("params") or {}
        if method in ("thread/start", "thread/resume"):
            cfg = params.get("config") or {}
            model = cfg.get("model")
            effort = cfg.get("model_reasoning_effort")
        elif method == "turn/start":
            turns.append((params.get("model") or model, params.get("effort") or effort))
    return turns


@pytest.mark.platform
@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_1_local_model_overrides_apply_to_native_roles_without_dirtying_role_files(
        repo, gh, monkeypatch, tmp_path, tool):
    made = _fresh_client(repo, gh, tmp_path)
    assert made[1].returncode == 0, made[1].stdout + made[1].stderr
    repo.path = made[0]
    claude_log = install_claude(repo)
    _install(repo.bin, "codex-app-server", (ROOT / "tests/stubs/codex-app-server").read_text("utf-8"))
    monkeypatch.setenv("CODEX_BIN", str(repo.bin / (
        "codex-app-server.cmd" if os.name == "nt" else "codex-app-server")))
    codex_log = repo.bin / "codex-app-server.jsonl"
    if tool == "claude":
        monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
        monkeypatch.setenv("CLAUDECODE", "1")
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    version = repo.forge("--version").stdout.split()[-1]
    setting = (f'tools = "{tool}"\nworkers = "{tool}"\n'
               + ('codex_fast = "needed"\n' if tool == "codex" else ""))
    repo.git("switch", "-qc", "fix/settings")
    repo.write("forge.toml", f'version = "{version}"\nrepo = "client"\n{setting}'
                             'test_place = "ci"\nchecks = ["tests"]\n'
                             f'test = "pytest -q"\n{SHARED_MODELS[tool]}')
    repo.write("plans/roadmap.json", json.dumps({"items": [{"key": "BOARD"}]}))
    repo.write(".factory/fixes/settings.json", json.dumps({
        "kind": "fix", "branch": "fix/settings", "status": "working",
        "why": "Configure tools", "done_when": "forge.toml names the tools"}))
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr

    # Committed role files keep shared forge.toml models, never forge.local.toml overrides.
    role_dir, ext = (".codex/agents", "toml") if tool == "codex" else (".claude/agents", "md")
    for role_name, (_, local_model, _, shared_model, _) in LOCAL_MODELS[tool].items():
        text = (repo.path / role_dir / f"{role_name}.{ext}").read_text(encoding="utf-8")
        assert re.search(rf'^model(:| =) "{re.escape(shared_model)}"', text, re.M), text
        assert local_model not in text

    repo.git("add", "-A")
    repo.git("commit", "--allow-empty", "-q", "-m", "Pin Forge and shared models")
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--ff-only", "fix/settings")
    _publish_default(repo, Path(repo.git("remote", "get-url", "origin")).as_posix())
    story(repo)
    repo.git("worktree", "add", "-q", str(tmp_path / "story"), "story/BOARD")
    monkeypatch.setenv("XDG_DATA_HOME", str(data))

    assert repo.forge("task", "start", "BOARD/HELP").returncode == 0
    assert repo.forge("task", "start", "BOARD/PAGE").returncode == 0
    started_fix = repo.forge("fix", "start", "Tidy copy", "--done", "The copy reads clearly",
                             "--kind", "mechanical", "--slug", "tidy-copy")
    assert started_fix.returncode == 0, started_fix.stdout + started_fix.stderr

    help_dir = repo.path.parent / f"{repo.path.name}-BOARD-HELP"
    page_dir = repo.path.parent / f"{repo.path.name}-BOARD-PAGE"
    fix_dir = next(Path(line[9:]) for line in repo.git("worktree", "list", "--porcelain").splitlines()
                   if line.startswith("worktree ") and line.endswith("tidy-copy"))
    # Declare tidy-copy's scope so file-queue ordering lets it run beside started task parts.
    fix_record = fix_dir / ".factory/fixes/tidy-copy.json"
    fix_state = json.loads(fix_record.read_text("utf-8"))
    fix_state["scope"] = ["copy.txt"]
    fix_record.write_text(json.dumps(fix_state), "utf-8")
    repo.git("commit", "-qam", "Record tidy-copy scope", cwd=fix_dir)
    home = tmp_path / "codex-home"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    (home / "config.toml").write_text("".join(
        f'[projects.{json.dumps(str(path))}]\ntrust_level = "trusted"\n'
        for path in (help_dir, page_dir, fix_dir)), encoding="utf-8")

    def kit_models() -> list[tuple[str | None, str | None]]:
        if tool == "codex":
            return _codex_turns(codex_log)
        return [(call["options"].get("model"), call["options"].get("effort"))
                for call in calls(claude_log)]

    # Start the coordinator session BEFORE forge.local.toml exists, matching an already-running
    # Codex or Claude Code session whose startup role registry contains only shared roles.
    host = Session(repo, tmp_path / "host", f"{tool}-session")
    try:
        local_lines = "".join(
            f'[models.{kind}.{tool}]\nmodel = "{local_model}"\neffort = "{effort}"\n'
            for kind, local_model, effort, _, _ in LOCAL_MODELS[tool].values()
        )
        (repo.path / "forge.local.toml").write_text(local_lines, encoding="utf-8")

        story_dir = tmp_path / "story"
        subdir = repo.path / "apps"
        subdir.mkdir(exist_ok=True)
        cases = (
            ("BOARD/HELP", "worker", help_dir, repo.path, repo.path),
            ("tidy-copy", "fixer", fix_dir, story_dir, story_dir),
            ("BOARD/PAGE", "frontend", page_dir, subdir, repo.path),
        )
        for item, role_name, checkout, coordinator_cwd, coordinator_root in cases:
            _, local_model, local_effort, shared_model, _ = LOCAL_MODELS[tool][role_name]
            before = len(kit_models())
            given = host.forge("work", item, cwd=coordinator_cwd)
            assert given.returncode == 0, given.stdout + given.stderr
            # Must NOT instruct the already-running session to spawn an unloaded local or stale role.
            assert "subagent of this session" not in given.stdout
            assert "forge-local-" not in given.stdout
            assert "Local role file:" not in given.stdout
            assert f"Building {item} with {tool.title()} ({local_model}, {local_effort}) because" in given.stdout
            # Every start/resume in the round (including a commit nudge) uses the overridden model and effort.
            added = kit_models()[before:]
            assert added and all(pair == (local_model, local_effort) for pair in added), added

            events = [json.loads(line) for line in
                      (repo.path / ".git/forge/events.jsonl").read_text(encoding="utf-8").splitlines()]
            begun = [event for event in events if event["event"] == "run start" and event["item"] == item]
            assert begun and (begun[-1]["model"], begun[-1]["effort"]) == (local_model, local_effort)

            # No local role file is created, committed role files stay shared, and checkouts stay clean.
            for clean_root in {checkout, repo.path, coordinator_root}:
                assert not (clean_root / role_dir / f"forge-local-{role_name}.{ext}").exists()
                role_text = (clean_root / role_dir / f"{role_name}.{ext}").read_text(encoding="utf-8")
                assert re.search(rf'^model(:| =) "{re.escape(shared_model)}"', role_text, re.M), role_text
                assert local_model not in role_text
                # The Codex stub writes ran-stub-ask-* markers in the thread checkout when approvals run.
                dirty = [line for line in repo.git("status", "--porcelain", "-uall", cwd=clean_root).splitlines()
                         if not (tool == "codex" and clean_root == checkout and line.startswith("?? ran-stub-ask-"))]
                assert dirty == []
                if tool == "codex":
                    for marker in checkout.glob("ran-stub-ask-*"):
                        marker.unlink()

        # Removing forge.local.toml returns BOARD/HELP to native mode on the shared worker role.
        (repo.path / "forge.local.toml").unlink()
        before = len(kit_models())
        restored = host.forge("work", "BOARD/HELP")
        assert restored.returncode == 0, restored.stdout + restored.stderr
        _, _, _, shared_model, shared_effort = LOCAL_MODELS[tool]["worker"]
        assert "background worker subagent of this session" in restored.stdout
        assert f"Start it on {shared_model} at {shared_effort} effort." in restored.stdout
        assert "forge-local-" not in restored.stdout
        assert kit_models()[before:] == []
        help_round = re.search(r"--round (\d+)", restored.stdout)[1]
        returned = host.forge("handback", "BOARD/HELP", "--round", help_round,
                              "--subagent", "w1", "--text", "Report: Done.")
        assert returned.returncode == 0, returned.stdout + returned.stderr

        # Adding a local [models.build] override after a native round must still run the kit on
        # the overridden build model instead of switching to shared models.fix.
        _, local_model, local_effort, _, _ = LOCAL_MODELS[tool]["worker"]
        (repo.path / "forge.local.toml").write_text(
            f'[models.build.{tool}]\nmodel = "{local_model}"\neffort = "{local_effort}"\n',
            encoding="utf-8")
        before = len(kit_models())
        second = host.forge("work", "BOARD/HELP")
        assert second.returncode == 0, second.stdout + second.stderr
        assert "subagent of this session" not in second.stdout
        assert f"Building BOARD/HELP with {tool.title()} ({local_model}, {local_effort}) because" in second.stdout
        added = kit_models()[before:]
        assert added and all(pair == (local_model, local_effort) for pair in added), added

        # Synced guides document that local model/effort overrides run through the kit.
        for host_dir in (".claude", ".codex"):
            guide = (repo.path / host_dir / "skills/forge/SKILL.md").read_text(encoding="utf-8")
            assert "When `forge.local.toml` changes a role's model or effort, Forge runs that round through the kit instead." in guide
            assert "over the role's own" not in guide
    finally:
        host.close()
