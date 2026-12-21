"""Runner stops reach the owner through the installed chat hooks and notices."""
from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from test_close import CLEAN, env  # noqa: F401
from test_land import land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    _install_multi_gh, _wait_for, runner_cleanup,  # noqa: F401
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier, _notices
from test_runner_wait_for_stop import _start_fix

STORY = "FORGE-RUNNER-3"
ANTIGRAVITY = "In Antigravity, run `forge next` first."
IDLE = "No host can wake an idle chat."


def _owner_stop(repo, *items):
    path = repo.path / ".git/forge/runner.json"
    current = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"told": {}}
    return repo.write(".git/forge/runner.json", json.dumps({**current, "stopped": items}))


def _hook(repo, name, payload):
    result = repo.forge("hook", name, input=json.dumps(payload))
    assert result.returncode == 0, result.stderr
    return result.stdout


def _context(repo, payload=None):
    return _hook(repo, "context", payload or {"hook_event_name": "SessionStart", "session_id": "chat"})


@pytest.mark.platform
def test_9_owner_list_counts_other_stops_and_drops_a_merged_item(land, tmp_path, monkeypatch):
    repo = land.repo
    _install_multi_gh(land, tmp_path)
    notices = _install_notifier(land)
    land.reviews(CLEAN)
    _start_fix(repo, "saved-fix")
    _owner_stop(repo, "saved-fix")
    _start_fix(repo, "runner-fix")
    # Declare disjoint scopes so file-queue ordering lets runner-fix run while saved-fix is stopped.
    for slug in ("saved-fix", "runner-fix"):
        record = repo.path.parent / f"{repo.path.name}-fix-{slug}" / f".factory/fixes/{slug}.json"
        record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "scope": [f"{slug}.txt"]}), "utf-8")
    with monkeypatch.context() as waking:
        waking.delenv("FORGE_NO_RUNNER", raising=False)
        waking.setenv("FORGE_RUNNER_PASS", "0.05")
        assert repo.forge("lanes").returncode == 0

    def stopped():
        data = json.loads((repo.path / ".git/forge/runner.json").read_text(encoding="utf-8"))
        return "runner-fix" in data["told"]

    def stop_notices():
        return [args[-1] for args in _notices(notices)
                if "runner-fix" in " ".join(args) and "Forge runner done" not in " ".join(args)]

    _wait_for(stopped, timeout=60)
    if os.name != "nt":
        _wait_for(stop_notices, timeout=20)
        own_notices = stop_notices()
        assert len(own_notices) == 1, own_notices
        assert "+ 1 more needs you" in own_notices[0]
    shown = _context(repo)
    assert "saved-fix: You stopped this item. (Next: forge land saved-fix)" in shown
    assert "runner-fix:" in shown and "(Next: merge https://" in shown
    merged_head = repo.git("rev-parse", "refs/heads/fix/saved-fix")
    # Publish to the test remote so a runner fetch cannot undo the simulated merge.
    repo.git("push", "-q", (tmp_path / "remote.git").as_posix(),
             "refs/heads/fix/saved-fix:refs/heads/main", _fixture_remote=True)
    _wait_for(lambda: repo.git("rev-parse", "refs/remotes/origin/main") == merged_head)
    remaining = _context(repo)
    assert "Forge needs you: 1 open stop." in remaining
    assert "Merged saved-fix." in remaining
    assert "runner-fix:" not in remaining
    assert "saved-fix:" not in remaining


@pytest.mark.platform
def test_10_command_hook_shows_only_changes_and_keeps_allowing_commands(repo, tmp_path, monkeypatch):
    _start_fix(repo, "first-fix")
    _start_fix(repo, "second-fix")
    payload = {"cwd": repo.path.as_posix(), "session_id": "chat", "tool_name": "Bash",
               "tool_input": {"command": "pwd"}}

    def deny(**changes):
        return _hook(repo, "deny", {**payload, **changes})

    trace = tmp_path / "empty-list-git.log"
    with monkeypatch.context() as empty:
        empty.delenv("CODEX_THREAD_ID", raising=False)
        empty.setenv("GIT_TRACE", trace.as_posix())
        assert deny() == ""
        _owner_stop(repo)
        assert deny() == ""
    assert [line.split("built-in: ")[1] for line in trace.read_text(encoding="utf-8").splitlines()
            if "built-in: " in line] == ["git rev-parse --show-toplevel"] * 2
    _owner_stop(repo, "first-fix")
    expired = repo.write(".git/forge/shown-old-chat.json", "{}")
    last_week = time.time() - 8 * 24 * 60 * 60
    os.utime(expired, (last_week, last_week))
    first = json.loads(deny())["hookSpecificOutput"]["additionalContext"]
    assert "first-fix" in first and first.endswith("Next: forge next")
    assert not expired.exists()
    assert deny() == ""
    _owner_stop(repo, "first-fix", "second-fix")
    subagent = deny(agent_id="native-worker")
    coordinator = deny()
    assert subagent == "", (subagent, coordinator)
    update = json.loads(coordinator)["hookSpecificOutput"]["additionalContext"]
    assert "2 open stops" in update and "second-fix" in update
    assert "first-fix" not in update
    assert deny() == ""
    with monkeypatch.context() as worker:
        worker.setenv("FORGE_WORKER", "1")
        assert deny(session_id="worker-chat") == ""
    assert deny(cwd=tmp_path.as_posix()) == ""
    repo.write(".git/forge/shown-chat.json", "{broken")
    assert deny() == ""
    assert json.loads(deny(toolCall={"name": "run_command", "args": {"CommandLine": "pwd"}})) == {
        "decision": "allow"
    }
    repo.write(".git/forge/shown-chat.json", '{"count": 2}')
    _owner_stop(repo)
    cleared = json.loads(deny())["hookSpecificOutput"]["additionalContext"]
    assert "0 open stops" in cleared
    assert deny() == ""


def test_11_session_start_shows_open_stops(repo, monkeypatch):
    assert "Forge needs you:" not in _context(repo)
    _start_fix(repo, "saved-fix")
    _owner_stop(repo, "saved-fix")
    plain = repo.forge("next")
    assert plain.returncode == 0, plain.stderr
    assert "Next: forge land saved-fix" in plain.stdout
    with ThreadPoolExecutor(max_workers=2) as pool:
        starts = list(pool.map(lambda chat: _context(repo, {
            "hook_event_name": "SessionStart", "session_id": chat,
        }), ("first-chat", "second-chat")))
    assert all("Forge needs you: 1 open stop." in message for message in starts)
    assert sum("Next: forge land saved-fix" in message for message in starts) == 1
    assert "Next: forge land saved-fix" in repo.forge("next").stdout
    monkeypatch.delenv("CODEX_THREAD_ID")
    payload = {"hookEventName": "SessionStart", "conversationId": "antigravity-chat"}
    steps = json.loads(_context(repo, payload))["injectSteps"]
    message = steps[0]["systemMessage"]["systemMessage"]
    assert "Forge needs you: 1 open stop." in message
    assert "Next: forge land saved-fix" not in message


@pytest.fixture
def owner_client(repo, gh, tmp_path):
    client, remote = tmp_path / "client", tmp_path / "client.git"
    repo.git("init", "-q", "--bare", "-b", "main", remote.as_posix())
    repo.git("init", "-q", "-b", "main", client.as_posix())
    client = repo.at(client)
    client.git("remote", "add", "origin", remote.as_posix())
    gh.respond("api", stdout="{}")
    gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", exit=1,
               stdout='{"message":"Branch not protected","status":"404"}')
    result = client.forge("init", "--actions", "yes")
    assert result.returncode == 0, result.stdout + result.stderr
    return client


def _check_guides(client):
    for family in ("claude", "codex"):
        text = (client.path / f".{family}/skills/forge/SKILL.md").read_text(encoding="utf-8")
        assert ANTIGRAVITY in text and IDLE in text
        assert "new stops, merges, and failures" in text
        assert "Leave routine builds and close checks to the runner." in text
        assert "The owner\nmay continue in the same chat." in text
    instructions = (client.path / "AGENTS.md").read_text(encoding="utf-8")
    assert "Plain `forge next`\n   shows the full list on demand." in instructions


def test_12_init_ships_the_chat_limits_in_both_guides(owner_client):
    _check_guides(owner_client)


@pytest.mark.platform
def test_13_sync_keeps_saved_stops_merge_choice_and_hooks(owner_client):
    client = owner_client
    _start_fix(client, "saved-fix")
    client.git("switch", "-c", "fix/sync-owner-list")
    record = _owner_stop(client, "saved-fix")
    saved_fix = client.path.parent / "client-fix-saved-fix" / ".factory/fixes/saved-fix.json"
    state = json.loads(saved_fix.read_text(encoding="utf-8"))
    saved_fix.write_text(json.dumps({**state, "reviewer": "codex"}), encoding="utf-8")
    settings = client.path / "forge.toml"
    content = settings.read_text(encoding="utf-8")
    if 'merge = "human"' not in content:
        settings.write_text('merge = "human"\n' + content, encoding="utf-8")
    hooks = [client.path / path for path in (".claude/settings.json", ".codex/hooks.json", ".agents/hooks.json")]
    preserved = [record, saved_fix, settings, *hooks]
    before = [path.read_bytes() for path in preserved]
    for family in ("claude", "codex"):
        client.write(f".{family}/skills/forge/SKILL.md", "Guide from before owner lists.\n")
    synced = client.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    assert [path.read_bytes() for path in preserved] == before
    _check_guides(client)
