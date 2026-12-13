"""Review run endings retain known counts and mark missing counts unknown."""
import os
import sys

import pytest

from conftest import ROOT, _install
from test_antigravity_build import install_agy
from test_close import PIN
from test_close import env as env
from test_run_records import records

STORY = "missing-counts-hide-model-costs-and-zero"
pytestmark = pytest.mark.platform

CODEX_FAILED = '''#!{python}
import json, sys
args = sys.argv[1:]
if args == ["login", "status"]:
    print('{{"loggedIn": true}}')
    sys.exit(0)
sys.stdin.read()
for event in (
    {{"type": "thread.started", "thread_id": "failed-review"}},
    {{"type": "turn.failed", "usage": {{"input_tokens": 17, "cached_input_tokens": 11,
                                      "output_tokens": 5, "reasoning_output_tokens": 2}}}},
):
    print(json.dumps(event), flush=True)
sys.exit(1)
'''


def review_ends(repo, item):
    return [row for row in records(repo, "events.jsonl")
            if row["item"] == item and row["event"] == "run end" and row["kind"] == "review"]


def use_real_autoreview(repo, tmp_path, monkeypatch):
    fixture = ROOT / "tests" / "fixtures" / f"autoreview-{PIN[:8]}"
    monkeypatch.setenv("AUTOREVIEW", str(fixture / "scripts" / "autoreview"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "agent-data"))
    (repo.bin / "claude_agent_sdk.py").unlink(missing_ok=True)


def test_3_antigravity_failed_review_keeps_missing_cache_unknown(env, tmp_path, monkeypatch):
    repo = env.repo
    install_agy(repo, monkeypatch)
    use_real_autoreview(repo, tmp_path, monkeypatch)
    settings = (repo.path / "forge.toml").read_text(encoding="utf-8")
    env.commit(repo.path, "forge.toml", settings + 'tools = "both"\nreviews = "antigravity"\n'
               '[models.review.antigravity]\nmodel = "gemini-4-neon"\n')
    repo.git("push", "-q", "origin", "main")
    item, _ = env.start_fix(worker="claude")
    env.open_pr("Keep review token counts")
    monkeypatch.setenv("STUB_AGY_NO_CACHE", "1")
    monkeypatch.setenv("STUB_AGY_REVIEW_PERMISSION", "request")
    refused = env.close(item)
    assert refused.returncode == 1, refused.stdout + refused.stderr
    failed = review_ends(repo, item)
    assert failed and all(row["outcome"] == "failed" for row in failed)
    for row in failed:
        assert type(row["input_tokens"]) is int and row["input_tokens"] > 0
        assert row["cached_input_tokens"] is None
        assert type(row["output_tokens"]) is int and row["output_tokens"] > 0


def test_4_codex_failed_turn_usage_is_recorded_by_close(env, tmp_path, monkeypatch):
    repo = env.repo
    use_real_autoreview(repo, tmp_path, monkeypatch)
    engine = "review-codex"
    _install(repo.bin, engine, CODEX_FAILED.format(python=sys.executable))
    monkeypatch.setenv("CODEX_BIN", str(repo.bin / (f"{engine}.cmd" if os.name == "nt" else engine)))
    settings = (repo.path / "forge.toml").read_text(encoding="utf-8")
    env.commit(repo.path, "forge.toml", settings + 'reviews = "codex"\n'
               '[models.review.codex]\nmodel = "gpt-6-sol"\n')
    repo.git("push", "-q", "origin", "main")
    item, _ = env.start_fix(worker="claude")

    refused = env.close(item)

    assert refused.returncode == 1, refused.stdout + refused.stderr
    failed = review_ends(repo, item)
    assert failed and all(row["outcome"] == "failed" for row in failed)
    for row in failed:
        for key in ("input_tokens", "cached_input_tokens", "output_tokens"):
            assert type(row[key]) is int and row[key] > 0
