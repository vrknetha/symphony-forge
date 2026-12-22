"""Regression tests for preserved stop-discovery APIs and guide checks on older checkouts."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

STORY = "FORGE-LAYERS-1"


def _env(home: Path) -> dict[str, str]:
    return {
        **os.environ,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / "config"),
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }


def _git(cwd: Path, home: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, env=_env(home), check=True, capture_output=True, text=True,
    ).stdout.strip()


def _run_py(code: str, cwd: Path, home: Path) -> dict:
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=cwd, env=_env(home), capture_output=True, text=True,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_1_existing_queue_and_board_apis_keep_unresolved_stops(tmp_path: Path) -> None:
    # Test-audit:
    # 1. Protects existing signatures of work_queue.visible_stops(), work_queue.wait_state(),
    #    and board_facts.needs_you() so callers omitting optional callbacks keep unresolved stops.
    # 2. Regression: round 1 made all three silently drop local/remote stops when called without
    #    their new optional callbacks (open_stops, remote_wait_stop, visible_stops_fn).
    # 3. Closest existing test: tests/test_runner_batch_order.py::test_2_legacy_exports_resolve_to_owners
    #    (checks identity only, not runtime stop discovery without callbacks); new test proves behavior.
    # 4. No production seam needed; calls the real workflow functions against a temporary git repo.
    home = tmp_path / "home"
    home.mkdir()
    origin = tmp_path / "origin.git"
    top = tmp_path / "repo"
    _git(tmp_path, home, "init", "--bare", "-b", "main", str(origin))
    _git(tmp_path, home, "init", "-b", "main", str(top))
    _git(top, home, "remote", "add", "origin", str(origin))
    (top / "forge.toml").write_text(
        'version = "1.0.0"\nrepo = "client"\nmerge = "human"\n',
        encoding="utf-8",
    )
    (top / "README.md").write_text("hi\n", encoding="utf-8")
    _git(top, home, "add", ".")
    _git(top, home, "commit", "-q", "-m", "initial")
    _git(top, home, "push", "-q", "-u", "origin", "main")

    # Local stopped fix in a worktree with a manual runner stop.
    local_tree = tmp_path / "wt-stopped"
    _git(top, home, "worktree", "add", "-q", "-b", "fix/stopped-fix", str(local_tree), "main")
    fix_state = local_tree / ".factory" / "fixes" / "stopped-fix.json"
    fix_state.parent.mkdir(parents=True)
    fix_state.write_text(json.dumps({"kind": "fix", "branch": "fix/stopped-fix", "status": "working"}),
                         encoding="utf-8")
    _git(local_tree, home, "add", ".")
    _git(local_tree, home, "commit", "-q", "-m", "start stopped-fix")

    forge_dir = top / ".git" / "forge"
    forge_dir.mkdir(parents=True, exist_ok=True)
    (forge_dir / "runner.json").write_text(json.dumps({
        "stopped": ["stopped-fix"],
        "told": {},
        "runner_stops": {},
    }), encoding="utf-8")

    # Remote-only fix branch pushed to origin with a worker question wait recorded in its PR body.
    remote_tree = tmp_path / "wt-remote"
    _git(top, home, "worktree", "add", "-q", "-b", "fix/remote-fix", str(remote_tree), "main")
    remote_state = remote_tree / ".factory" / "fixes" / "remote-fix.json"
    remote_state.parent.mkdir(parents=True)
    remote_state.write_text(json.dumps({"kind": "fix", "branch": "fix/remote-fix", "status": "working"}),
                            encoding="utf-8")
    _git(remote_tree, home, "add", ".")
    _git(remote_tree, home, "commit", "-q", "-m", "start remote-fix")
    _git(remote_tree, home, "push", "-q", "-u", "origin", "fix/remote-fix")
    remote_sha = _git(remote_tree, home, "rev-parse", "HEAD")
    _git(top, home, "worktree", "remove", str(remote_tree))
    _git(top, home, "branch", "-D", "fix/remote-fix")

    pr_body = (
        "Summary\n<!-- forge:begin -->\n<!-- forge:time-record "
        + json.dumps({"events": [{"id": "w-1", "item": "remote-fix", "event": "worker question",
                                  "question": "Pick A or B?", "at": "2026-12-01T00:00:00+00:00"}]})
        + " -->\n<!-- forge:end -->\n"
    )
    prs = [{
        "number": 7,
        "headRefName": "fix/remote-fix",
        "headRefOid": remote_sha,
        "isCrossRepository": False,
        "state": "OPEN",
        "title": "remote-fix",
        "body": pr_body,
        "url": "https://example.com/pull/7",
    }]
    (forge_dir / "prs-cache.json").write_text(json.dumps({"open_snapshot": prs}), encoding="utf-8")

    script = f"""
import json
from datetime import datetime, timezone
from pathlib import Path
from forge import work_queue as root_queue
from forge.workflows import board_facts, work_queue

assert root_queue.visible_stops is work_queue.visible_stops
assert root_queue.wait_state is work_queue.wait_state

top = Path({json.dumps(top.as_posix())})
visible = work_queue.visible_stops(top, {{"fix/stopped-fix": "stopped-fix", "fix/remote-fix": "remote-fix"}}, [])
has_work, remote_stops = work_queue.wait_state(top)
rows = [{{
    "id": "stopped-fix",
    "kind": "fix",
    "title": "stopped-fix",
    "state": "in progress",
    "gates": {{"ci": {{"status": "unknown", "running": False}}}},
    "idle_seconds": 0,
    "idle_since": None,
}}]
needs = board_facts.needs_you(
    top, rows, {{}}, {{}},
    {{".factory/fixes/stopped-fix.json": ({{"branch": "fix/stopped-fix"}}, None)}},
    {{"open": []}}, datetime(2026, 12, 2, tzinfo=timezone.utc), [],
)
print(json.dumps({{
    "visible_keys": sorted(visible),
    "stopped_kind": visible.get("stopped-fix", {{}}).get("kind"),
    "has_work": has_work,
    "remote_items": [row[0] for row in remote_stops],
    "needs_ids": [entry["id"] for entry in needs],
}}))
"""
    result = _run_py(script, top, home)
    assert "stopped-fix" in result["visible_keys"], result
    assert result["stopped_kind"] == "manual", result
    assert result["has_work"] is True, result
    assert "remote-fix" in result["remote_items"], result
    assert "stopped-fix" in result["needs_ids"], result


def test_2_guide_checks_load_older_forge_source_without_repo_runtime(tmp_path: Path) -> None:
    # Test-audit:
    # 1. Protects check_guides() and refresh_merged_guides() against older Forge source checkouts
    #    that expose forge.repo and forge.sync without forge.workflows.repo_runtime.
    # 2. Regression: round 1 imported forge.workflows.repo_runtime inside both generated subprocesses,
    #    failing before guide comparison could run on earlier checkouts.
    # 3. Closest existing test: none (tests/test_owner_list_reaches_chats.py checks current guides only).
    # 4. No production seam needed; calls sync_output.check_guides and refresh_merged_guides directly.
    home = tmp_path / "home"
    home.mkdir()
    top = tmp_path / "old-forge"
    _git(tmp_path, home, "init", "-b", "main", str(top))
    (top / "forge.toml").write_text('version = "1.0.0"\nrepo = "forge-source"\n', encoding="utf-8")
    (top / "src" / "forge").mkdir(parents=True)
    (top / "src" / "forge" / "__init__.py").write_text("", encoding="utf-8")
    (top / "src" / "forge" / "repo.py").write_text(
        "import subprocess\n"
        "from pathlib import Path\n"
        "def root():\n"
        "    return Path(subprocess.check_output(['git', 'rev-parse', '--show-toplevel'], text=True).strip())\n"
        "def git(*args, cwd=None):\n"
        "    return subprocess.check_output(['git', *args], cwd=cwd, text=True)\n"
        "def config(top):\n"
        "    return {'repo': 'forge-source'}\n",
        encoding="utf-8",
    )
    (top / "src" / "forge" / "sync.py").write_text(
        "from pathlib import Path\n"
        "def files(top, cfg):\n"
        "    return {'.claude/skills/forge/SKILL.md': 'expected guide\\n'}\n"
        "def differing(top, wanted):\n"
        "    out = []\n"
        "    for rel, text in wanted.items():\n"
        "        p = Path(top) / rel\n"
        "        if not p.is_file() or p.read_text(encoding='utf-8') != text:\n"
        "            out.append(rel)\n"
        "    return out\n"
        "def write_file(top, rel, text):\n"
        "    p = Path(top) / rel\n"
        "    p.parent.mkdir(parents=True, exist_ok=True)\n"
        "    p.write_text(text, encoding='utf-8')\n",
        encoding="utf-8",
    )
    skill = top / ".claude" / "skills" / "forge" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("expected guide\n", encoding="utf-8")
    _git(top, home, "add", ".")
    _git(top, home, "commit", "-q", "-m", "initial")
    before = _git(top, home, "rev-parse", "HEAD")

    # Clean state passes check_guides.
    script_ok = f"""
import json
from pathlib import Path
from forge.workflows import sync_output
sync_output.check_guides(Path({json.dumps(top.as_posix())}), ["src/forge/templates/skill.md"])
print(json.dumps({{"ok": True}}))
"""
    assert _run_py(script_ok, top, home) == {"ok": True}

    # Drifted state after a template edit: check_guides refuses cleanly, refresh_merged_guides amends it.
    (top / "src" / "forge" / "templates").mkdir(parents=True)
    (top / "src" / "forge" / "templates" / "skill.md").write_text("new\n", encoding="utf-8")
    skill.write_text("stale guide\n", encoding="utf-8")
    _git(top, home, "add", ".")
    _git(top, home, "commit", "-q", "-m", "change template")

    script_drift = f"""
import json
from pathlib import Path
from forge.workflows import repo_runtime as repo, sync_output
top = Path({json.dumps(top.as_posix())})
try:
    sync_output.check_guides(top, ["src/forge/templates/skill.md"])
    refused = ""
except repo.Refused as err:
    refused = str(err)
sync_output.refresh_merged_guides(top, {json.dumps(before)})
print(json.dumps({{"refused": refused, "skill": (top / ".claude/skills/forge/SKILL.md").read_text(encoding="utf-8")}}))
"""
    res = _run_py(script_drift, top, home)
    assert "Generated guides need updating" in res["refused"], res
    assert res["skill"] == "expected guide\n", res
