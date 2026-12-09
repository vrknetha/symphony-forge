"""Keep the owner’s read-only ask conversation within one checkout and model family."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

import pytest

from test_ask_command import _ask_record, _forge, _install_agy_with_autoreview
from test_codex_worker import _codex_repo, _sent, sdk_data  # noqa: F401 (fixture)
from test_worker import calls as claude_calls, install_claude

STORY = "FORGE-ASKCONTEXT-1"
pytestmark = pytest.mark.platform


def _ask(repo, question: str, model: str, *flags: str, cwd: Path | None = None):
    result = repo.forge("ask", question, "--model", model, *flags, cwd=cwd)
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def _key(path: Path) -> str:
    return hashlib.sha256(os.fsencode(path.resolve())).hexdigest()[:12]


def _record_path(repo, checkout: Path) -> Path:
    common = Path(repo.git("rev-parse", "--git-common-dir", cwd=checkout))
    if not common.is_absolute():
        common = checkout / common
    return common.resolve() / "forge/threads/ask" / f"{_key(checkout)}.json"


def _records(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text("utf-8").splitlines()]


def test_2_new_and_family_switches_start_fresh(repo, monkeypatch, sdk_data):
    _, stub = _codex_repo(repo, monkeypatch, sdk_data, start_task=False)
    install_claude(repo, worker=True)
    claude_log = repo.bin / "claude-calls.jsonl"
    codex_model, claude_model = "gpt-6.2-sol", "claude-haiku-5-5"

    _ask(repo, "First Codex question", codex_model)
    first = _ask_record(repo)
    assert first["family"] == "codex"
    starts_before_reset = len(_sent(stub, "thread/start"))

    _ask(repo, "Start over with a new conversation", codex_model, "--new")
    reset = _ask_record(repo)
    assert reset["family"] == "codex"
    assert len(_sent(stub, "thread/start")) == starts_before_reset + 1
    assert len(_sent(stub, "thread/resume")) == 0

    _ask(repo, "Continue the new conversation", codex_model)
    assert _sent(stub, "thread/resume")[-1]["threadId"] == reset["conversation"]
    starts_before_switch = len(_sent(stub, "thread/start"))

    _ask(repo, "Switch to Claude", claude_model)
    claude_first = _ask_record(repo)
    assert claude_first["family"] == "claude"
    assert len(claude_calls(claude_log)) == 1
    assert claude_calls(claude_log)[0]["options"].get("resume") is None

    _ask(repo, "Switch back to Codex", codex_model)
    switched_back = _ask_record(repo)
    assert switched_back["family"] == "codex"
    assert len(_sent(stub, "thread/start")) == starts_before_switch + 1
    assert len(_sent(stub, "thread/resume")) == 1

    _ask(repo, "Continue after switching back", codex_model)
    assert _sent(stub, "thread/resume")[-1]["threadId"] == switched_back["conversation"]


def test_3_a_failed_turn_keeps_the_saved_conversation_for_retry(repo, monkeypatch, sdk_data):
    _, stub = _codex_repo(repo, monkeypatch, sdk_data, start_task=False)
    model = "gpt-6.2-sol"
    _ask(repo, "Save this conversation", model)
    record_path = _record_path(repo, repo.path)
    saved = record_path.read_bytes()
    conversation = json.loads(saved)["conversation"]

    monkeypatch.setenv("STUB_CODEX_STATUS", "failed")
    failed = repo.forge("ask", "Try a failed follow-up", "--model", model)
    assert failed.returncode == 1
    assert "Codex ended the turn: failed" in failed.stderr
    assert record_path.read_bytes() == saved
    assert _sent(stub, "thread/resume")[-1]["threadId"] == conversation

    monkeypatch.delenv("STUB_CODEX_STATUS")
    _ask(repo, "Retry the follow-up", model)
    assert [call["threadId"] for call in _sent(stub, "thread/resume")] == [conversation, conversation]


def test_4_each_worktree_starts_and_keeps_its_own_ask_conversation(repo, tmp_path, monkeypatch, sdk_data):
    _, stub = _codex_repo(repo, monkeypatch, sdk_data, start_task=False)
    model = "gpt-6.2-sol"
    _ask(repo, "Question in the main checkout", model)
    main_record = _record_path(repo, repo.path)
    main_bytes = main_record.read_bytes()

    worktree = tmp_path / "ask-worktree"
    repo.git("worktree", "add", "--detach", str(worktree), "HEAD")
    _ask(repo, "Question in another worktree", model, cwd=worktree)
    worktree_record = _record_path(repo, worktree)
    assert worktree_record != main_record
    assert worktree_record.is_file()
    assert main_record.read_bytes() == main_bytes
    assert len(_sent(stub, "thread/start")) == 2
    assert len(_sent(stub, "thread/resume")) == 0

    _ask(repo, "Follow-up in another worktree", model, cwd=worktree)
    assert _sent(stub, "thread/resume")[-1]["threadId"] == json.loads(worktree_record.read_text("utf-8"))["conversation"]
    _ask(repo, "Follow-up in the main checkout", model)
    assert _sent(stub, "thread/resume")[-1]["threadId"] == json.loads(main_record.read_text("utf-8"))["conversation"]


def test_5_gemini_ask_refuses_a_concurrent_turn_and_refills_its_stable_folder(
    repo, monkeypatch, tmp_path,
):
    agy_log = _install_agy_with_autoreview(repo, monkeypatch)
    monkeypatch.setenv("STUB_AGY_REVIEW", "The chosen color is blue.")
    monkeypatch.setenv("STUB_AGY_SNAPSHOT", "ask-context.txt,stale.txt")
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\n')
    repo.write("ask-context.txt", "fresh checkout content\n")
    repo.git("add", "forge.toml", "ask-context.txt")
    repo.git("commit", "-qm", "Add ask context fixture")

    gate = tmp_path / "release-gemini-ask"
    started = tmp_path / "gemini-ask-started"
    monkeypatch.setenv("STUB_AGY_HOLD_GATE", str(gate))
    monkeypatch.setenv("STUB_AGY_HOLD_STARTED", str(started))
    model = "gemini-4-neon"
    process = _forge(repo, "ask", "Wait while the second ask is refused", "--model", model)
    try:
        deadline = time.monotonic() + 30
        while not started.is_file() and time.monotonic() < deadline:
            if process.poll() is not None:
                out, err = process.communicate()
                pytest.fail(f"The first Gemini ask exited before its provider turn.\n{out}{err}")
            time.sleep(0.02)
        assert started.is_file(), "The first Gemini ask did not reach its provider turn."
        before = [row for row in _records(agy_log) if row.get("method") in (
            "session/new", "session/resume", "session/prompt",
        )]
        refused = repo.forge("ask", "This must wait for retry", "--model", model)
        assert refused.returncode == 1
        assert "another forge ask is running in this checkout" in refused.stderr
        assert f"Next: run forge ask again with the same question and --model {model}\n" in refused.stderr
        after = [row for row in _records(agy_log) if row.get("method") in (
            "session/new", "session/resume", "session/prompt",
        )]
        assert after == before

        gate.touch()
        out, err = process.communicate(timeout=60)
        assert process.returncode == 0, out + err
    finally:
        gate.touch()
        if process.poll() is None:
            try:
                process.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=30)

    monkeypatch.delenv("STUB_AGY_HOLD_GATE")
    monkeypatch.delenv("STUB_AGY_HOLD_STARTED")
    record_path = _record_path(repo, repo.path)
    saved = json.loads(record_path.read_text("utf-8"))
    key = _key(repo.path)
    data_home = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local/share"))
    checkout_key = _key(repo.path)
    stable = data_home / "forge/antigravity" / checkout_key / "ask" / key
    assert stable.is_dir()
    (stable / "ask-context.txt").write_text("stale from the previous turn\n", encoding="utf-8")
    (stable / "stale.txt").write_text("must be removed\n", encoding="utf-8")

    _ask(repo, "Ask again after the first turn", model)
    entries = _records(agy_log)
    opened = [row["params"] for row in entries if row.get("method") == "session/new"]
    resumed = [row["params"] for row in entries if row.get("method") == "session/resume"]
    assert len(opened) == len(resumed) == 1
    assert opened[0]["cwd"] == str(stable)
    assert resumed[0]["cwd"] == opened[0]["cwd"]
    assert resumed[0]["sessionId"] == saved["conversation"]
    snapshots = [row["workspace_files"] for row in entries if "workspace_files" in row]
    assert snapshots == [
        {"ask-context.txt": "fresh checkout content\n", "stale.txt": None},
        {"ask-context.txt": "fresh checkout content\n", "stale.txt": None},
    ]
