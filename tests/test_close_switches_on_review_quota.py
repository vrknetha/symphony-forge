"""Close switches on quota errors and still switches after two invalid reports.

The named-backup test exercises invalid reports only. This test catches a
quota error being charged or retried on the primary, at the close command.
Only external reviewer answers are supplied. No production seam is needed.
"""
import json
import sys

import pytest

from conftest import _install
from test_antigravity_build import install_agy
from test_close import CLEAN, CODEX_STUB, env  # noqa: F401
from test_close_backup_reviewer import _claude, _config, _settings

STORY = "forge-counts-neon-quota-exhaustion-as-an"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize(("limit", "backup"), [
    ("Neon quota exhausted", ""),
    ("usage_limit_reached", 'review_backup = "claude"\n'),
])
def test_1_close_switches_on_review_quota_before_counting_a_failure(env, monkeypatch, fake_clock, limit, backup):
    install_agy(env.repo, monkeypatch)
    _claude(env, True)
    _install(env.repo.bin, "codex", CODEX_STUB.format(python=sys.executable).replace(
        "args = sys.argv[1:]", "args = sys.argv[1:]\nif args == ['login', 'status']:\n    sys.exit(0)"))
    _settings(env, _config(env) + 'reviews = "antigravity"\n' + backup)
    item, where = env.start_fix(worker="codex")
    record = ".factory/fixes/tidy-readme.json"
    state = json.loads((where / record).read_text("utf-8"))
    env.commit(where, record, json.dumps({**state, "worker": ""}))

    invalid = {"exit": 1, "report": None,
               "say": "Unreadable Antigravity reply: finding 0 has invalid body"}
    # A named backup now takes over after the first unreadable reply.
    primary_failures = [invalid] if backup else [invalid, invalid]
    env.reviews(*primary_failures, CLEAN)
    unreadable = env.close(item)
    assert unreadable.returncode == 0, unreadable.stdout + unreadable.stderr
    assert f"Ready: {item}" in unreadable.stdout

    env.commit(where, "app.py", "print('hello again')\n")
    env.reviews({"exit": 3, "report": None, "say": limit}, CLEAN)
    limited = env.close(item)
    assert limited.returncode == 0, limited.stdout + limited.stderr
    assert f"Ready: {item}" in limited.stdout
    assert [line for line in limited.stderr.splitlines() if "Switching" in line] == [
        "Antigravity reached a quota or usage limit. Switching to Claude Code."]
    assert "did not finish" not in limited.stderr
    assert "Waiting" not in limited.stderr

    calls = [call["args"] for call in env.review_calls()]
    assert all(args[args.index("--engine") + 1] == "claude" for args in calls)
    assert [args[args.index("--claude-bin") + 1] == sys.executable for args in calls] == [
        *([True] * len(primary_failures)), False, True, False]
