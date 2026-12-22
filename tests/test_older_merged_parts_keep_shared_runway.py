"""An unfinished story with a part merged more than six weeks ago keeps its shared runway
across machines without local timing logs, even when the bulk older-PR listing omits the
part or an earlier cached PR entry lacks its body."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import conftest
from test_board_counts import PLAN, board, clock, configure, ready_pr, rows
from test_close import approve_story, env  # noqa: F401 # pytest fixture imported for injection
from test_close_keeps_reviews_for_unchanged_branch_diffs import client
from test_story import READER

STORY = "review-finding-left-open-by-forge-board"


def _field_filtering_github(env, monkeypatch, prs, *, omit_from_bulk=()):
    """Fake GitHub at the CLI edge, filtering --state, --head, --search, and --json fields.

    Real `gh pr list --json headRefName,number,mergedAt` never includes `body`, and a repo
    with more than 1,000 older merged PRs can omit an older branch from the bulk search.
    """
    gh = env.repo.bin / "gh"
    source = gh.read_text("utf-8")
    if "FIELD FILTER" not in source:
        gh.write_text(source.replace('sys.stdout.write(rule["stdout"])', '''output = rule["stdout"]  # FIELD FILTER
        if args[:2] == ["pr", "list"] and output.startswith("["):
            found = json.loads(output)
            if "--state" in args and args[args.index("--state") + 1] != "all":
                state = args[args.index("--state") + 1].upper()
                found = [pr for pr in found if pr.get("state") == state]
            if "--head" in args:
                head = args[args.index("--head") + 1]
                found = [pr for pr in found if pr.get("headRefName") == head]
            elif "--search" in args and args[args.index("--search") + 1].startswith("merged:*.."):
                omit = set(json.loads(os.environ.get("FORGE_TEST_OMIT_BULK", "[]")))
                found = [pr for pr in found if pr.get("headRefName") not in omit]
            if "--search" in args:
                query = args[args.index("--search") + 1].removeprefix("merged:")
                low, _, high = query.partition("..")
                found = [pr for pr in found if (day := (pr.get("mergedAt") or "")[:10])
                         and low <= day <= high]
            if "--json" in args:
                fields = args[args.index("--json") + 1].split(",")
                found = [{k: pr[k] for k in fields if k in pr} for pr in found]
            output = json.dumps(found)
        sys.stdout.write(output)'''), "utf-8")
    env.gh.respond("pr", "list", stdout=json.dumps(prs))
    if omit_from_bulk:
        monkeypatch.setenv("FORGE_TEST_OMIT_BULK", json.dumps(list(omit_from_bulk)))


def _teammate_clone(env, tmp_path: Path) -> Path:
    """A second machine cloned from origin with no local timing logs or PR caches."""
    clone = tmp_path / "teammate"
    origin = env.repo.git("remote", "get-url", "origin").strip()
    env.repo.git("clone", "-q", origin, str(clone))
    return clone


@pytest.mark.parametrize("gap", ["bulk-omits-older-pr", "partial-by-branch"])
def test_1_older_merged_part_keeps_shared_runway_on_teammate_machine(env, monkeypatch, tmp_path, gap):
    client(env, False)
    conftest._install(env.repo.bin, "claude", READER.format(python=sys.executable))
    configure(env, "agent")
    then = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(weeks=8)
    for name in ("FORGE_NOW", "GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"):
        monkeypatch.setenv(name, then.isoformat())
    approve_story(env.repo, PLAN)
    env.repo.git("merge", "-q", "--no-edit", "story/SHOP")
    env.repo.git("push", "-q", "origin", "main")
    started = env.repo.forge("task", "start", "SHOP/T1")
    assert started.returncode == 0, started.stdout + started.stderr
    env.commit(Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1]), "t1.py", "print('T1')\n")
    at = lambda hours: (then - timedelta(hours=hours)).isoformat()  # noqa: E731 # local test timestamp helper
    with (env.repo.path / ".git/forge/events.jsonl").open("a", encoding="utf-8") as events:
        for event in ({"id": "T1-phase", "event": "work phase", "phase": "building", "at": at(2)},
                      {"id": "T1-start", "event": "run start", "kind": "worker", "round": 1, "at": at(2)},
                      {"id": "T1-end", "event": "run end", "kind": "worker", "run_id": "T1-start", "at": at(1)}):
            events.write(json.dumps({**event, "item": "SHOP/T1"}) + "\n")
    closed = env.close("SHOP/T1")
    assert closed.returncode == 0, closed.stdout + started.stderr
    pr = {**ready_pr(env, "SHOP/T1", "task/SHOP-T1"), "state": "MERGED", "mergedAt": then.isoformat()}
    env.repo.git("merge", "-q", "--no-edit", "task/SHOP-T1")
    env.repo.git("push", "-q", "origin", "main")
    for name in ("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"):
        monkeypatch.delenv(name)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    clock(monkeypatch, now)
    _field_filtering_github(env, monkeypatch, [pr], omit_from_bulk=("task/SHOP-T1",) if gap == "bulk-omits-older-pr" else ())

    machine_a = env.repo.path
    shop_a = rows(board(env.repo))["SHOP"]
    assert shop_a["state"] == "building"

    teammate = _teammate_clone(env, tmp_path)
    assert not (teammate / ".git/forge/events.jsonl").exists()
    assert not (teammate / ".git/forge/timings.jsonl").exists()
    if gap == "partial-by-branch":
        cache_dir = teammate / ".git/forge"
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / "past-people.json").write_text(json.dumps({
            "fetched_at": now.isoformat(),
            "data": [{"number": pr["number"], "headRefName": pr["headRefName"],
                      "mergedAt": pr["mergedAt"], "author": pr["author"], "mergedBy": pr["mergedBy"]}],
        }), encoding="utf-8")

    env.repo.path = teammate
    before_calls = len([call for call in env.gh_calls("pr", "list") if "--head" in call])
    shop_b = rows(board(env.repo))["SHOP"]
    after_calls = len([call for call in env.gh_calls("pr", "list") if "--head" in call])
    assert after_calls == before_calls + 1, "must fetch the older part's PR body with --head"

    # Second refresh on the same day reuses the cached PR body.
    board(env.repo)
    assert len([call for call in env.gh_calls("pr", "list") if "--head" in call]) == after_calls

    first = lambda row: min(datetime.fromisoformat(i["start"]) for i in row["intervals"])  # noqa: E731 # local test interval helper
    assert first(shop_a) <= then - timedelta(hours=2)
    assert first(shop_b) == first(shop_a), (shop_a["intervals"], shop_b["intervals"])
    assert shop_b["intervals"] == shop_a["intervals"]
    env.repo.path = machine_a
