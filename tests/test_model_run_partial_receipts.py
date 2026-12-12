"""Every run receipt keeps measured counts and marks the rest unknown."""
import json
import os
import signal
import subprocess
import sys

import pytest

from conftest import _install
from test_close import env as env
from test_fix_agent_runs_wait_in_line import _until
from test_review_runs_keep_partial_token_counts import review_ends, use_real_autoreview
from test_setup import _fresh_client
from test_tools_session_hold import Session
from test_worker import install_claude

STORY = "missing-counts-hide-model-costs-and-zero"
COUNTS = ("input_tokens", "cached_input_tokens", "output_tokens")

CLAUDE_PARTIAL = '''#!{python}
import json
import sys
if sys.argv[1:] == ["--version"]:
    print("2.1.291 (Claude Code)")
    sys.exit(0)
if sys.argv[1:] == ["--help"]:
    print("--safe-mode --setting-sources --strict-mcp-config --disallowedTools --tools")
    sys.exit(0)
print(json.dumps({{"type": "result", "subtype": "success",
                  "result": {{"findings": [], "overall_correctness": "patch is correct",
                             "overall_explanation": "The change is correct.",
                             "overall_confidence": 0.9,
                             "review_completion": "complete"}},
                  "session_id": "partial-review", "usage": {{"output_tokens": 17}}}}))
'''


@pytest.mark.platform
def test_10_claude_review_run_end_keeps_reported_output_when_input_is_missing(
        env, tmp_path, monkeypatch):
    repo = env.repo
    use_real_autoreview(repo, tmp_path, monkeypatch)
    engine = "review-claude"
    _install(repo.bin, engine, CLAUDE_PARTIAL.format(python=sys.executable))
    monkeypatch.setenv("CLAUDE_BIN", str(repo.bin / (f"{engine}.cmd" if os.name == "nt" else engine)))
    settings = (repo.path / "forge.toml").read_text(encoding="utf-8")
    env.commit(repo.path, "forge.toml", settings + 'reviews = "claude"\n'
               '[models.review.claude]\nmodel = "claude-sonnet-4-5"\n')
    repo.git("push", "-q", "origin", "main")
    item, _ = env.start_fix(worker="codex")

    closed = env.close(item)

    assert closed.returncode == 0, closed.stdout + closed.stderr
    [ended] = review_ends(repo, item)
    assert ended["input_tokens"] is None
    assert ended["cached_input_tokens"] is None
    assert ended["output_tokens"] == 17


@pytest.mark.platform
def test_12_dead_owner_run_end_marks_unreported_counts_unknown(
        repo, gh, tmp_path, monkeypatch):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.path = client
    install_claude(repo)
    repo.write("forge.local.toml", 'workers = "claude"\n')
    started = repo.forge("fix", "start", "Tidy the words", "--done", "The words read well",
                         "--kind", "mechanical")
    assert started.returncode == 0, started.stdout + started.stderr
    item = "tidy-the-words"
    monkeypatch.setenv("CLAUDECODE", "1")
    marker, release = tmp_path / "sdk-started.json", tmp_path / "sdk-release"
    monkeypatch.setenv("STUB_CLAUDE_SDK_STARTED", str(marker))
    monkeypatch.setenv("STUB_CLAUDE_SDK_HOLD", str(release))
    host = Session(repo, tmp_path / "host", "codex-session")
    held = None
    try:
        held = host.start("work", item)
        process = None

        def owner_ready():
            nonlocal process
            try:
                process = json.loads(marker.read_text("utf-8"))
            except (FileNotFoundError, json.JSONDecodeError):
                return False
            return True

        _until(lambda: held.done() or owner_ready(), "Claude SDK to publish its process ID")
        assert not held.done(), held.result().stdout + held.result().stderr
        events_path = repo.path / ".git" / "forge" / "events.jsonl"
        events = [json.loads(line) for line in events_path.read_text("utf-8").splitlines()]
        [begun] = [event for event in events
                   if event["event"] == "run start" and event["item"] == item]
        owner_pid = begun["process"]["pid"]
        if os.name == "nt":
            killed = subprocess.run(["taskkill", "/PID", str(owner_pid), "/T", "/F"],
                                    capture_output=True, timeout=15)
            assert killed.returncode == 0, killed.stdout + killed.stderr
        else:
            os.kill(owner_pid, signal.SIGKILL)
        release.touch()
        if os.name != "nt":
            os.kill(process["child"], signal.SIGKILL)
        result = held.result(timeout=30)
        assert result.returncode != 0, result.stdout + result.stderr
        refreshed = repo.forge("board", "--json")
        assert refreshed.returncode == 0, refreshed.stdout + refreshed.stderr
        events = [json.loads(line) for line in events_path.read_text("utf-8").splitlines()]
        [ended] = [event for event in events
                   if event["event"] == "run end" and event.get("run_id") == begun["id"]]
        assert ended["outcome"] == "interrupted"
        assert all(field in ended and ended[field] is None for field in COUNTS)
    finally:
        release.touch()
        try:
            if held is not None:
                held.result(timeout=30)
        finally:
            host.close()
