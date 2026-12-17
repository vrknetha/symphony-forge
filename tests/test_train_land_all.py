"""forge land batches close and check each change before its own merge."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from conftest import machine_cores
from test_close import env  # noqa: F401
from test_land import _workers, land  # noqa: F401 -- the runner pair uses the land fixture
from test_queue_land_all import _fix, _number, _settings, client  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    _failed_pair,
    runner_cleanup,  # noqa: F401 -- stop detached children even on a failed assertion
)

STORY = "FORGE-MERGEBASE-1-FRESH"


def _fast_polls(repo) -> None:
    startup = repo.bin / "sitecustomize.py"
    startup.write_text((startup.read_text("utf-8") if startup.exists() else "") + """
import time
_skipped, _sleep, _monotonic = 0.0, time.sleep, time.monotonic


def _poll(seconds):
    global _skipped
    if seconds == 60:
        _skipped += 56
        _sleep(4)
    else:
        _sleep(seconds)


time.sleep, time.monotonic = _poll, lambda: _monotonic() + _skipped
""", "utf-8")


@pytest.fixture
def train(client, monkeypatch):
    """Keep the fixture name used by the named-batch, close and upgrade tests."""
    env = client
    machine_cores(env.repo, 20)
    _fast_polls(env.repo)
    monkeypatch.setenv("FORGE_CHECKS_POLL", "60")
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "4500")
    env.remote = Path(env.repo.git("remote", "get-url", "origin")).as_posix()
    env.common = Path(env.repo.git("rev-parse", "--path-format=absolute", "--git-common-dir"))
    return env


def _all(env):
    return env.repo.forge("land", "--all", timeout=600)


def _ready(env, monkeypatch, slugs, first=1, files=None) -> dict[str, str]:
    """Real fixes, each closed ready on its own file; return their closed heads."""
    heads = {}
    for day, slug in enumerate(slugs, first):
        changed = (files or {}).get(slug, {f"{slug}.py": f"print('{slug}')\n"})
        where = _fix(env, monkeypatch, slug, day, changed, status="working",
                     message=f"Worker round\n\nProof list:\n- Done when: check: {slug} is changed")
        closed = env.repo.forge("close", slug)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        heads[slug] = env.repo.git("rev-parse", "HEAD", cwd=where)
    return heads


def _merge_heads(env) -> list[tuple[str, str]]:
    return [(call[2], call[call.index("--match-head-commit") + 1]) for call in env.gh_calls("pr", "merge")]


def test_1_two_ready_batch_members_merge_on_their_own_passing_checks(train, monkeypatch):
    """Extend the batch contract to a second ready head after the first advances main."""
    env = train
    machine_cores(env.repo, 2)  # One place makes the first merge precede the second.
    _settings(env, test_place="ci")
    env.gh.respond("api", "repos/{owner}/{repo}/rules/branches/main", stdout="[]")
    heads = _ready(env, monkeypatch, ("aa", "bb"))
    started = len(env.gh_calls("api"))

    done = env.repo.forge("land", "aa", "bb", timeout=600)

    assert done.returncode == 0, done.stdout + done.stderr
    assert _merge_heads(env) == [(_number(f"fix/{slug}"), heads[slug]) for slug in ("aa", "bb")]
    tested = {call[-1].split("/commits/", 1)[1].split("/", 1)[0]
              for call in env.gh_calls("api")[started:] if "/check-runs?" in call[-1]}
    assert tested == set(heads.values())
    for slug in ("aa", "bb"):
        assert env.repo.git("show", f"main:{slug}.py", cwd=env.remote) == f"print('{slug}')"


@pytest.mark.parametrize("command", [("--all",), ("cart", "shipping"), ("cart",),
                                     ("cart", "--tool", "claude", "--note", "Keep the cart total.")])
def test_2_land_finishes_work_before_waiting_for_a_shared_retry(land, tmp_path, monkeypatch, command):
    """A failed shared check must defer the merge without swallowing close or worker instructions."""
    repo = land.repo
    _failed_pair(land, tmp_path, monkeypatch)
    if command == ("cart",):
        land.commit(tmp_path / "repo-fix-cart", "cart.py", "# corrected\n",
                    "Correct the cart\n\nProof list:\n- Done when: check: read cart.py")
    done = repo.forge("land", *command)
    output = done.stdout + done.stderr
    if "--note" in command:
        assert any(command[-1] in worker["brief"] for worker in _workers(land)), output
    else:
        assert done.returncode == 0 and "Closing cart." in output, output
        if command == ("cart",):
            assert repo.git("rev-parse", "origin/fix/cart") == repo.git("rev-parse", "fix/cart")
        else:
            assert "Closing shipping." in output and "Waiting (2)" in output, output
            assert "it waits for the shared check." in output, output
    assert not _merge_heads(land)


def test_3_a_named_batch_never_merges_a_candidate_whose_checks_fail(train, monkeypatch):
    """Protect the per-candidate check. The closest test only proves named selection; this covers its checks.

    A regression lets a green combined result authorize aa after aa's own tests turn red.
    The GitHub edge stub turns aa red when its individual close reads the pull request. No
    production seam is needed.
    """
    env = train
    heads = _ready(env, monkeypatch, ("aa", "bb"))
    gh = env.repo.bin / "gh"
    check = """import json
rows = [{"name": "tests", "status": "completed", "conclusion": "failure"},
        {"name": "forge-pr-check", "status": "completed", "conclusion": "success"}]
(here / "checks-fix-aa.txt").write_text("".join(json.dumps(row) + "\\n" for row in rows))
"""
    check = "".join(f"    {line}\n" for line in check.strip().splitlines())
    marker = 'if args[:2] == ["pr", "list"] and "--head" in args:'
    before_list = gh.read_text("utf-8").replace(marker, '''if args[:2] == ["pr", "list"] and "--head" in args and \
        args[args.index("--head") + 1] == "fix/aa":
''' + check + marker, 1)
    gh.write_text(before_list, "utf-8")

    done = env.repo.forge("land", "aa", "bb", timeout=600)
    text = done.stdout + done.stderr

    assert done.returncode == 1, text
    assert "Needs you (1): aa" in done.stdout, text
    assert "Checks failed on the pull request: tests." in done.stdout, text
    assert "bb merged." in done.stdout, text
    assert not any(number == _number("fix/aa") for number, _ in _merge_heads(env)), text
    assert any(number == _number("fix/bb") and head == heads["bb"]
               for number, head in _merge_heads(env)), text
    assert not any(call[:2] == ["pr", "create"] and
                   call[call.index("--head") + 1].startswith("forge-merge-train/")
                   for call in env.gh.calls()), text
