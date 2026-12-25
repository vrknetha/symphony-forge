"""Repo.forge gives subprocesses timeout headroom when release-map tracing is active."""
from __future__ import annotations

import os

import pytest

import conftest

STORY = "FIX-CONFTEST-RELEASE-TRACE-TIMEOUT"
pytestmark = pytest.mark.platform


def test_1_default_forge_timeout_allows_headroom_under_release_map_trace(repo, monkeypatch):
    # Audit: protects the conftest test-harness timeout contract so release `forge test --full`
    # runs (which set _FORGE_MAP_TRACE and slow Python subprocesses under sys.setprofile) get
    # 180s headroom on POSIX instead of flaking at 60s, while preserving 60s normal / 240s Windows.
    # Closest existing test: none; PR #815 only added per-call timeout=180 in one test file.
    with monkeypatch.context() as ctx:
        ctx.delenv("_FORGE_MAP_TRACE", raising=False)
        assert conftest.default_forge_timeout() == (240 if os.name == "nt" else 60)
        version = repo.forge("--version")
        assert version.returncode == 0, version.stdout + version.stderr
    with monkeypatch.context() as ctx:
        ctx.setenv("_FORGE_MAP_TRACE", "1")
        assert conftest.default_forge_timeout() == (240 if os.name == "nt" else 180)
