"""Native build rounds apply forge.local.toml model overrides across worker, fixer, and frontend roles."""
import json
import re
from pathlib import Path

import pytest

from test_conflicting_pull_requests_stop_check_waits import _publish_default
from test_setup import _fresh_client
from test_task import story
from test_tools_session_hold import Session

STORY = "fix/review-finding-left-open-by-forge-tools"

SHARED_MODELS = {
    "claude": (
        '[models.build.claude]\nmodel = "sonnet"\neffort = "medium"\n'
        '[models.lite.claude]\nmodel = "opus"\neffort = "high"\n'
        '[models.design.claude]\nmodel = "sonnet"\neffort = "high"\n'
    ),
    "codex": (
        '[models.build.codex]\nmodel = "gpt-6-sol"\neffort = "high"\n'
        '[models.lite.codex]\nmodel = "gpt-6-mini"\neffort = "medium"\n'
        '[models.design.codex]\nmodel = "gpt-6-sol"\neffort = "medium"\n'
    ),
}

LOCAL_MODELS = {
    "claude": {
        "worker": ("build", "claude-local-build", "low", "sonnet"),
        "fixer": ("lite", "claude-local-lite", "low", "opus"),
        "frontend": ("design", "claude-local-design", "medium", "sonnet"),
    },
    "codex": {
        "worker": ("build", "gpt-6-local-build", "low", "gpt-6-sol"),
        "fixer": ("lite", "gpt-6-local-lite", "low", "gpt-6-mini"),
        "frontend": ("design", "gpt-6-local-design", "low", "gpt-6-sol"),
    },
}


@pytest.mark.platform
@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_1_local_model_overrides_apply_to_native_roles_without_dirtying_role_files(
        repo, gh, monkeypatch, tmp_path, tool):
    made = _fresh_client(repo, gh, tmp_path)
    assert made[1].returncode == 0, made[1].stdout + made[1].stderr
    repo.path = made[0]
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
    local_lines = "".join(
        f'[models.{kind}.{tool}]\nmodel = "{local_model}"\neffort = "{effort}"\n'
        for kind, local_model, effort, _ in LOCAL_MODELS[tool].values()
    )
    (repo.path / "forge.local.toml").write_text(local_lines, encoding="utf-8")
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr

    # Committed guides tell coordinators that the printed model overrides the role file's model.
    for host_dir in (".claude", ".codex"):
        guide = (repo.path / host_dir / "skills/forge/SKILL.md").read_text(encoding="utf-8")
        assert "over the role's own" in guide

    # Committed role files keep shared forge.toml models, never forge.local.toml overrides.
    role_dir, ext = (".codex/agents", "toml") if tool == "codex" else (".claude/agents", "md")
    for role_name, (_, local_model, _, shared_model) in LOCAL_MODELS[tool].items():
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
    home = tmp_path / "codex-home"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    (home / "config.toml").write_text("".join(
        f'[projects.{json.dumps(str(path))}]\ntrust_level = "trusted"\n'
        for path in (help_dir, page_dir, fix_dir)), encoding="utf-8")

    host = Session(repo, tmp_path / "host", f"{tool}-session")
    try:
        cases = (
            ("BOARD/HELP", "worker", help_dir),
            ("tidy-copy", "fixer", fix_dir),
            ("BOARD/PAGE", "frontend", page_dir),
        )
        for item, role_name, checkout in cases:
            _, local_model, local_effort, shared_model = LOCAL_MODELS[tool][role_name]
            given = host.forge("work", item)
            assert given.returncode == 0, given.stdout + given.stderr
            assert f"background {role_name} subagent" in given.stdout
            assert f"Start it on {local_model} at {local_effort} effort, over the role's own model." in given.stdout
            assert f"Building {item} with {tool.title()} ({local_model}, {local_effort} requested)" in given.stdout

            lanes = json.loads(repo.forge("lanes", "--json").stdout)["agents"]["entries"]
            [entry] = [row for row in lanes if row["item"] == item]
            assert entry["native"] is True
            assert (entry["model"], entry["effort"]) == (local_model, local_effort)

            events = [json.loads(line) for line in
                      (repo.path / ".git/forge/events.jsonl").read_text(encoding="utf-8").splitlines()]
            begun = [event for event in events if event["event"] == "run start" and event["item"] == item]
            assert begun and (begun[-1]["model"], begun[-1]["effort"], begun[-1]["requested"]) == (
                local_model, local_effort, True)

            role_text = (checkout / role_dir / f"{role_name}.{ext}").read_text(encoding="utf-8")
            assert re.search(rf'^model(:| =) "{re.escape(shared_model)}"', role_text, re.M), role_text
            assert local_model not in role_text
    finally:
        host.close()
