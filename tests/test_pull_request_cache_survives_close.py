"""Closing work keeps the minute cache; next refreshes default and peer branches once per run.

Includes shared fetch reuse for src/forge/migration_warnings.py.
src/forge/nextstep.py must avoid redundant checks reads after a complete empty open-PR list.
Commit resolution in src/forge/repo.py must also work through the counting git.cmd launcher.
"""
import json
import os
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

from conftest import _install
from test_board_github_once import lists, row
from test_close import body, env  # noqa: F401
from test_close_keeps_reviews_for_unchanged_branch_diffs import client
from test_prototype_build import _accept_build_decision

pytestmark = pytest.mark.platform

STORY = "keep-pr-cache"
NOW = datetime(2026, 10, 14, 15, tzinfo=timezone.utc)


def count_git(repo):
    real = shutil.which("git")
    _install(repo.bin, "git", f'''#!{sys.executable}
import pathlib, subprocess, sys
from json_log import append_json
append_json(pathlib.Path(__file__).with_name("git-calls.jsonl"), sys.argv[1:])
sys.exit(subprocess.run([{json.dumps(real)}, *sys.argv[1:]]).returncode)
''')
    log = repo.bin / "git-calls.jsonl"
    return lambda: [json.loads(line) for line in log.read_text("utf-8").splitlines()] if log.exists() else []


@pytest.mark.parametrize("previous", [False], ids=["new"])
def test_1_close_from_a_worktree_keeps_cached_lists_until_the_minute_expires(env, monkeypatch, previous):
    monkeypatch.setenv("FORGE_NOW", NOW.isoformat())
    client(env, previous)
    # The fresh client is an unsigned prototype, so its app change needs an accepted build request.
    _accept_build_decision(env.repo)
    item, where = env.start_fix()
    git_calls = count_git(env.repo)
    warmed = env.repo.forge("board", "--json")
    assert warmed.returncode == 0, warmed.stderr
    assert len(lists(env)) == 8
    assert row(json.loads(warmed.stdout), item)["pr"]["number"] is None

    # Hold close just before expiry, regardless of how long its commands take.
    monkeypatch.setenv("FORGE_NOW", (NOW + timedelta(seconds=59)).isoformat())
    # The old contract invalidated every worktree's lists on create, edit and ready.
    # Close still publishes each change, but cached readers see it at the next expiry.
    for existing in (False, True):
        if existing:
            env.open_pr(body(env.gh_calls("pr", "edit")[-1]))
        before = len(git_calls()), len(env.gh.calls())
        started = time.monotonic()
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        assert env.gh_calls("pr", "edit")
        shown = env.repo.forge("board", "--json", cwd=where if existing else env.repo.path)
        elapsed = time.monotonic() - started
        assert shown.returncode == 0, shown.stderr
        assert row(json.loads(shown.stdout), item)["pr"]["number"] is None
        # A close receipt still announces readiness while the cached list lacks its link.
        assert "ready to merge" in row(json.loads(shown.stdout), item)["next"]["line"]
        assert len(lists(env)) == 8, "close discarded the shared pull request lists"
        assert len(git_calls()) - before[0] <= 500
        assert len(env.gh.calls()) - before[1] <= 40
        assert elapsed < (180 if os.name == "nt" else 90), elapsed
    assert env.gh_calls("pr", "create") and env.gh_calls("pr", "ready")

    env.gh.respond("pr", "list", "--state", "open", stdout=json.dumps([{
        "number": 7, "headRefName": f"fix/{item}", "state": "OPEN", "title": "Published greeting",
        "body": "", "isDraft": False, "url": "https://github.com/acme/shop/pull/7"}]))
    monkeypatch.setenv("FORGE_NOW", (NOW + timedelta(seconds=60)).isoformat())
    refreshed = env.repo.forge("board", "--json")
    assert refreshed.returncode == 0, refreshed.stderr
    # The six past weeks stay cached for a day. At one minute, only the open
    # list and this week's merged list refill: eight initial calls plus two.
    assert len(lists(env)) == 10
    assert row(json.loads(refreshed.stdout), item)["pr"]["number"] == 7
    # The worktree must also see the refreshed list without another GitHub read.
    shared = env.repo.forge("board", "--json", cwd=where)
    assert shared.returncode == 0, shared.stderr
    assert row(json.loads(shared.stdout), item)["pr"]["number"] == 7
    assert len(lists(env)) == 10


@pytest.mark.parametrize("previous", [False], ids=["new"])
def test_2_next_fetches_default_settings_once_and_fetches_again_on_the_next_run(env, monkeypatch, previous):
    client(env, previous)
    # Keep the fixture within the new-client prototype gate before closing its app change.
    _accept_build_decision(env.repo)
    monkeypatch.setenv("FORGE_NOW", NOW.isoformat())
    # Both ready-to-merge advice and the demo check read the default branch's settings.
    env.commit(env.repo.path, "Dockerfile", "FROM scratch\n")
    env.repo.git("push", "-q", "origin", "main")
    item, _ = env.start_fix()
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    env.open_pr(body(env.gh_calls("pr", "edit")[-1]))
    git_calls = count_git(env.repo)
    for _ in range(2):
        before = len(git_calls()), len(env.gh.calls())
        started = time.monotonic()
        shown = env.repo.forge("next")
        elapsed = time.monotonic() - started
        assert shown.returncode == 0, shown.stderr
        assert item in shown.stdout and "ready" in shown.stdout, shown.stdout
        calls = git_calls()[before[0]:]
        fetches = [call for call in calls if call[0] == "fetch"]
        # The old contract fetched only main. Migration warnings now need peer
        # branches too; that one snapshot must also supply default settings.
        assert fetches == [["fetch", "-q", "--prune", "origin",
                            "+refs/heads/*:refs/remotes/origin/*"]], fetches
        assert len(calls) <= 180
        # Allow one fresh cleanup lookup per run. Keep the budget for all other reads.
        github_calls = env.gh.calls()[before[1]:]
        cleanup = ["api", "graphql", "-F", "query=@-"]
        assert sum(call[:len(cleanup)] == cleanup for call in github_calls) == 1, github_calls
        assert len(github_calls) - 1 <= 13, github_calls
        assert elapsed < (90 if os.name == "nt" else 30), elapsed
