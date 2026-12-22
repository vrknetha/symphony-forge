"""Verify Claude 5.6 defaults, Gemini Helium worker defaults, and 400K handoff thresholds.

Test audit:
1. Protects Claude 5.6 init/repo defaults, Antigravity gemini-helium defaults on initialized
   repositories across both the first fix round and the repair round, skill.md byte cap, and
   the Claude 1M 400K handoff cue alongside retained 50% thresholds for 200K Claude and 1M
   non-Claude windows through real Forge commands.
2. Any reverted Claude 5.6 default, Antigravity default or repair-round model selection, or
   handoff threshold (40% on Claude 1M, 50% on 200K Claude and 1M non-Claude) fails this test.
3. Closest existing tests are test_context_line_past_half_window.py,
   test_antigravity_build.py, and test_claude_implementation_defaults.py; no existing test
   exercises gemini-helium on an initialized repository across both a fix round and its repair
   round, or verifies 200K Claude and 1M non-Claude token_count boundaries together with 400K.
4. No production test seams or forge.* imports are used.
"""
from __future__ import annotations

import json
from pathlib import Path
import tomllib

from test_antigravity_build import install_agy
from test_close import blocked, env as close_env, finding
from test_setup import _fresh_client
from test_worker import calls

STORY = "FIX-UPDATE-CLAUDE-5-6-SDKS-AND-400K-HANDOFF"
ROOT = Path(__file__).resolve().parents[1]


def test_1_new_repo_and_antigravity_defaults_and_skill_size(repo, gh, tmp_path, monkeypatch):
    review = close_env.__wrapped__(repo, gh, tmp_path, monkeypatch)
    log = install_agy(repo, monkeypatch)
    client, initialized = _fresh_client(repo, gh, tmp_path, "--tools", "antigravity")
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    config = tomllib.loads((client / "forge.toml").read_text(encoding="utf-8"))
    assert config["tools"] == "antigravity"
    assert config["workers"] == "antigravity"
    for kind in ("build", "fix", "lite", "grill", "design", "review"):
        assert config["models"][kind]["claude"]["model"] == "claude-sonnet-5-6", kind
    for kind in ("build", "fix", "lite"):
        assert config["models"][kind]["claude"]["subagents"] == "claude-haiku-5-5", kind
    assert config["models"]["explore"]["claude"]["model"] == "claude-haiku-5-5"
    assert (ROOT / "src/forge/templates/skill.md").stat().st_size < 61_500

    repo_config = tomllib.loads((ROOT / "forge.toml").read_text("utf-8"))
    for kind in ("build", "fix", "lite", "grill", "design", "review"):
        assert repo_config["models"][kind]["claude"]["model"] == "claude-sonnet-5-6", kind

    # Seed an accepted prototype-build decision on origin/main (matching test_close.Forge.approve_working_build)
    # so forge close can review the fix without altering the initialized forge.toml.
    writer = tmp_path / "working-build-writer"
    repo.git("clone", "-q", repo.git("remote", "get-url", "origin", cwd=client), str(writer))
    review.commit(writer, "docs/decisions/0000-prototype-build.md",
                  '---\nstatus: accepted\nconfirmed_by: "A Client"\n---\n'
                  '# Build the demo to check its defaults\n', "Request the working build")
    repo.git("push", "-q", "origin", "main", cwd=writer)
    repo.git("fetch", "-q", "origin", cwd=client)
    repo.git("merge", "-q", "--no-edit", "origin/main", cwd=client)
    monkeypatch.setenv("STUB_AGY_COMMIT", "1")
    started = repo.forge("fix", "start", "Check helium default", "--done", "Helium default runs",
                         "--kind", "mechanical", cwd=client)
    assert started.returncode == 0, started.stdout + started.stderr
    fix_dir = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    worked = repo.forge("work", "check-helium-default", cwd=client)
    assert worked.returncode == 0, worked.stdout + worked.stderr
    assert "Antigravity runs gemini-helium at low." in worked.stdout
    round_one = calls(log)
    assert [(r["params"]["configId"], r["params"]["value"]) for r in round_one
            if r.get("method") == "session/set_config_option"] == [
                ("model", "gemini-helium"), ("thought_level", "low"),
            ]

    repo.git("commit", "--allow-empty", "-qm", "Record worker proof", "-m",
             "Proof list:\n- Done when: check: stub worker wrote the change", cwd=fix_dir)
    review.reviews(blocked(finding("P0", "Missing detail", "antigravity.txt")))
    closed = repo.forge("close", "check-helium-default", "--reviewer", "codex", cwd=client)
    assert closed.returncode != 0
    assert "Missing detail" in closed.stdout + closed.stderr

    repaired = repo.forge("work", "check-helium-default", cwd=client)
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    assert "Antigravity runs gemini-helium at high." in repaired.stdout
    round_two = calls(log)[len(round_one):]
    assert [(r["params"]["configId"], r["params"]["value"]) for r in round_two
            if r.get("method") == "session/set_config_option"] == [
                ("model", "gemini-helium"), ("thought_level", "high"),
            ]


def test_2_claude_1m_handoff_nudges_at_400k_and_keeps_50_percent_elsewhere(repo, tmp_path, monkeypatch):
    transcript = tmp_path / "transcript.jsonl"
    monkeypatch.delenv("FORGE_WORKER", raising=False)

    def hook(session, **fields):
        return repo.forge("hook", "deny", input=json.dumps({
            "hook_event_name": "PreToolUse", "tool_input": {"command": "pwd"},
            "session_id": session, "transcript_path": str(transcript), **fields,
        }))

    def write_claude(total, model="claude-sonnet-5-6"):
        with transcript.open("a", encoding="utf-8") as log:
            log.write(json.dumps({"type": "assistant", "message": {"model": model, "usage": {
                "input_tokens": total, "cache_read_input_tokens": 0,
                "cache_creation_input_tokens": 0, "output_tokens": 0,
            }}}) + "\n")

    def write_non_claude(total, window=1_000_000):
        with transcript.open("a", encoding="utf-8") as log:
            log.write(json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {
                "model_context_window": window,
                "last_token_usage": {"total_tokens": total},
            }}}) + "\n")

    write_claude(399_999)
    below = hook("below-400k")
    assert below.returncode == 0 and not below.stdout

    write_claude(400_000)
    at_400k = hook("at-400k")
    assert at_400k.returncode == 0
    assert "This chat uses 400K of 1M tokens." in json.loads(at_400k.stdout)["hookSpecificOutput"]["additionalContext"]

    write_claude(99_999, model="claude-sonnet-4-5")
    small_below = hook("small-200k")
    assert small_below.returncode == 0 and not small_below.stdout

    write_claude(100_000, model="claude-sonnet-4-5")
    small_at_half = hook("small-200k")
    assert small_at_half.returncode == 0 and not small_at_half.stdout

    write_claude(100_001, model="claude-sonnet-4-5")
    small_over_half = hook("small-200k")
    assert small_over_half.returncode == 0
    assert "This chat uses 100,001 of 200K tokens." in json.loads(small_over_half.stdout)["hookSpecificOutput"]["additionalContext"]

    write_non_claude(400_000)
    non_claude_400k = hook("non-claude-1m")
    assert non_claude_400k.returncode == 0 and not non_claude_400k.stdout

    write_non_claude(500_000)
    non_claude_half = hook("non-claude-1m")
    assert non_claude_half.returncode == 0 and not non_claude_half.stdout

    write_non_claude(500_001)
    non_claude_over_half = hook("non-claude-1m")
    assert non_claude_over_half.returncode == 0
    assert "This chat uses 500,001 of 1M tokens." in json.loads(non_claude_over_half.stdout)["hookSpecificOutput"]["additionalContext"]
