"""Live board skips cross-repo lane rebuilds, no-op fetch version bumps, and unrelated story invalidations."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from test_board import DOC
from test_board_server import client, commit, fix, get, live, open_page, snapshot  # noqa: F401 -- pytest fixture

STORY = "FIX-BOARD-OPEN-SPEED"


def test_1_board_ignores_other_repo_lanes_and_noop_fetches_and_keeps_unrelated_stories_cached(
        client, tmp_path):
    # Audit: protects live HTTP board_server.Snapshots behavior for (a) cross-repo agent-runs.json
    # writes not triggering rebuilds while same-repo writes do, (b) no-op periodic fetches not
    # bumping snapshot.version or invalidating cached insights/cto/item-time views, and (c) adding
    # a new fix branch not rebuilding unrelated cached story rows. Closest existing test:
    # tests/test_board_server.py tests single-item commits and remote pushes, but never tests
    # cross-repo agent-runs.json isolation, no-op periodic fetch version stability, or story row
    # cache isolation when another fix branch is created.
    shop = tmp_path / "shop"
    client.git("worktree", "add", "-q", "-b", "story/SHOP", str(shop))
    (shop / "plans").mkdir(exist_ok=True)
    (shop / "plans/SHOP.md").write_text(DOC, encoding="utf-8")
    (shop / ".factory/stories/SHOP").mkdir(parents=True)
    (shop / ".factory/stories/SHOP/story.json").write_text(json.dumps(
        {"doc": "plans/SHOP.md", "title": "Shoppers can save a basket", "status": "approved"}), encoding="utf-8")
    client.git("add", "-A", cwd=shop)
    client.git("commit", "-qm", "Plan a basket", cwd=shop)
    alpha = fix(client, "alpha")

    queue_file = Path(os.environ["APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME"]) / "forge/agent-runs.json"
    queue_file.parent.mkdir(parents=True, exist_ok=True)
    queue_file.write_text("[]", encoding="utf-8")

    with live(client, FORGE_BOARD_FETCH_WAIT="0.4") as url:
        with open_page(url):
            first = snapshot(url)
            v1 = first["snapshot"]["version"]

            # Warm Insights, CTO, and item-time endpoints on v1.
            st_ins, _, ins_body = get(url, "/board.json?page=insights")
            st_cto, _, cto_body = get(url, "/board.json?page=cto&last=10")
            st_it, _, it_body = get(url, "/board.json?page=item-time&preset=last-7-days")
            assert (st_ins, st_cto, st_it) == (200, 200, 200), (ins_body, cto_body, it_body)

            # Wait past multiple periodic fetch cycles with no git/GitHub changes: version stays unchanged.
            time.sleep(1.2)
            after_fetch = snapshot(url)
            assert after_fetch["snapshot"]["version"] == v1

        # Another repo updating shared agent-runs.json must not trigger a rebuild here.
        other_repo = (tmp_path / "other-client-repo").resolve().as_posix()
        queue_file.write_text(json.dumps([{
            "id": "other-lane-1", "run_id": "other-run-1", "kind": "work",
            "item": "unrelated", "repo_root": other_repo, "checkout_root": other_repo,
            "process": {"pid": os.getpid()}, "forge": {"pid": os.getpid()},
            "started_at": "2026-10-10T10:00:00Z",
        }]), encoding="utf-8")
        after_other_lane = snapshot(url)
        assert after_other_lane["snapshot"]["version"] == v1

        # A same-repo entry in agent-runs.json DOES trigger a rebuild.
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
        assert "SHOP" not in after_own_lane["snapshot"]["rows_rebuilt"]

        # Clearing the lane settles alpha back to idle; creating beta must rebuild only beta.
        queue_file.write_text("[]", encoding="utf-8")
        settled = snapshot(url)
        assert settled["snapshot"]["version"] == v1 + 2

        # Creating a brand-new fix branch must not invalidate the cached SHOP story or alpha rows.
        beta = fix(client, "beta")
        commit(beta, "beta.txt")
        after_beta = snapshot(url)
        assert "beta" in after_beta["snapshot"]["rows_rebuilt"], after_beta["snapshot"]
        assert "SHOP" not in after_beta["snapshot"]["rows_rebuilt"]
        assert "alpha" not in after_beta["snapshot"]["rows_rebuilt"]

        # Insights, CTO, and item-time remain valid after version advance.
        assert get(url, "/board.json?page=insights")[0] == 200
        assert get(url, "/board.json?page=cto&last=10")[0] == 200
        assert get(url, "/board.json?page=item-time&preset=last-7-days")[0] == 200
