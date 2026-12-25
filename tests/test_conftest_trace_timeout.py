"""Repo.forge gives subprocesses timeout headroom when release-map tracing is active."""
from __future__ import annotations

import json
import os
import subprocess

import pytest

STORY = "FIX-CONFTEST-RELEASE-TRACE-TIMEOUT"
pytestmark = pytest.mark.platform


def test_1_repo_forge_timeout_allows_headroom_under_release_map_trace(repo, tmp_path, monkeypatch):
    # Audit: protects Repo.forge's real subprocess timeout contract without any test-only helper:
    # runs real `repo.forge("--version")` untraced, under a real `_FORGE_MAP_TRACE` session, and
    # with an explicit timeout override, recording the actual timeout passed to subprocess.run.
    # Closest existing test: none; PR #815 only added per-call timeout=180 in one test file.
    trace_dir = tmp_path / "trace"
    trace_dir.mkdir()
    (trace_dir / "run.json").write_text(
        json.dumps({"run": "test", "commit": "0" * 40, "group": 1, "sources": {}}),
        encoding="utf-8",
    )

    real_run = subprocess.run
    seen_timeouts: list[int | float | None] = []

    def spy_run(*args, **kwargs):
        seen_timeouts.append(kwargs.get("timeout"))
        return real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy_run)

    with monkeypatch.context() as ctx:
        ctx.delenv("_FORGE_MAP_TRACE", raising=False)
        untraced = repo.forge("--version")
        assert untraced.returncode == 0, untraced.stdout + untraced.stderr
        assert seen_timeouts[-1] == (240 if os.name == "nt" else 60)

    with monkeypatch.context() as ctx:
        ctx.setenv("_FORGE_MAP_TRACE", str(trace_dir))
        traced = repo.forge("--version")
        assert traced.returncode == 0, traced.stdout + traced.stderr
        assert seen_timeouts[-1] == (240 if os.name == "nt" else 180)
        assert list(trace_dir.glob("*.jsonl")), "Expected real _FORGE_MAP_TRACE output"

        explicit = repo.forge("--version", timeout=42)
        assert explicit.returncode == 0, explicit.stdout + explicit.stderr
        assert seen_timeouts[-1] == 42
