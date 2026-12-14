"""`forge board` serves a live page on this computer only: a server on 127.0.0.1 that answers only
with its run's token, serves a fresh snapshot after any change and the same one when nothing
changed, rebuilds only the rows that changed, tells the page through its events stream, and shows
a teammate's pushed work after its next fetch. The real command and HTTP are all the tests use.
Exercises src/forge/board.py and src/forge/board_server.py through their live HTTP boundary.
"""
from __future__ import annotations

import http.client
import json
import os
import queue
import re
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from conftest import Repo
from test_board import DOC
from test_board_counts import github
from test_board_dependency_timelines import _client
from test_story import worktree

STORY = "FORGE-BOARD-4"


@pytest.fixture(params=["new"])
def client(repo, gh, tmp_path, request):
    _client(repo, gh, tmp_path, request.param)
    gh.respond("pr", "list", stdout="[]")
    gh.respond("api", "graphql", stdout=json.dumps({"data": {"repository": {"pullRequests": {"nodes": []}}}}))
    return repo


class Address(str):
    """The page address; `process` is the running `forge board`, for a test that stops it."""


@contextmanager
def live(repo, command=None, **env):
    """Run `forge board` until the test ends, and give its page address. A request waits for its
    rebuild unless the test sets a shorter wait, so every answer is fresh on a slow test machine."""
    process = subprocess.Popen([sys.executable, str(command or repo.bin / "forge"), "board"],
                               cwd=repo.path, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, encoding="utf-8",
                               env={**os.environ, "FORGE_BOARD_REBUILD_WAIT": "120", **env})
    lines: queue.Queue[str | None] = queue.Queue()
    threading.Thread(target=lambda: [*map(lines.put, process.stdout), lines.put(None)], daemon=True).start()
    try:
        while (line := lines.get(timeout=120)) is not None:
            if found := re.search(r"http://127\.0\.0\.1:\d+/\?token=[\w-]+", line):
                break
        assert line is not None, process.stderr.read()
        address = Address(found[0])
        address.process = process
        yield address
    finally:
        process.terminate()
        process.wait(timeout=30)
        process.stdout.close()
        process.stderr.close()



def get(url, path="/", token=True):
    """Status, headers and body of one request; token=False leaves it out, a string replaces it."""
    parts = urlsplit(url)
    secret = parts.query.removeprefix("token=")
    query = {True: f"token={secret}", False: ""}.get(token, f"token={token}")
    joined = "&" if "?" in path else "?"
    try:
        with urllib.request.urlopen(f"{parts.scheme}://{parts.netloc}{path}{joined}{query}", timeout=120) as answer:
            return answer.status, answer.headers, answer.read()
    except urllib.error.HTTPError as refused:
        return refused.code, refused.headers, refused.read()


def snapshot(url):
    status, _, body = get(url, "/board.json")
    assert status == 200, body
    return json.loads(body)


@contextmanager
def open_page(url):
    """Keep the page's events stream open for tests of periodic remote refresh."""
    address = urlsplit(url)
    stream = http.client.HTTPConnection(address.hostname, address.port, timeout=60)
    answer = None
    try:
        stream.request("GET", f"/events?{address.query}")
        answer = stream.getresponse()
        assert answer.status == 200
        yield answer
    finally:
        if answer is not None:
            answer.close()
        stream.close()


def fix(repo, slug):
    started = repo.forge("fix", "start", f"Readers see {slug}", "--done", "The board agrees", "--slug", slug, "--kind", "backend")
    assert started.returncode == 0, started.stderr
    return worktree(repo, f"fix/{slug}")


def commit(tree, name):
    (tree / name).write_text("changed\n", encoding="utf-8")
    subprocess.run(["git", "add", name], cwd=tree, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", f"Change {name}"], cwd=tree, check=True, capture_output=True)


def clone(repo, tmp_path):
    teammate = Repo(tmp_path / "teammate", repo.bin)
    repo.git("clone", "-q", repo.git("remote", "get-url", "origin"), str(teammate.path))
    return teammate


def capture_board(repo, path):
    full_path = path / "full-board.json"
    full = repo.forge("board", "--out", str(full_path))
    assert full.returncode == 0, full.stdout + full.stderr
    trimmed = repo.forge("board", "--json")
    assert trimmed.returncode == 0, trimmed.stdout + trimmed.stderr
    return json.loads(full_path.read_text("utf-8")), json.loads(trimmed.stdout)


def pushed(teammate, message, files):
    """A teammate's change, landed on the default branch the way a merged pull request lands."""
    for rel, text in files.items():
        teammate.write(rel, text)
    teammate.git("add", "-A")
    teammate.git("commit", "-qm", message)
    teammate.git("push", "-q", "origin", "HEAD:main")


def _dated_git(repo, monkeypatch, at, *args):
    stamp = at.astimezone(timezone.utc).isoformat()
    with monkeypatch.context() as dated:
        dated.setenv("GIT_AUTHOR_DATE", stamp)
        dated.setenv("GIT_COMMITTER_DATE", stamp)
        return repo.git(*args)


def released_story_and_fix(repo, monkeypatch, key="SHOP", tag="v8.7.6"):
    """Build released board facts with real squash commits and the story-completion trailer."""
    repo.git("config", "core.hooksPath", (repo.path.parent / "no-hooks").as_posix())
    now = datetime.fromisoformat(os.environ["FORGE_NOW"].replace("Z", "+00:00"))
    now = now.replace(tzinfo=now.tzinfo or timezone.utc)
    plan_at, tag_at = now - timedelta(days=3), now - timedelta(minutes=30)
    title = "Shoppers can save a basket" if key == "SHOP" else "Readers can keep an archive"
    doc = DOC.replace("Shoppers can save a basket", title)
    repo.git("switch", "-q", "main")
    plan_path = repo.path / f"plans/{key}.md"
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_bytes(doc.encode("utf-8"))
    repo.write(f".factory/stories/{key}/story.json", json.dumps({
        "doc": f"plans/{key}.md", "title": title, "status": "approved"}))
    repo.git("add", "-A")
    _dated_git(repo, monkeypatch, plan_at, "commit", "-q", "-m", f"Approve {key}")

    task_seconds = {"SAVE": 900, "SHOW": 1200, "SHARE": 1800}
    for offset, (tid, seconds) in enumerate(task_seconds.items(), start=1):
        branch = f"task/{key}-{tid}"
        repo.git("switch", "-q", "-c", branch, "main")
        merged_at = now - timedelta(minutes=60 - offset * 5)
        started_at = merged_at - timedelta(seconds=seconds)
        repo.write(f".factory/stories/{key}/tasks/{tid}.json", json.dumps({
            "kind": "task", "branch": branch, "status": "merged", "round": 1,
            "steps": [{"step": "start", "at": started_at.isoformat()}]}))
        repo.write(f"src/{key.lower()}-{tid.lower()}.py", f"# {tid}\n")
        repo.git("add", "-A")
        _dated_git(repo, monkeypatch, merged_at - timedelta(seconds=1),
                   "commit", "-q", "-m", f"Finish {key} {tid}")
        repo.git("switch", "-q", "main")
        repo.git("merge", "-q", "--squash", branch)
        message = f"Merge {branch}"
        if tid == "SHARE":
            message += (f"\n\nForge-story-done: "
                        + json.dumps({"key": key, "outcome": title + " for later."}))
        _dated_git(repo, monkeypatch, merged_at, "commit", "-q", "-m", message)
        repo.git("branch", "-q", "-D", branch)

    branch = "fix/release-history"
    repo.git("switch", "-q", "-c", branch, "main")
    fix_at = now - timedelta(minutes=40)
    repo.write(".factory/fixes/release-history.json", json.dumps({
        "kind": "fix", "branch": branch, "status": "merged",
        "why": "Keep release history available", "done_when": "The board keeps the saved history",
        "review": {"id": "saved-review", "status": "blocked", "findings": [
            {"priority": "P2", "title": "Keep the release history visible", "file": "history.py"}]},
        "steps": [{"step": "start", "at": (fix_at - timedelta(minutes=45)).isoformat()}]}))
    repo.write("src/release_history.py", "# Release history fixture\n")
    repo.git("add", "-A")
    _dated_git(repo, monkeypatch, fix_at - timedelta(seconds=1), "commit", "-q", "-m", "Save the fix")
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--squash", branch)
    _dated_git(repo, monkeypatch, fix_at, "commit", "-q", "-m", "Merge saved history fix")
    repo.git("branch", "-q", "-D", branch)
    _dated_git(repo, monkeypatch, tag_at, "tag", "-a", tag, "-m", tag)
    repo.git("push", "-q", "origin", "main", "--tags")
    return doc, tag


def board_facts(data, key):
    rows = {row["id"]: row for parent in data["items"] for row in (parent, *parent.get("children", []))}
    ids = [key, *(f"{key}/{tid}" for tid in ("SAVE", "SHOW", "SHARE")), "release-history"]
    chosen = {}
    for item in ids:
        row = rows.get(item)
        if row is not None:
            chosen[item] = {name: row.get(name) for name in
                            ("kind", "title", "stage", "status", "outcome", "released_in",
                             "plan_to_release_seconds", "merged_at", "total_seconds")}
            if item == "release-history":
                chosen[item]["findings"] = row.get("findings")
    return {"rows": chosen, "releases": data.get("releases"),
            "daily_start_to_merge": data.get("daily_start_to_merge")}


def assert_released_history(data, key, tag):
    facts = board_facts(data, key)
    story = facts["rows"][key]
    assert story["stage"] == "done"
    assert story["outcome"] == story["title"] + " for later."
    assert story["released_in"] == tag
    assert story["plan_to_release_seconds"] == 257400
    assert facts["daily_start_to_merge"]["median_seconds"] == 1500
    assert set(facts["rows"]) == {
        key, f"{key}/SAVE", f"{key}/SHOW", f"{key}/SHARE", "release-history"}
    assert facts["rows"]["release-history"]["findings"]["titles"] == [
        "Keep the release history visible"]
    assert facts["rows"]["release-history"]["total_seconds"] == 2700
    assert set(next(row for row in facts["releases"] if row["tag"] == tag)["items"]) == {
        key, f"{key}/SAVE", f"{key}/SHOW", f"{key}/SHARE", "release-history"}
    return facts


def assert_released_http(url, key, tag, approved_plan):
    facts = assert_released_history(snapshot(url), key, tag)
    expected = {key, *(f"{key}/{tid}" for tid in ("SAVE", "SHOW", "SHARE")), "release-history"}
    status, _, body = get(url, "/board.json?page=releases")
    assert status == 200
    releases = json.loads(body)["releases"]
    assert set(next(row for row in releases if row["tag"] == tag)["items"]) == expected
    status, _, body = get(url, "/board.json?page=item&id=release-history")
    assert status == 200
    assert json.loads(body)["item"]["findings"]["titles"] == ["Keep the release history visible"]
    status, _, plan = get(url, f"/plan/{key}")
    assert status == 200 and plan == approved_plan
    return facts


def test_91_released_plan_and_history_survive_a_fresh_offline_clone(
        client, gh, tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_NOW", "2026-11-20T12:00:00+00:00")
    doc, tag = released_story_and_fix(client, monkeypatch)
    approved_plan = subprocess.check_output(
        ["git", "show", f"{tag}:plans/SHOP.md"], cwd=client.path)
    assert approved_plan.decode("utf-8") == doc

    baseline_full, baseline_trimmed = capture_board(client, tmp_path)
    baseline = assert_released_history(baseline_full, "SHOP", tag)
    assert assert_released_history(baseline_trimmed, "SHOP", tag) == baseline

    fresh = clone(client, tmp_path)
    assert not (fresh.path / ".git/forge").exists()
    gh.respond(exit=1)
    offline_full, offline_trimmed = capture_board(fresh, tmp_path / "offline")
    assert assert_released_history(offline_full, "SHOP", tag) == baseline
    assert assert_released_history(offline_trimmed, "SHOP", tag) == baseline

    with live(fresh) as url:
        assert assert_released_http(url, "SHOP", tag, approved_plan) == baseline


def test_92_the_range_request_returns_a_complete_empty_report(client, monkeypatch):
    monkeypatch.setenv("FORGE_NOW", "2026-12-11T12:00:00+00:00")
    with live(client) as url:
        status, _, body = get(url, "/board.json?page=item-time&preset=custom&from=1900-01-01&to=1900-01-01")
    assert status == 200, body
    report = json.loads(body)
    assert report["from"] == report["to"] == "1900-01-01"
    assert report["total_seconds"] == 0
    assert report["seconds"] == {
        "own_tests": 0, "waiting_in_line": 0, "waiting_for_ci": 0, "reviewing": 0,
        "cold_read": 0, "building": 0, "waiting_for_answer": 0, "waiting_for_approval": 0,
        "waiting_for_merge": 0, "waiting_for_default_branch": 0, "waiting_for_dependency": 0,
        "between_steps": 0, "unmeasured": 0,
    }
    assert report["counts"] == {"story": 0, "task": 0, "fix": 0}
    assert report["items"] == []
    assert report["incomplete"] is False
    assert report["missing_elapsed_count"] == 0


def _range_history(client, tmp_path, states):
    pushed(clone(client, tmp_path), "Finish work", {
        **{f".factory/{path}.json": json.dumps(state) for path, state in states.items()},
        **{f"plans/{key}.md": DOC for key in ("PARENT", "OPEN") if f"stories/{key}/story" in states}})
    client.git("fetch", "-q", "origin")


def test_93_the_custom_range_selects_boundaries_and_groups_story_parts(client, gh, tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_NOW", "2026-12-30T12:00:00Z")

    def finished(start, end):
        return {"status": "merged", "finished": end, "steps": [{"step": "start", "at": start}]}

    _range_history(client, tmp_path, {
        "stories/PARENT/story": {"status": "done", "title": "Finished story", "finished": "2026-11-02T18:00:00Z"},
        "stories/PARENT/tasks/SAVE": {"status": "merged", "finished": "2026-10-31T16:00:00Z"},
        "stories/PARENT/tasks/SHOW": finished("2026-11-02T15:00:00Z", "2026-11-02T18:00:00Z"),
        "stories/OPEN/story": {"status": "approved", "title": "Open story"},
        "stories/OPEN/tasks/SAVE": finished("2026-11-02T19:00:00Z", "2026-11-02T20:00:00Z"),
        "fixes/first": finished("2026-10-31T23:00:00Z", "2026-11-01T00:00:00Z"),
        "fixes/last": finished("2026-11-02T22:59:59Z", "2026-11-02T23:59:59Z"),
        "fixes/parallel": finished("2026-11-02T22:59:59Z", "2026-11-02T23:59:59Z"),
        "fixes/before": {"finished": "2026-10-31T23:59:59Z"},
        "fixes/after": {"finished": "2026-11-03T00:00:00Z"},
    })
    events = [{"id": "run", "event": "run start", "kind": "worker", "at": "2026-10-31T15:00:00Z"},
              {"id": "end", "event": "run end", "kind": "worker", "run_id": "run", "at": "2026-10-31T16:00:00Z"}]
    published = "<!-- forge:begin -->\n<!-- forge:time-record " + json.dumps({"events": events}) + " -->\n<!-- forge:end -->"
    github(SimpleNamespace(repo=client, gh=gh), [
        {"number": 1, "state": "MERGED", "headRefName": "task/PARENT-SAVE",
         "mergedAt": "2026-10-31T16:00:00Z", "body": published}])
    with live(client) as url:
        status, _, body = get(url, "/board.json?page=item-time&preset=custom&from=2026-11-01&to=2026-11-02")
        assert status == 200, body
        report = json.loads(body)
        assert [row["id"] for row in report["items"]] == ["last", "parallel", "OPEN/SAVE", "PARENT", "first"]
        assert report["counts"] == {"story": 1, "task": 1, "fix": 3}
        assert report["total_seconds"] == 55 * 3600
        assert report["seconds"]["building"] == 3600
        assert report["seconds"]["unmeasured"] == 54 * 3600
        status, _, body = get(url, "/board.json?page=item&id=first")
        assert status == 200 and json.loads(body)["item"]["item_time"] == report["items"][-1]["item_time"]
        status, _, body = get(url, "/board.json?page=item-time&preset=custom&from=2026-10-31&to=2026-10-31")
        assert status == 200, body
        earlier = json.loads(body)
        assert [row["id"] for row in earlier["items"]] == ["before", "PARENT/SAVE"]
        assert earlier["missing_elapsed_count"] == 1 and earlier["total_seconds"] == 3600


@pytest.mark.parametrize("source", ["complete", "failed", "capped", "missing body"])
def test_94_incomplete_history_keeps_readable_rows(client, gh, tmp_path, monkeypatch, source):
    monkeypatch.setenv("FORGE_NOW", "2026-12-30T12:00:00Z")
    _range_history(client, tmp_path, {"fixes/old": {"finished": "2026-08-01T11:00:00Z"}})
    rows = [{"number": 1, "state": "MERGED", "headRefName": "fix/old", "mergedAt": "2026-08-01T11:00:00Z",
             "body": "" if source == "missing body" else "An older fix"}]
    if source == "capped":
        rows.extend({**rows[0], "number": n, "headRefName": f"other-{n}"} for n in range(2, 1001))
    github(SimpleNamespace(repo=client, gh=gh), rows)
    if source == "failed":
        gh.respond("pr", "list", "--state", "merged", exit=1)
    with live(client) as url:
        status, _, body = get(url, "/board.json?page=item-time&preset=this-release")
        assert status == 200, body
        report = json.loads(body)
        assert report["from"] == "2026-08-01"  # Without a tag, start at the earliest completion.
        assert report["incomplete"] == (source != "complete")
        assert [row["id"] for row in report["items"]] == ["old"]
        if source == "failed":
            status, _, body = get(url, "/board.json?page=item-time&preset=last-7-days")
            assert status == 200 and json.loads(body)["incomplete"] and not json.loads(body)["items"]


def test_1_the_board_answers_only_on_this_computer_and_only_with_its_token(client, tmp_path):
    pushed(clone(client, tmp_path), "Plan a basket", {"plans/SHOP.md": DOC})  # a plan the page can open
    client.git("fetch", "-q", "origin")
    with live(client) as url:
        address = urlsplit(url)
        assert address.hostname == "127.0.0.1"
        status, headers, page = get(url)
        assert status == 200 and f"app.js?{address.query}".encode() in page  # the shell loads its script with the token
        assert "default-src 'none'" in headers["Content-Security-Policy"]
        assert headers["Referrer-Policy"] == "no-referrer"
        status, _, plan = get(url, "/plan/SHOP")
        assert status == 200 and plan.decode("utf-8") == DOC
        for path in ("/", "/board.json", "/board.json?page=releases", "/app.js", "/tokens.css", "/events",
                     "/plan/SHOP", "/board.json?page=item-time&preset=last-7-days"):
            for token in (False, "not-this-run"):
                status, _, body = get(url, path, token)
                assert status == 403 and b"forge" not in body.lower(), (path, token, body)
        for query in ("", "&preset=weekly", "&preset=custom&from=2026-01-01",
                      "&preset=custom&to=2026-01-01", "&preset=custom&from=2026-02-29&to=2026-03-01",
                      "&preset=custom&from=20260101&to=2026-02-01",
                      "&preset=custom&from=2026-01-02&to=2026-01-01"):
            status, _, body = get(url, "/board.json?page=item-time" + query)
            assert status == 400 and json.loads(body)["error"], (query, body)
        # Another address of this computer is refused: the server listens on loopback only.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            try:
                probe.connect(("192.0.2.1", 9))  # no packet is sent; this only picks a route
                outside = probe.getsockname()[0]
            except OSError:
                outside = None
        if outside and not outside.startswith("127."):
            with pytest.raises(OSError):
                socket.create_connection((outside, address.port), timeout=5).close()


def test_97_time_presets_include_today_and_use_the_latest_release_on_main(client, gh, tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_NOW", "2026-12-10T00:15:00Z")
    _, tag = released_story_and_fix(client, monkeypatch)
    client.git("tag", "v10.0.0", "origin/main~4")  # An older version by ancestry, despite its name.
    gh.respond("api", "repos/{owner}/{repo}/releases", stdout=json.dumps([[
        {"tag_name": tag, "published_at": "2026-12-10T00:01:00Z"}]]))
    path = "/board.json?page=item-time&preset="
    with live(client) as url:
        for preset, first in (("last-7-days", "2026-12-04"), ("last-30-days", "2026-11-11"),
                              ("this-release", "2026-12-10")):
            status, _, body = get(url, path + preset)
            assert status == 200, body
            report = json.loads(body)
            assert (report["from"], report["to"]) == (first, "2026-12-10")
        assert not report["items"] and not report["incomplete"]

    fresh = clone(client, tmp_path)
    fresh.git("tag", "-d", tag)
    fresh.git("tag", "v9.0.0", "origin/main~4")  # The plan commit predates every completion.
    gh.respond(exit=1)
    with live(fresh) as url:
        status, _, body = get(url, path + "this-release")
        assert status == 200, body
        report = json.loads(body)
        assert report["from"] == "2026-12-07" and report["incomplete"]
        assert {row["id"] for row in report["items"]} == {"SHOP", "release-history"}


def test_2_the_board_rebuilds_only_what_changed(client, tmp_path):
    teammate = clone(client, tmp_path)
    alpha, _ = fix(client, "alpha"), fix(client, "beta")
    # After the nightly cutoff the board also reads the nightly run from GitHub.
    with live(client, FORGE_NOW="2026-12-11T04:00:00+00:00") as url:
        first = snapshot(url)
        assert {"alpha", "beta"} <= set(first["snapshot"]["rows_rebuilt"])
        # Nothing changed: the same snapshot, with no rebuild.
        again = snapshot(url)
        assert again == first
        # A test run's per-test results are not board input: writing them rebuilds nothing.
        (client.path / ".git/forge/test-results-alpha.txt").write_text("passed tests/test_a.py::test_a\n",
                                                                       encoding="utf-8")
        assert snapshot(url) == first
        # One item changed: only its row is derived again.
        commit(alpha, "alpha.txt")
        changed = snapshot(url)
        assert changed["snapshot"]["version"] == first["snapshot"]["version"] + 1
        assert changed["snapshot"]["rows_rebuilt"] == ["alpha"]
        # An unrelated merge on the default branch is new, but no item's own inputs changed.
        pushed(teammate, "An unrelated change lands", {"notes.txt": "unrelated\n"})
        client.git("fetch", "-q", "origin")
        merged = snapshot(url)
        assert merged["snapshot"]["version"] == changed["snapshot"]["version"] + 1
        assert merged["snapshot"]["rows_rebuilt"] == [], merged["snapshot"]
        # A change between two requests appears in the second.
        fix(client, "gamma")
        assert "gamma" in {row["id"] for row in snapshot(url)["items"]}
        # The untrimmed pages and an item's history come from the same server.
        status, _, item = get(url, "/board.json?page=item&id=gamma")
        assert status == 200 and json.loads(item)["item"]["id"] == "gamma"
        status, _, missing = get(url, "/board.json?page=item&id=nothing-here")
        assert status == 404 and json.loads(missing)["error"] == "No item by that name is on the board."


def test_3_the_events_stream_says_changed_after_a_commit(client):
    alpha = fix(client, "alpha")
    with live(client) as url:
        address = urlsplit(url)
        stream = http.client.HTTPConnection(address.hostname, address.port, timeout=60)
        stream.request("GET", f"/events?{address.query}")
        answer = stream.getresponse()
        assert answer.status == 200 and answer.headers["Content-Type"] == "text/event-stream"
        assert answer.readline() == b"retry: 10000\n"
        commit(alpha, "alpha.txt")
        lines = [answer.readline() for _ in range(3)]
        stream.close()
        assert lines[0] == b"\n" and lines[1] == b"event: changed\n" and lines[2].startswith(b"data: "), lines


def test_4_a_teammates_pushed_assignment_shows_after_the_next_fetch(client, tmp_path):
    """The teammate gives the story to a developer with the plan's Owner line, as `forge assign`
    writes it. After the server's own fetch the story and its parts show the owner, and an
    unrelated change later keeps them: the story's rows come from the cache with their owner."""
    teammate = clone(client, tmp_path)
    pushed(teammate, "Plan a basket", {"plans/SHOP.md": DOC, ".factory/stories/SHOP/story.json": json.dumps(
        {"doc": "plans/SHOP.md", "title": "Shoppers can save a basket", "status": "approved"})})
    client.git("fetch", "-q", "origin")
    elsewhere = fix(client, "elsewhere")

    def story(url):
        return next(row for row in snapshot(url)["items"] if row["id"] == "SHOP")

    # Periodic refresh now belongs to an open page, rather than an unattended server.
    with live(client, FORGE_BOARD_FETCH_WAIT="1") as url, open_page(url):
        assert story(url)["owner"] is None and not story(url)["children"]
        pushed(teammate, "Give the basket to page-dev", {"plans/SHOP.md": DOC.replace(
            "## Tasks\n", "## Tasks\n\nOwner: page-dev\n", 1)})
        deadline = time.monotonic() + 60
        while (shown := story(url))["owner"] != "page-dev" and time.monotonic() < deadline:
            time.sleep(0.5)  # waiting for the server's own fetch, which the test cannot trigger
        assert shown["owner"] == "page-dev", shown
        assert {part["owner"] for part in shown["children"]} == {"page-dev"}, shown["children"]
        commit(elsewhere, "elsewhere.txt")
        after = snapshot(url)
        assert "SHOP" not in after["snapshot"]["rows_rebuilt"]
        kept = next(row for row in after["items"] if row["id"] == "SHOP")
        assert kept["owner"] == "page-dev" and kept["children"] == shown["children"], kept


@pytest.mark.platform
def test_5_uncommitted_edits_in_a_worktree_show_on_the_next_request(client, tmp_path):
    """A worker edits an open story's plan and a fix's record without committing: the next
    request shows both, and only those items are derived again: an unedited fix keeps its row."""
    shop, alpha, _ = tmp_path / "shop", fix(client, "alpha"), fix(client, "beta")
    client.git("worktree", "add", "-q", "-b", "story/SHOP", str(shop))
    (shop / "plans").mkdir(exist_ok=True)
    (shop / "plans/SHOP.md").write_text(DOC, encoding="utf-8")
    (shop / ".factory/stories/SHOP").mkdir(parents=True)
    (shop / ".factory/stories/SHOP/story.json").write_text(json.dumps(
        {"doc": "plans/SHOP.md", "title": "Shoppers can save a basket", "status": "approved"}), encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=shop, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "Plan a basket"], cwd=shop, check=True, capture_output=True)
    with live(client) as url:
        first = snapshot(url)
        assert next(row for row in first["items"] if row["id"] == "SHOP")["owner"] is None
        assert "beta" in first["snapshot"]["rows_rebuilt"]
        (shop / "plans/SHOP.md").write_text(DOC.replace("## Tasks\n", "## Tasks\n\nOwner: page-dev\n", 1),
                                            encoding="utf-8")
        record = alpha / ".factory/fixes/alpha.json"
        record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "why": "Readers see the new title"}),
                          encoding="utf-8")
        edited = snapshot(url)
        rows = {row["id"]: row for row in edited["items"]}
        assert rows["SHOP"]["owner"] == "page-dev" and rows["alpha"]["title"] == "Readers see the new title", rows
        # The owner also brings the story's unstarted parts onto the board; the unedited fix stays.
        rebuilt = {row for row in edited["snapshot"]["rows_rebuilt"] if not row.startswith("SHOP/")}
        assert rebuilt == {"SHOP", "alpha"} and "beta" in rows, edited["snapshot"]


def test_6_a_restarted_board_shows_the_last_snapshot_at_once_and_rebuilds_warm(client):
    alpha, _ = fix(client, "alpha"), fix(client, "beta")
    with live(client) as url:
        snapshot(url)
        commit(alpha, "alpha.txt")
        last = snapshot(url)
    with live(client) as url:
        # Nothing moved while it was stopped: the saved snapshot, as it was, with no rebuild.
        assert snapshot(url) == last
        commit(alpha, "again.txt")
        changed = snapshot(url)
        assert changed["snapshot"]["version"] == last["snapshot"]["version"] + 1
        assert changed["snapshot"]["rows_rebuilt"] == ["alpha"], changed["snapshot"]


def test_7_a_slow_rebuild_never_holds_a_request(client):
    """Past the wait, a request gets the last snapshot marked as updating; the events stream says
    "changed" when the rebuild is done, and the next request has the change."""
    alpha = fix(client, "alpha")
    with live(client, FORGE_BOARD_REBUILD_WAIT="0") as url:
        first = snapshot(url)
        assert "updating" not in first["snapshot"]
        address = urlsplit(url)
        stream = http.client.HTTPConnection(address.hostname, address.port, timeout=60)
        stream.request("GET", f"/events?{address.query}")
        answer = stream.getresponse()
        assert answer.readline() == b"retry: 10000\n"
        commit(alpha, "alpha.txt")
        held = snapshot(url)
        assert held["snapshot"] == {**first["snapshot"], "updating": True}, held["snapshot"]
        lines = [answer.readline() for _ in range(3)]
        stream.close()
        assert lines[1] == b"event: changed\n", lines
        fresh = snapshot(url)
        assert fresh["snapshot"]["version"] == first["snapshot"]["version"] + 1
        assert fresh["snapshot"]["rows_rebuilt"] == ["alpha"] and "updating" not in fresh["snapshot"]


def test_8_board_requests_stay_fast(client):
    """Real requests, timed: an unchanged board answers under 100 ms, and a request after a
    one-item change answers within the half-second rebuild wait, under 1 s. Medians of a few
    requests keep a loaded test machine from deciding the result."""
    alpha = fix(client, "alpha")
    with live(client, FORGE_BOARD_REBUILD_WAIT="0.5") as url:
        snapshot(url)

        def timed():
            started = time.perf_counter()
            status, _, _ = get(url, "/board.json")
            assert status == 200
            return time.perf_counter() - started

        unchanged = statistics.median(timed() for _ in range(5))
        assert unchanged < 0.1, unchanged
        changed = []
        for n in range(3):
            commit(alpha, f"alpha-{n}.txt")
            changed.append(timed())
        assert statistics.median(changed) < 1.0, changed


def test_90_board_serves_every_script_and_style_file_of_its_page(client):
    # The page's files live in this folder; a change to one reruns the browser tests that share this server.
    folder = Path(__file__).resolve().parents[1] / "src" / "forge" / "board_app"
    with live(client) as url:
        for file in sorted(folder.glob("*.js")) + sorted(folder.glob("*.css")):
            status, _, body = get(url, "/" + file.name)
            assert status == 200 and body == file.read_bytes(), file.name
