"""Claude stream events and transcripts with non-dict message fields never crash Forge (#764)."""
import json

import pytest

from test_claude_worker_recovery import FIX, _client
from test_worker import calls

STORY = "fix-claude-output-string-message"


@pytest.mark.parametrize("previous", [False, True], ids=["new-client", "existing-client"])
def test_1_claude_stream_events_with_non_dict_fields_do_not_crash_worker(repo, gh, tmp_path, previous, monkeypatch):
    log, _ = _client(repo, gh, tmp_path, previous)
    monkeypatch.setenv("STUB_CLAUDE_RESULT", "Worker completed after system status")
    monkeypatch.setenv("STUB_CLAUDE_SYSTEM_MESSAGES", json.dumps([
        {"subtype": "api_retry", "data": {"message": "Rate limited, retrying"}},
        {"subtype": "status", "data": {"message": {"content": 123}}},
        {"subtype": "status", "data": {"message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": "raw"},
            {"type": "tool_use", "name": ["non-string"], "input": None},
        ]}}},
        {"type": "control_response", "response": "not-a-dict"},
        {"type": "control_response", "response": {"request_id": "forge-live-settings", "response": "not-a-dict"}},
        {"type": "control_response", "response": {"request_id": "forge-live-settings", "response": {"applied": "model"}}},
        {"type": "result", "subtype": "error_during_execution", "num_turns": 1, "is_error": False,
         "result": None, "errors": 42, "usage": "n/a"},
        {"type": "result", "subtype": "error_during_execution", "num_turns": 1, "is_error": False,
         "result": None, "errors": "single-error-text", "usage": None},
    ]))

    worked = repo.forge("work", FIX)

    assert worked.returncode == 0, worked.stdout + worked.stderr
    assert "error_during_execution\n42\n" in worked.stdout
    assert "error_during_execution\nsingle-error-text\n" in worked.stdout
    assert "Worker completed after system status" in worked.stdout
    assert "AttributeError" not in worked.stderr
    assert "TypeError" not in worked.stderr
    assert len(calls(log)) == 1


def test_2_context_warning_skips_transcript_lines_with_non_dict_message(repo, tmp_path, monkeypatch):
    transcript = tmp_path / "transcript.jsonl"
    monkeypatch.delenv("FORGE_WORKER", raising=False)
    lines = [
        json.dumps({"type": "assistant", "message": {"model": "claude-haiku-5-5", "usage": {
            "input_tokens": 100_000, "cache_read_input_tokens": 200_000,
            "cache_creation_input_tokens": 100_000, "output_tokens": 100_000,
        }}}),
        json.dumps({"type": "assistant", "message": "status notice string"}),
        json.dumps({"payload": {"type": "token_count", "info": "not-a-dict"}}),
        json.dumps({"payload": {"type": "token_count", "info": {"last_token_usage": "not-a-dict"}}}),
    ]
    transcript.write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = repo.forge("hook", "deny", input=json.dumps({
        "hook_event_name": "PreToolUse", "tool_input": {"command": "pwd"},
        "session_id": "issue-764", "transcript_path": str(transcript),
    }))

    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert "This chat uses 500K of 1M tokens." in output["additionalContext"]

    lines.append(json.dumps({"type": "assistant", "message": {"model": "claude-haiku-5-5", "usage": "not-a-dict"}}))
    transcript.write_text("\n".join(lines) + "\n", encoding="utf-8")

    bad_usage = repo.forge("hook", "deny", input=json.dumps({
        "hook_event_name": "PreToolUse", "tool_input": {"command": "pwd"},
        "session_id": "issue-764-bad-usage", "transcript_path": str(transcript),
    }))

    assert bad_usage.returncode == 0, bad_usage.stderr
    assert not bad_usage.stdout
    assert "AttributeError" not in bad_usage.stderr
