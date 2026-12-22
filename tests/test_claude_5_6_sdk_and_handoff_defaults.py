"""Verify Claude 5.6 defaults, SDK pins, Gemini Helium worker default, and 400K handoff nudge.

Test audit:
1. Protects the updated SDK pins, Claude 5.6 defaults, Antigravity gemini-helium worker default,
   skill.md byte cap, and Claude 1M 400K handoff cue through real Forge commands.
2. Any reverted pin, model default, Antigravity default, or 50% threshold on Claude 1M fails this test.
3. Closest existing tests are test_context_line_past_half_window.py and
   test_claude_implementation_defaults.py; no existing test checks gemini-helium via forge work
   or the 400K Claude 1M handoff boundary together with the new pins.
4. No production test seams or forge.* imports are used.
"""
from __future__ import annotations

import json
from pathlib import Path
import tomllib

from test_antigravity_build import install_agy
from test_setup import _fresh_client

STORY = "FIX-UPDATE-CLAUDE-5-6-SDKS-AND-400K-HANDOFF"
ROOT = Path(__file__).resolve().parents[1]


def test_1_new_repo_and_antigravity_defaults_and_skill_size(repo, gh, tmp_path, monkeypatch):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    config = tomllib.loads((client / "forge.toml").read_text(encoding="utf-8"))
    for kind in ("build", "fix", "lite", "grill", "design", "review"):
        assert config["models"][kind]["claude"]["model"] == "claude-sonnet-5-6", kind
    for kind in ("build", "fix", "lite"):
        assert config["models"][kind]["claude"]["subagents"] == "claude-haiku-5-5", kind
    assert config["models"]["explore"]["claude"]["model"] == "claude-haiku-5-5"
    assert (ROOT / "src/forge/templates/skill.md").stat().st_size < 61_500

    repo_config = tomllib.loads((ROOT / "forge.toml").read_text(encoding="utf-8"))
    for kind in ("build", "fix", "lite", "grill", "design", "review"):
        assert repo_config["models"][kind]["claude"]["model"] == "claude-sonnet-5-6", kind

    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\ntools = "antigravity"\nworkers = "antigravity"\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "--allow-empty", "-qm", "Use Antigravity defaults")
    repo.git("push", "-q", "origin", "main")
    install_agy(repo, monkeypatch)
    started = repo.forge("fix", "start", "Check helium default", "--done", "Helium default runs")
    assert started.returncode == 0, started.stdout + started.stderr
    worked = repo.forge("work", "check-helium-default")
    assert worked.returncode == 0, worked.stdout + worked.stderr
    assert "gemini-helium" in worked.stdout and "low" in worked.stdout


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
