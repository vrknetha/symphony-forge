"""Native build rounds honor forge.local.toml model overrides across worker, fixer, and frontend roles."""
import json
import re
import tomllib
from pathlib import Path

import pytest

from test_conflicting_pull_requests_stop_check_waits import _publish_default
from test_setup import _fresh_client
from test_task import story
from test_tools_session_hold import Session

STORY = "fix/review-finding-left-open-by-forge-tools"
CLAUDE_ALIASES = {"sonnet", "opus", "haiku"}

SHARED_MODELS = {
    "claude": (
        '[models.build.claude]\nmodel = "sonnet"\neffort = "medium"\n'
        '[models.lite.claude]\nmodel = "haiku"\neffort = "low"\n'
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


def _role_fields(path: Path, tool: str) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    if tool == "codex":
        return tomllib.loads(text)
    front = re.match(r"---\n(.*?)\n---\n", text, re.S).group(1)
    fields: dict[str, str] = {}
    for line in front.splitlines():
        if line.startswith("#") or ": " not in line:
            continue
        key, raw = line.split(": ", 1)
        fields[key] = json.loads(raw) if raw.startswith('"') else raw.strip()
    return fields


def _discover_role(start_dir: Path, tool: str, role_name: str) -> Path | None:
    """Walk upward from the coordinator's cwd matching how each host discovers project roles."""
    rel = Path(".codex/agents" if tool == "codex" else ".claude/agents") / (
        f"{role_name}.toml" if tool == "codex" else f"{role_name}.md")
    current = start_dir.resolve()
    for folder in (current, *current.parents):
        candidate = folder / rel
        if candidate.is_file():
            return candidate
        if tool == "codex" and (folder / ".git").exists():
            return None
    return None


def _effective_launch(role_file: Path, tool: str,
                      requested_model: str, requested_effort: str) -> tuple[str | None, str | None]:
    """Resolve the model and effort each host actually launches under documented precedence."""
    if tool == "codex":
        # Codex precedence: custom agent file > explicit spawn request > [agents] defaults > parent.
        fields = _role_fields(role_file, tool)
        return (fields.get("model") or requested_model,
                fields.get("model_reasoning_effort") or requested_effort)
    # Claude Code precedence: per-invocation model alias > role file model; effort comes from role file.
    fields = _role_fields(role_file, tool)
    model = requested_model if requested_model in CLAUDE_ALIASES else fields.get("model")
    return model, fields.get("effort")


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
        for kind, local_model, effort, _, _ in LOCAL_MODELS[tool].values()
    )
    (repo.path / "forge.local.toml").write_text(local_lines, encoding="utf-8")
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
    home = tmp_path / "codex-home"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    (home / "config.toml").write_text("".join(
        f'[projects.{json.dumps(str(path))}]\ntrust_level = "trusted"\n'
        for path in (help_dir, page_dir, fix_dir)), encoding="utf-8")

    host = Session(repo, tmp_path / "host", f"{tool}-session")
    try:
        story_dir = tmp_path / "story"
        subdir = repo.path / "apps"
        subdir.mkdir(exist_ok=True)
        cases = (
            ("BOARD/HELP", "worker", help_dir, repo.path, repo.path),
            ("tidy-copy", "fixer", fix_dir, story_dir, story_dir),
            ("BOARD/PAGE", "frontend", page_dir, subdir, repo.path),
        )
        help_round = None
        for item, role_name, checkout, coordinator_cwd, coordinator_root in cases:
            _, local_model, local_effort, shared_model, _ = LOCAL_MODELS[tool][role_name]
            given = host.forge("work", item, cwd=coordinator_cwd)
            assert given.returncode == 0, given.stdout + given.stderr
            role_match = re.search(r"background (\S+) subagent of this session", given.stdout)
            assert role_match, given.stdout
            effective_role = role_match[1]
            assert effective_role == f"forge-local-{role_name}"
            expected_local = coordinator_root / role_dir / f"{effective_role}.{ext}"
            assert f"Local role file: {expected_local.as_posix()}" in given.stdout
            assert "start a new session in" not in given.stdout
            assert f"Start it on {local_model} at {local_effort} effort." in given.stdout
            assert "over the role's own model" not in given.stdout
            assert f"Building {item} with {tool.title()} ({local_model}, {local_effort} requested)" in given.stdout

            # Host discovery upward from the coordinator's cwd finds the local role before spawn.
            discovered = _discover_role(coordinator_cwd, tool, effective_role)
            assert discovered == expected_local.resolve()
            assert _effective_launch(discovered, tool, local_model, local_effort) == (
                local_model, local_effort)
            # Both main checkout and item worktree also carry the excluded local role file.
            for target_root in (repo.path, checkout):
                target_role = target_root / role_dir / f"{effective_role}.{ext}"
                assert target_role.is_file(), target_role
                assert _effective_launch(target_role, tool, local_model, local_effort) == (
                    local_model, local_effort)

            lanes = json.loads(repo.forge("lanes", "--json").stdout)["agents"]["entries"]
            [entry] = [row for row in lanes if row["item"] == item]
            assert entry["native"] is True
            assert (entry["model"], entry["effort"]) == (local_model, local_effort)

            events = [json.loads(line) for line in
                      (repo.path / ".git/forge/events.jsonl").read_text(encoding="utf-8").splitlines()]
            begun = [event for event in events if event["event"] == "run start" and event["item"] == item]
            assert begun and (begun[-1]["model"], begun[-1]["effort"], begun[-1]["requested"]) == (
                local_model, local_effort, True)

            # Committed role files stay shared and every checkout stays completely clean.
            for clean_root in {checkout, repo.path, coordinator_root}:
                role_text = (clean_root / role_dir / f"{role_name}.{ext}").read_text(encoding="utf-8")
                assert re.search(rf'^model(:| =) "{re.escape(shared_model)}"', role_text, re.M), role_text
                assert local_model not in role_text
                assert repo.git("status", "--porcelain", "-uall", cwd=clean_root) == ""
            if item == "BOARD/HELP":
                help_round = re.search(r"--round (\d+)", given.stdout)[1]

        # Removing forge.local.toml drops the generated local role and starts fresh on the shared role.
        returned = host.forge("handback", "BOARD/HELP", "--round", help_round,
                              "--subagent", "w1", "--text", "Report: Done.")
        assert returned.returncode == 0, returned.stdout + returned.stderr
        (repo.path / "forge.local.toml").unlink()
        restored = host.forge("work", "BOARD/HELP")
        assert restored.returncode == 0, restored.stdout + restored.stderr
        _, _, _, shared_model, shared_effort = LOCAL_MODELS[tool]["worker"]
        assert "background worker subagent of this session" in restored.stdout
        assert "Local role file:" not in restored.stdout
        assert "Continue subagent" not in restored.stdout
        for clean_root in (repo.path, help_dir):
            assert not (clean_root / role_dir / f"forge-local-worker.{ext}").exists()
            assert repo.git("status", "--porcelain", "-uall", cwd=clean_root) == ""
        discovered_shared = _discover_role(repo.path, tool, "worker")
        assert discovered_shared == (repo.path / role_dir / f"worker.{ext}").resolve()
        assert _effective_launch(discovered_shared, tool, shared_model, shared_effort) == (
            shared_model, shared_effort)

        # Synced guides document the local role file behavior rather than claiming spawn overrides it.
        for host_dir in (".claude", ".codex"):
            guide = (repo.path / host_dir / "skills/forge/SKILL.md").read_text(encoding="utf-8")
            assert "(local file on override)" in guide
            assert "over the role's own" not in guide
    finally:
        host.close()
