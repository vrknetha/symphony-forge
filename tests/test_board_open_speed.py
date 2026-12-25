"""Live board isolates cross-repo lanes, no-op fetches, thread files, and shared report snapshots."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from test_board import DOC
from test_board_server import client, commit, fix, get, live, open_page, snapshot  # noqa: F401 -- pytest fixture

STORY = "FIX-BOARD-OPEN-SPEED"
pytestmark = pytest.mark.platform


def _wait_for_fetch(repo_path: Path, before_ns: int, timeout: float = 15.0) -> int:
    """Wait until git fetch updates FETCH_HEAD's mtime, avoiding any fixed sleep."""
    fetch_head = repo_path / ".git" / "FETCH_HEAD"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if fetch_head.is_file():
            mtime_ns = fetch_head.stat().st_mtime_ns
            if mtime_ns > before_ns:
                return mtime_ns
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for periodic fetch to update {fetch_head}")


def test_1_board_open_speed_isolation_and_shared_reports(client, tmp_path):
    # Audit: protects through the real live HTTP `forge board` server: (1) O(N) per-owner row
    # caching across multi-task stories, (2) shared summary+history reuse across insights, cto,
    # and item-time, (3) Now publishing a title edit even after page=item populates the shared
    # row cache first, (4) thread .lock/.log watching for fixes named test-* and *-cache while
    # ignoring threads/*.json, and (5) cross-repo agent-runs.json isolation and no-op periodic
    # fetch stability verified via .git/FETCH_HEAD and board-snapshot.json mtime. Closest existing
    # test: tests/test_board_server.py does not cover these watcher, thread, or shared-report rules.
    shop = tmp_path / "shop"
    client.git("worktree", "add", "-q", "-b", "story/SHOP", str(shop))
    (shop / "plans").mkdir(exist_ok=True)
    (shop / "plans/SHOP.md").write_text(DOC, encoding="utf-8")
    (shop / ".factory/stories/SHOP").mkdir(parents=True)
    (shop / ".factory/stories/SHOP/story.json").write_text(json.dumps(
        {"doc": "plans/SHOP.md", "title": "Shoppers can save a basket", "status": "approved"}), encoding="utf-8")
    for tid in ("T1", "T2", "T3", "T4"):
        task_dir = shop / ".factory/stories/SHOP/tasks"
        task_dir.mkdir(parents=True, exist_ok=True)
        (task_dir / f"{tid}.json").write_text(json.dumps(
            {"kind": "task", "branch": f"task/SHOP-{tid}", "status": "working", "round": 1}), encoding="utf-8")
    client.git("add", "-A", cwd=shop)
    client.git("commit", "-qm", "Plan a basket with four tasks", cwd=shop)
    alpha = fix(client, "alpha")
    test_named = fix(client, "test-checkout")
    cache_named = fix(client, "refresh-cache")

    queue_file = Path(os.environ["APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME"]) / "forge/agent-runs.json"
    queue_file.parent.mkdir(parents=True, exist_ok=True)
    queue_file.write_text("[]", encoding="utf-8")
    saved_snapshot = client.path / ".git/forge/board-snapshot.json"
    fetch_head = client.path / ".git/FETCH_HEAD"
    before_fetch_ns = fetch_head.stat().st_mtime_ns if fetch_head.is_file() else 0

    with live(client, FORGE_BOARD_FETCH_WAIT="0.3") as url:
        with open_page(url):
            first = snapshot(url)
            v1 = first["snapshot"]["version"]
            saved_mtime_v1 = saved_snapshot.stat().st_mtime_ns

            st_ins, _, ins_body = get(url, "/board.json?page=insights")
            st_cto, _, cto_body = get(url, "/board.json?page=cto&last=10")
            st_it, _, it_body = get(url, "/board.json?page=item-time&preset=last-7-days")
            assert (st_ins, st_cto, st_it) == (200, 200, 200), (ins_body, cto_body, it_body)
            assert json.loads(ins_body)["items"]
            assert isinstance(json.loads(cto_body)["items_analyzed"], int)
            assert "items" in json.loads(it_body)

            _wait_for_fetch(client.path, before_fetch_ns)
            after_fetch = snapshot(url)
            assert after_fetch["snapshot"]["version"] == v1
            assert saved_snapshot.stat().st_mtime_ns == saved_mtime_v1

        # Unrelated repo entries in agent-runs.json and threads/*.json metadata must not rebuild.
        other_repo = (tmp_path / "other-client-repo").resolve().as_posix()
        queue_file.write_text(json.dumps([{
            "id": "other-lane-1", "run_id": "other-run-1", "kind": "work",
            "item": "unrelated", "repo_root": other_repo, "checkout_root": other_repo,
            "process": {"pid": os.getpid()}, "forge": {"pid": os.getpid()},
            "started_at": "2026-10-10T10:00:00Z",
        }]), encoding="utf-8")
        thread_meta = client.path / ".git/forge/threads/fix/alpha.json"
        thread_meta.parent.mkdir(parents=True, exist_ok=True)
        thread_meta.write_text('{"thread_id": "thr-1"}\n', encoding="utf-8")
        assert snapshot(url)["snapshot"]["version"] == v1
        assert saved_snapshot.stat().st_mtime_ns == saved_mtime_v1

        # A same-repo entry in agent-runs.json DOES trigger a rebuild for alpha only.
        own_repo = client.path.resolve().as_posix()
        queue_file.write_text(json.dumps([{
            "id": "own-lane-1", "run_id": "own-run-1", "kind": "work",
            "item": "alpha", "repo_root": own_repo, "checkout_root": alpha.resolve().as_posix(),
            "process": {"pid": os.getpid()}, "forge": {"pid": os.getpid()},
            "started_at": "2026-10-10T10:00:00Z",
        }]), encoding="utf-8")
        after_own_lane = snapshot(url)
        assert after_own_lane["snapshot"]["version"] == v1 + 1
        assert "alpha" in after_own_lane["snapshot"]["rows_rebuilt"]
        assert not any(name.startswith("SHOP") for name in after_own_lane["snapshot"]["rows_rebuilt"])

        queue_file.write_text("[]", encoding="utf-8")
        v_settled = snapshot(url)["snapshot"]["version"]

        # Fixes named test-* and *-cache still refresh when their thread .lock/.log changes.
        for slug in ("test-checkout", "refresh-cache"):
            lock_path = client.path / f".git/forge/threads/fix/{slug}.lock"
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            lock_path.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
            refreshed = snapshot(url)
            assert slug in refreshed["snapshot"]["rows_rebuilt"], (slug, refreshed["snapshot"])
            assert not any(name.startswith("SHOP") for name in refreshed["snapshot"]["rows_rebuilt"])
            lock_path.unlink()
        v_after_locks = snapshot(url)["snapshot"]["version"]
        assert v_after_locks > v_settled

        # Editing alpha's title and querying page=item first (populating the shared row cache)
        # must still publish the updated title on Now.
        alpha_record = alpha / ".factory/fixes/alpha.json"
        alpha_record.write_text(json.dumps(
            {**json.loads(alpha_record.read_text("utf-8")), "why": "Updated alpha title"}), encoding="utf-8")
        st_item, _, item_body = get(url, "/board.json?page=item&id=alpha")
        assert st_item == 200 and json.loads(item_body)["item"]["title"] == "Updated alpha title"
        after_edit = snapshot(url)
        alpha_row = next(row for row in after_edit["items"] if row["id"] == "alpha")
        assert alpha_row["title"] == "Updated alpha title"
        assert after_edit["snapshot"]["version"] == v_after_locks + 1

        # Creating a brand-new fix branch must not invalidate SHOP, its four tasks, or existing fixes.
        beta = fix(client, "beta")
        commit(beta, "beta.txt")
        after_beta = snapshot(url)
        assert "beta" in after_beta["snapshot"]["rows_rebuilt"], after_beta["snapshot"]
        assert not any(name.startswith("SHOP") for name in after_beta["snapshot"]["rows_rebuilt"])
        assert "alpha" not in after_beta["snapshot"]["rows_rebuilt"]
        assert test_named.is_dir() and cache_named.is_dir()

        # A watched file change under .git/forge (such as live-refresh-probe) must push an SSE
        # `changed` event to an already-connected browser without requiring a /board.json poll first.
        expected_version = after_beta["snapshot"]["version"] + 1
        with open_page(url) as stream:
            assert stream.readline() == b"retry: 10000\n"
            assert stream.readline() == b"\n"
            probe = client.path / ".git/forge/live-refresh-probe"
            probe.parent.mkdir(parents=True, exist_ok=True)
            probe.write_text("refresh-1\n", encoding="utf-8")
            seen_event = []
            while True:
                line = stream.readline().decode("utf-8")
                if not line:
                    break
                if line == "event: changed\n":
                    data_line = stream.readline().decode("utf-8")
                    seen_event.append((line.strip(), data_line.strip()))
                    break
            assert seen_event == [("event: changed", f"data: {expected_version}")], seen_event

        # Insights, CTO, and item-time refresh cleanly after the version advance.
        assert get(url, "/board.json?page=insights")[0] == 200
        assert get(url, "/board.json?page=cto&last=10")[0] == 200
        assert get(url, "/board.json?page=item-time&preset=last-7-days")[0] == 200
