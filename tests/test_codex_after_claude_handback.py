"""Codex can start after Claude leaves a pending round in an older Forge record."""
import json

from test_codex_worker import _codex_repo, _sent, sdk_data  # noqa: F401
from test_which_worker_builds import _workers
from test_worker import calls, install_claude

STORY = "a-leftover-claude-round-record-can-make"


def test_1_work_starts_codex_after_claude_leaves_a_pending_round(repo, monkeypatch, sdk_data):
    folder, codex_log = _codex_repo(repo, monkeypatch, sdk_data, client=True)
    claude_log = install_claude(repo)
    _workers(repo, folder, "claude")
    first = repo.forge("work", "BOARD/PAGE")
    assert first.returncode == 0, first.stdout + first.stderr
    assert calls(claude_log)
    assert not _sent(codex_log, "turn/start")

    # An older Forge release could leave its native handout after Claude finished.
    path = repo.path / ".git" / "forge" / "threads" / "task" / "BOARD" / "PAGE.json"
    saved = json.loads(path.read_text("utf-8"))
    saved["pending"] = {"checkout": folder.as_posix(), "session": saved["claude"]["id"],
                        "entry": {"round": 1}, "result": {"round": 1}}
    path.write_text(json.dumps(saved), encoding="utf-8")
    config = folder / "forge.toml"
    config.write_text(config.read_text("utf-8").replace('workers = "claude"', 'workers = "codex"'),
                      encoding="utf-8")
    repo.git("commit", "-qam", "Switch back to Codex", cwd=folder)

    next_round = repo.forge("work", "BOARD/PAGE")
    assert next_round.returncode == 0, next_round.stdout + next_round.stderr
    assert _sent(codex_log, "thread/start")
    assert _sent(codex_log, "turn/start")
