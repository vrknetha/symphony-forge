"""Run receipts preserve provider counts and mark each missing count as unknown."""
import sys

import pytest

from conftest import ROOT, _install
from test_close import env  # noqa: F401 -- reuse the shared client fixtures
from test_codex_worker import _codex_repo, sdk_data  # noqa: F401 -- reuse the shared client fixtures
from test_codex_resume import RESUMING, _resuming, _sent
from test_pr_usage_summary import (
    CODEX_EDGE_STUB, _configure_codex, _how_it_went, _new_fix, _pr_body,
)
from test_run_records import configure, records
from test_story import DOC, new_story, setup

STORY = "missing-counts-hide-model-costs-and-zero"
pytestmark = pytest.mark.platform
COUNTS = ("input_tokens", "cached_input_tokens", "output_tokens")


@pytest.mark.parametrize("kind", ["worker", "read", "ask"])
def test_1_claude_preserves_reported_zero_and_output_without_input(env, kind):
    repo = env.repo
    if kind == "worker":
        configure(env)
        item, _ = env.start_fix()
        command = ("work", item)
    elif kind == "read":
        setup(repo)
        where = new_story(repo, "SHOP")
        (where / "plans/SHOP.md").write_text(DOC, encoding="utf-8")
        command = ("read", "SHOP")
    else:
        command = ("ask", "What changed?", "--model", "claude-haiku-5-5")
    repo.enable_claude_sdk()
    edge = repo.bin / "claude_agent_sdk/__init__.py"
    source = edge.read_text(encoding="utf-8").replace(
        '"input_tokens": 10, "output_tokens": 5',
        '"cache_read_input_tokens": 0, "output_tokens": 7',
    )
    edge.write_text(source, encoding="utf-8")

    result = repo.forge(*command)

    assert result.returncode == 0, result.stdout + result.stderr
    end = [row for row in records(repo, "events.jsonl")
           if row["event"] == "run end" and row["kind"] == kind][-1]
    assert tuple(end[field] for field in COUNTS) == (None, 0, 7)


@pytest.mark.parametrize("interrupted", [False, True])
def test_2_codex_keeps_reported_counts_when_cached_input_is_missing(
        repo, monkeypatch, sdk_data, interrupted):
    _codex_repo(repo, monkeypatch, sdk_data, start_task=False)
    source = (ROOT / "tests/stubs/codex-app-server").read_text(encoding="utf-8")
    source = source.replace('"cachedInputTokens": 1000, ', '')
    if interrupted:
        source = source.replace('    notify("turn/completed", threadId=THREAD, turn=turn)',
                                '    sys.exit(1)')
    _install(repo.bin, "codex-app-server", source)

    result = repo.forge("ask", "What changed?", "--model", "gpt-6.2-sol")

    assert (result.returncode != 0) == interrupted, result.stdout + result.stderr
    if interrupted:
        assert "Codex reported no end to the turn." in result.stderr
    end = [row for row in records(repo, "events.jsonl")
           if row["event"] == "run end" and row["kind"] == "ask"][-1]
    assert tuple(end[field] for field in COUNTS) == (1200, None, 300)


def test_13_codex_run_end_marks_unreported_counts_unknown(repo, monkeypatch, sdk_data):
    _codex_repo(repo, monkeypatch, sdk_data, start_task=False)
    source = (ROOT / "tests/stubs/codex-app-server").read_text(encoding="utf-8")
    _install(repo.bin, "codex-app-server", source)
    monkeypatch.setenv("STUB_CODEX_STATUS", "vanish")

    result = repo.forge("ask", "What changed?", "--model", "gpt-6.2-sol")

    assert result.returncode != 0, result.stdout + result.stderr
    end = [row for row in records(repo, "events.jsonl")
           if row["event"] == "run end" and row["kind"] == "ask"][-1]
    assert tuple(end[field] for field in COUNTS) == (None, None, None)


def test_14_codex_disconnect_after_usage_recovers_before_another_turn(
        repo, monkeypatch, sdk_data, claude_session):
    _, calls, _ = _resuming(repo, monkeypatch, sdk_data)
    source = RESUMING.replace(
        '            if os.environ.get("STUB_CODEX_STATUS") == "hold":  # stuck, as a crash would leave it',
        '            if os.environ.get("STUB_CODEX_DISCONNECT_AFTER_USAGE"):\n'
        '                usage = {"inputTokens": 1200, "cachedInputTokens": 1000, "outputTokens": 300}\n'
        '                send(method="thread/tokenUsage/updated", params={"threadId": id,\n'
        '                     "turnId": turn, "tokenUsage": {"last": usage, "total": usage}})\n'
        '                return\n'
        '            if os.environ.get("STUB_CODEX_STATUS") == "hold":  # stuck, as a crash would leave it')
    _install(repo.bin, "codex-app-server", f"#!{sys.executable}\n{source}")
    monkeypatch.setenv("STUB_CODEX_DISCONNECT_AFTER_USAGE", "1")

    disconnected = repo.forge("work", "BOARD/PAGE")

    assert disconnected.returncode != 0
    assert "Codex never reported its end" in disconnected.stderr
    assert "Codex reported it failed" not in disconnected.stderr
    end = [row for row in records(repo, "events.jsonl")
           if row["event"] == "run end" and row["kind"] == "work"][-1]
    assert tuple(end[field] for field in COUNTS) == (1200, 1000, 300)

    retry = repo.forge("work", "BOARD/PAGE")

    assert retry.stderr == ("Codex says the last turn of BOARD/PAGE is still running, so Forge "
                            "starts no second one.\nNext: wait for it to end in the Codex app, "
                            "then forge work BOARD/PAGE\n")
    assert [read["threadId"] for read in _sent(calls, "thread/read")] == ["thr-stub-1"]
    assert len(_sent(calls, "turn/start")) == 1


def test_8_pull_request_shows_reported_output_with_unknown_input(env, tmp_path, monkeypatch):
    _configure_codex(env, tmp_path, monkeypatch)
    source = CODEX_EDGE_STUB.format(python=sys.executable).replace(
        '"input_tokens": 5000, "cached_input_tokens": 2000, "output_tokens": 400',
        '"cached_input_tokens": 0, "output_tokens": 400',
    )
    _install(env.repo.bin, "codex", source)
    item, _ = _new_fix(env)

    closed = env.close(item)

    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "Review tokens: input unknown (cached 0), output 400" in _how_it_went(_pr_body(env))
