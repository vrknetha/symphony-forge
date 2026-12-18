"""Queue recovery is visible through the command without creating a checkout."""

import json

from test_story import DOC, setup
from test_work_queue import _cleanup_response

STORY = "FORGE-ORPHAN-1"


def test_1_next_recovers_each_item_once(repo, gh):
    setup(repo, keys=("SHOP", "PLAN", "PEER"))
    repo.write("plans/SHOP.md", DOC)
    repo.write(".factory/stories/SHOP/story.json", '{"status":"approved","title":"Basket story"}')
    repo.write(".factory/fixes/landed.json", '{"status":"waiting for checks","branch":"fix/landed"}')
    repo.write(".factory/stories/SHOP/tasks/OLDER.json", '{"status":"merged","from_fix":"promoted"}')
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Approve the basket story and land a fix")
    repo.git("push", "-q", "origin", "main")
    repo.git("push", "-q", "origin", "main:refs/tags/forge-start/fix/landed")
    opened = []
    for name in ("checkout", "checkout-only", "local", "published", "pull-only", "fork-only", "start-only",
                 "ended", "dropped", "missing", "promoted", "conflict"):
        branch = f"fix/{name}"
        repo.git("switch", "-qc", branch, "main")
        if name != "missing":
            repo.write(f".factory/fixes/{name}.json", json.dumps(
                {"status": "dropped" if name == "dropped" else "started", "branch": branch}))
        repo.git("add", "-A")
        repo.git("commit", "--allow-empty", "-qm", f"Start {branch}")
        head = repo.git("rev-parse", "HEAD")
        if name == "conflict":
            repo.git("switch", "-q", "main")
            repo.git("switch", "-qc", "other-tip", "main")
            repo.git("commit", "--allow-empty", "-qm", "Other tip")
            head = repo.git("rev-parse", "HEAD")
        repo.git("switch", "-q", "main")
        if name in ("checkout", "checkout-only"):
            repo.git("worktree", "add", "-q", str(repo.path.parent / name), branch)
        if name in ("checkout", "published"):
            repo.git("push", "-q", "origin", branch)
        if name in ("checkout", "pull-only", "fork-only", "conflict"):
            opened.append({"headRefName": branch, "headRefOid": head,
                           "url": f"https://example.test/{name}", "isCrossRepository": name == "fork-only"})
        if name in ("checkout", "start-only", "ended", "dropped", "missing", "promoted"):
            repo.git("push", "-q", "origin", f"{head}:refs/tags/forge-start/{branch}")
        if name not in ("checkout", "checkout-only", "conflict", "local"):
            repo.git("branch", "-D", branch)
    repo.git("update-ref", "-d", "refs/remotes/origin/fix/published")

    repo.git("switch", "-qc", "task/SHOP-SAVE", "main")
    repo.write(".factory/stories/SHOP/tasks/SAVE.json", '{"status":"checks failed","branch":"task/SHOP-SAVE"}')
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Start saving baskets")
    opened.append({"headRefName": "task/SHOP-SAVE", "headRefOid": repo.git("rev-parse", "HEAD"),
                   "url": "https://example.test/save", "isCrossRepository": False})
    repo.git("switch", "-qc", "task/SHOP-OLD", "main")
    repo.write(".factory/stories/SHOP/tasks/OLD.json", '{"status":"started","branch":"task/SHOP-OLD"}')
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Keep the branch of a removed part")
    repo.git("switch", "-qc", "story/PEER", "main")
    repo.write("plans/PEER.md", DOC.replace("src/basket.py", "src/peer.py"))
    repo.write(".factory/stories/PEER/story.json", '{"status":"approved","title":"A teammate’s plan"}')
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Publish approval before the first part merges")
    repo.git("push", "-q", "origin", "story/PEER")
    repo.git("switch", "-qc", "story/PLAN", "main")
    repo.git("branch", "-D", "story/PEER")
    repo.write("plans/PLAN.md", DOC.replace("SHOP", "PLAN"))
    repo.write(".factory/stories/PLAN/story.json", '{"status":"planning","title":"An early plan"}')
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Start an early plan")
    repo.git("switch", "-q", "main")
    gh.respond("pr", "list", "--state", "open", stdout=json.dumps(opened))
    ended = {"headRefName": "fix/ended", "state": "MERGED", "isCrossRepository": False}
    exact = ("fix/ended", "fix/start-only", "fix/local", "fix/published", "fix/checkout-only")
    gh.respond("api", "graphql", "-F", "query=@-", stdout=json.dumps(_cleanup_response({}, ended, exact)))

    before = repo.git("worktree", "list", "--porcelain")
    result = repo.forge("next")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    for name in ("checkout", "checkout-only", "local", "published", "pull-only", "start-only", "conflict"):
        assert sum(line.startswith(f"The fix {name} ") for line in lines) == 1, result.stdout
    for name in ("ended", "dropped", "missing", "fork-only", "landed", "promoted"):
        assert f"The fix {name} " not in result.stdout
    assert sum(line.startswith("SHOP/SAVE ") for line in lines) == 1, result.stdout
    assert "An early plan waits for a checkout." in lines
    assert "The fix start-only waits for a checkout. Pick up the saved start record." in lines
    assert "Next: forge task start PLAN/" not in result.stdout
    assert "Next: forge task start PEER/SAVE" in result.stdout, result.stdout
    assert not any(line.startswith("SHOP/OLD ") for line in lines)
    assert "Next: forge work conflict" not in lines
    assert repo.git("worktree", "list", "--porcelain") == before

    repo.write(".git/forge/runner.json", json.dumps({"stopped": ["checkout-only"]}))
    queue = repo.forge("next", "--queue")
    assert queue.returncode == 0, queue.stderr
    for item in ("checkout", "checkout-only", "local", "published", "pull-only", "start-only",
                 "conflict", "SHOP/SAVE", "PLAN"):
        assert queue.stdout.count(f"[{item}]") == 1, queue.stdout
    assert "[PLAN/SAVE]" not in queue.stdout
    # Old contract: unassigned parts with no verifiable approver showed Can start now.
    # New contract: they show Waiting with the plain-English approver reason.
    assert ("[PEER/SAVE] · Waiting · Automatic start cannot verify the approver. "
            "Assign it to yourself with forge assign, or start it manually with forge task start."
            in queue.stdout), queue.stdout
    assert "[PEER]" not in queue.stdout
    assert "[SHOP/OLD]" not in queue.stdout
    assert "[checkout-only] · Held · You paused this work." in queue.stdout
    assert "[SHOP/SAVE] · Can start now · Fix the failed checks." in queue.stdout

    repo.git("worktree", "add", "-q", str(repo.path.parent / "planning"), "story/PLAN")
    picked_up = repo.forge("next")
    assert picked_up.returncode == 0, picked_up.stderr
    assert "Planning An early plan" in picked_up.stdout
    assert "Next: forge read PLAN" in picked_up.stdout
    checked_out = repo.forge("next", "--queue")
    assert checked_out.returncode == 0, checked_out.stderr
    assert "[PLAN]" not in checked_out.stdout
