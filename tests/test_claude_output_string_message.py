"""Claude stream events and transcripts with non-dict message fields never crash Forge (#764)."""
import json

from test_claude_worker_recovery import FIX, _client
from test_worker import calls

STORY = "fix-claude-output-string-message"


def test_1_claude_stream_events_with_non_dict_fields_do_not_crash_worker(repo, gh, tmp_path, monkeypatch):
    log, _ = _client(repo, gh, tmp_path, previous=False)
    monkeypatch.setenv("STUB_CLAUDE_RESULT", "Worker completed after system status")
    monkeypatch.setenv("STUB_CLAUDE_SYSTEM_MESSAGES", json.dumps([
        {"subtype": "api_retry", "data": {"message": "Rate limited, retrying", "response": "429", "usage": "n/a"}},
        {"subtype": "status", "data": {"message": {"content": "plain string content"}}},
        {"subtype": "status", "data": {"message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": "raw"},
            {"type": "tool_use", "name": ["non-string"], "input": None},
        ]}}},
    ]))

    worked = repo.forge("work", FIX)

    assert worked.returncode == 0, worked.stdout + worked.stderr
    assert "Worker completed after system status" in worked.stdout
    assert "AttributeError" not in worked.stderr
    assert len(calls(log)) == 1


def test_2_context_warning_skips_transcript_lines_with_non_dict_message(repo, tmp_path, monkeypatch):
    transcript = tmp_path / "transcript.jsonl"
    monkeypatch.delenv("FORGE_WORKER", raising=False)
    transcript.write_text("\n".join([
        json.dumps({"type": "assistant", "message": {"model": "claude-haiku-5-5", "usage": {
            "input_tokens": 100_000, "cache_read_input_tokens": 200_000,
            "cache_creation_input_tokens": 100_000, "output_tokens": 100_000,
        }}}),
        json.dumps({"type": "assistant", "message": "status notice string"}),
        json.dumps({"payload": {"type": "token_count", "info": "not-a-dict"}}),
    ]) + "\n", encoding="utf-8")

    result = repo.forge("hook", "deny", input=json.dumps({
        "hook_event_name": "PreToolUse", "tool_input": {"command": "pwd"},
        "session_id": "issue-764", "transcript_path": str(transcript),
    }))

    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert "This chat uses 500K of 1M tokens." in output["additionalContext"]
