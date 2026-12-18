"""Normal work, read and plan runner commands pick up unfinished recovered work."""

import json
import os
import subprocess
import sys

import pytest

from test_close import CLEAN, GREEN
from test_story import DOC, claude_plan, hook, ready, setup
from test_work_queue import _cleanup_response

STORY = "FORGE-ORPHAN-1"


def _add_fix_branch(repo, name, *, edit=True, push=False, start_tag=False, drop_local=False):
    branch = f"fix/{name}"
    repo.git("switch", "-qc", branch, "main")
    state = {
        "kind": "fix", "status": "started", "branch": branch,
        "why": f"Recover {name}.", "done_when": f"{name} keeps its committed work.",
    }
    repo.write(f".factory/fixes/{name}.json", json.dumps(state))
    repo.git("add", "-A")
    repo.git("commit", "-qm", f"Start {branch}")
    if edit:
        repo.write(f"{name}.txt", f"original edit for {name}\n")
        repo.git("add", f"{name}.txt")
        repo.git("commit", "-qm",
                 f"Keep original edit for {name}\n\nProof list:\n- Done when: check: edit committed")
    head = repo.git("rev-parse", "HEAD")
    repo.git("switch", "-q", "main")
    if push:
        repo.git("push", "-q", "origin", branch)
    if start_tag:
        repo.git("push", "-q", "origin", f"{head}:refs/tags/forge-start/{branch}")
    if drop_local:
        repo.git("branch", "-D", branch)
    return branch, head


@pytest.mark.platform
def test_5_normal_commands_pick_up_recovered_work(repo, gh, claude_payload):
    setup(repo, keys=("SHOP", "PLAN", "READY", "RUN", "CONFLICT", "STALE"))
    repo.write("plans/SHOP.md", DOC)
    repo.write(".factory/stories/SHOP/story.json", json.dumps({"status": "approved", "title": "Basket story"}))
    repo.git("add", "plans/SHOP.md", ".factory/stories/SHOP/story.json")
    repo.git("commit", "-qm", "Approve SHOP for part pickup")
    repo.git("push", "-q", "origin", "main")

    # 1. Pick up a worktree-less local fix, remote-only single-branch fix, and story part through `forge land`.
    local_branch, local_head = _add_fix_branch(repo, "local-edit", edit=True)
    pull_branch, pull_head = _add_fix_branch(repo, "pull-only", edit=True, drop_local=True)
    start_branch, start_head = _add_fix_branch(repo, "start-only", edit=True, start_tag=True, drop_local=True)
    single_branch, single_head = _add_fix_branch(repo, "single-branch", edit=True, push=True, drop_local=True)
    repo.git("update-ref", "-d", f"refs/remotes/origin/{single_branch}")
    part_branch = "task/SHOP-SAVE"
    repo.git("switch", "-qc", part_branch, "main")
    repo.write(".factory/stories/SHOP/tasks/SAVE.json", json.dumps({"status": "started", "branch": part_branch}))
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Start SHOP/SAVE")
    repo.write("part-edit.txt", "original part edit\n")
    repo.git("add", "part-edit.txt")
    repo.git("commit", "-qm", "Keep original part edit\n\nProof list:\n- 1: check: part edit committed")
    part_head = repo.git("rev-parse", "HEAD")
    repo.git("switch", "-q", "main")
    conflict_branch, conflict_head = _add_fix_branch(repo, "conflict", edit=True)
    repo.git("switch", "-qc", "diverged-fix", "main")
    repo.write(".factory/fixes/conflict.json", json.dumps({"kind": "fix", "status": "started", "branch": conflict_branch}))
    repo.write("conflict.txt", "remote diverged\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Diverged remote tip")
    repo.git("push", "-q", "origin", f"HEAD:refs/heads/{conflict_branch}")
    repo.git("switch", "-q", "main")
    repo.git("branch", "-D", "diverged-fix")
    occupied_branch, _ = _add_fix_branch(repo, "occupied", edit=True)
    occupied_dir = repo.path.parent / f"{repo.path.name}-fix-occupied"
    occupied_dir.mkdir()
    (occupied_dir / "keep.txt").write_text("do not reset\n", encoding="utf-8")

    # Stub GitHub for close/land on local-edit, pull-only, and start-only.
    gh.respond("pr", "list", "--state", "open", stdout=json.dumps([
        {"headRefName": pull_branch, "headRefOid": pull_head, "url": "https://example.test/pull-only",
         "isCrossRepository": False},
    ]))
    gh.respond("pr", "list", "--head", local_branch, stdout="[]")
    gh.respond("pr", "list", "--head", pull_branch, stdout="[]")
    gh.respond("pr", "list", "--head", start_branch, stdout="[]")
    gh.respond("pr", "list", "--head", single_branch, stdout="[]")
    gh.respond("pr", "list", "--head", part_branch, stdout="[]")
    gh.respond("pr", "create", stdout="https://example.test/pr/1\n")
    gh.respond("pr", "edit", stdout="")
    gh.respond("api", "graphql", "-F", "query=@-",
               stdout=json.dumps(_cleanup_response({}, {"headRefName": ""}, (start_branch,))))
    gh.respond("api", "--paginate", "--jq", ".check_runs[]", stdout=GREEN)
    repo.bin.joinpath("autoreview-output.json").write_text(json.dumps(CLEAN), encoding="utf-8")

    # Refuse conflicting tips without creating a worktree or resetting the local branch.
    conflict_res = repo.forge("land", "conflict")
    assert conflict_res.returncode != 0
    assert "differ" in conflict_res.stderr
    assert not (repo.path.parent / f"{repo.path.name}-fix-conflict").exists()
    assert repo.git("rev-parse", conflict_branch) == conflict_head

    # Refuse an occupied path without resetting or modifying its contents.
    occupied_res = repo.forge("land", "occupied")
    assert occupied_res.returncode != 0
    assert str(occupied_dir) in occupied_res.stderr
    assert (occupied_dir / "keep.txt").read_text(encoding="utf-8") == "do not reset\n"

    # Pick up local-only, pull-only, and start-only fixes plus a story part via `forge land`, keeping original edits.
    for name, expected_head in (("local-edit", local_head), ("pull-only", pull_head), ("start-only", start_head)):
        landed = repo.forge("land", name)
        tree = repo.path.parent / f"{repo.path.name}-fix-{name}"
        assert tree.is_dir(), f"{name}: {landed.stderr}"
        assert (tree / f"{name}.txt").read_text(encoding="utf-8") == f"original edit for {name}\n"
        assert repo.git("merge-base", "--is-ancestor", expected_head, "HEAD", cwd=tree) == ""
    part_landed = repo.forge("land", "SHOP/SAVE")
    part_tree = repo.path.parent / f"{repo.path.name}-SHOP-SAVE"
    assert part_tree.is_dir(), part_landed.stderr
    assert (part_tree / "part-edit.txt").read_text(encoding="utf-8") == "original part edit\n"
    assert repo.git("merge-base", "--is-ancestor", part_head, "HEAD", cwd=part_tree) == ""

    # Recover a published remote-only branch in a single-branch clone even when its tracking ref is stale.
    repo.git("update-ref", f"refs/remotes/origin/{single_branch}", "main")
    repo.git("config", "remote.origin.fetch", "+refs/heads/main:refs/remotes/origin/main")
    try:
        single_landed = repo.forge("land", "single-branch")
        single_tree = repo.path.parent / f"{repo.path.name}-fix-single-branch"
        assert single_tree.is_dir(), single_landed.stderr
        assert (single_tree / "single-branch.txt").read_text(encoding="utf-8") == "original edit for single-branch\n"
        assert repo.git("merge-base", "--is-ancestor", single_head, "HEAD", cwd=single_tree) == ""
    finally:
        repo.git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")

    # Running `forge read SHOP` from a task checkout that inherited main's SHOP plan resolves `story/SHOP`.
    repo.git("switch", "-qc", "story/SHOP", "main")
    repo.write("plans/SHOP.md", DOC.replace("People can save", "People can always save"))
    repo.write(".factory/stories/SHOP/story.json",
               json.dumps({"title": "Basket story", "doc": "plans/SHOP.md", "status": "planning", "touches": 0}))
    repo.write("story-shop-edit.txt", "recovered shop story\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Edit SHOP on its own story branch")
    shop_head = repo.git("rev-parse", "HEAD")
    repo.git("switch", "-q", "main")
    read_shop = repo.forge("read", "SHOP", cwd=part_tree)
    shop_dir = repo.path.parent / f"{repo.path.name}-story-SHOP"
    assert read_shop.returncode == 0, read_shop.stderr
    assert shop_dir.is_dir()
    assert (shop_dir / "story-shop-edit.txt").read_text(encoding="utf-8") == "recovered shop story\n"
    assert repo.git("merge-base", "--is-ancestor", shop_head, "HEAD", cwd=shop_dir) == ""
    assert not (part_tree / "story-shop-edit.txt").exists()
    repo.git("worktree", "remove", str(shop_dir))
    repo.git("branch", "-D", "story/SHOP")

    # 2. Named `forge read` on a worktree-less local story branch reaches the ordinary approval gate.
    plan_doc = DOC.replace("SHOP", "PLAN") + "\n<!-- keep note -->\n".replace("<!-- keep note -->", "")
    repo.git("switch", "-qc", "story/PLAN", "main")
    repo.write("plans/PLAN.md", plan_doc)
    repo.write(".factory/stories/PLAN/story.json",
               json.dumps({"title": "Recovered basket story", "doc": "plans/PLAN.md", "status": "planning", "touches": 0}))
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Start PLAN locally")
    repo.write("plan-note.txt", "original plan commit\n")
    repo.git("add", "plan-note.txt")
    repo.git("commit", "-qm", "Add original note on PLAN branch")
    plan_head = repo.git("rev-parse", "HEAD")
    repo.git("switch", "-q", "main")

    # Approval hook must require a checkout before pickup.
    plan_above = plan_doc.split("## For the builders", 1)[0]
    before_pickup = hook(repo, claude_plan(claude_payload, plan_above))
    assert before_pickup.returncode != 0

    # Occupied path for a story is refused without touching the folder.
    plan_dir = repo.path.parent / f"{repo.path.name}-story-PLAN"
    plan_dir.mkdir()
    (plan_dir / "keep.txt").write_text("keep story path\n", encoding="utf-8")
    occ_story = repo.forge("read", "PLAN")
    assert occ_story.returncode != 0
    assert str(plan_dir) in occ_story.stderr
    assert (plan_dir / "keep.txt").read_text(encoding="utf-8") == "keep story path\n"
    (plan_dir / "keep.txt").unlink()
    plan_dir.rmdir()

    # Named `forge read PLAN` picks up `story/PLAN` without resetting it and runs the cold read.
    read_plan = repo.forge("read", "PLAN")
    assert read_plan.returncode == 0, read_plan.stderr
    assert plan_dir.is_dir()
    assert (plan_dir / "plan-note.txt").read_text(encoding="utf-8") == "original plan commit\n"
    assert repo.git("merge-base", "--is-ancestor", plan_head, "HEAD", cwd=plan_dir) == ""

    # After pickup and cold read, the same branch and plan reach the ordinary approval gate.
    next_out = repo.forge("next")
    assert next_out.returncode == 0, next_out.stderr
    assert "is waiting for approval" in next_out.stdout
    approved = hook(repo, claude_plan(claude_payload, plan_above))
    assert approved.returncode == 0, approved.stderr
    state = json.loads((plan_dir / ".factory/stories/PLAN/story.json").read_text(encoding="utf-8"))
    assert state["status"] == "approved"

    # Conflicting tips for a story are refused without creating a worktree or resetting the branch.
    repo.git("switch", "-qc", "story/CONFLICT", "main")
    repo.write("plans/CONFLICT.md", DOC.replace("SHOP", "CONFLICT"))
    repo.write(".factory/stories/CONFLICT/story.json",
               json.dumps({"title": "Conflicting story", "doc": "plans/CONFLICT.md", "status": "planning"}))
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Local CONFLICT story")
    conflict_story_head = repo.git("rev-parse", "HEAD")
    repo.git("switch", "-qc", "diverged-story", "main")
    repo.write("plans/CONFLICT.md", DOC.replace("SHOP", "CONFLICT") + "\n")
    repo.write(".factory/stories/CONFLICT/story.json",
               json.dumps({"title": "Remote CONFLICT story", "doc": "plans/CONFLICT.md", "status": "planning"}))
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Remote CONFLICT story")
    repo.git("push", "-q", "origin", "HEAD:refs/heads/story/CONFLICT")
    repo.git("switch", "-q", "main")
    repo.git("branch", "-D", "diverged-story")
    conflict_story = repo.forge("read", "CONFLICT")
    assert conflict_story.returncode != 0
    assert "differ" in conflict_story.stderr
    assert not (repo.path.parent / f"{repo.path.name}-story-CONFLICT").exists()
    assert repo.git("rev-parse", "story/CONFLICT") == conflict_story_head
    repo.git("branch", "-D", "story/CONFLICT")
    repo.git("push", "-q", "origin", ":story/CONFLICT")
    repo.git("update-ref", "-d", "refs/remotes/origin/story/CONFLICT")

    # 3. Retain an already-valid passing read at pickup through `forge read` and `planrun`,
    #    and prove approval requires a checkout even when the cold read has already passed.
    for key in ("READY", "RUN"):
        doc = DOC.replace("SHOP", key)
        tree = ready(repo, key, doc=doc)
        notes_before = (tree / "plans" / f"{key}.read.md").read_text(encoding="utf-8")
        repo.git("worktree", "remove", str(tree))
        assert not tree.exists()
        if key == "READY":
            ready_above = doc.split("## For the builders", 1)[0]
            without_checkout = hook(repo, claude_plan(claude_payload, ready_above))
            assert without_checkout.returncode != 0
            assert "matches no story doc waiting for approval" in without_checkout.stderr
            picked = repo.forge("read", key)
            assert picked.returncode == 0, picked.stderr
            assert "already passed" in picked.stdout
            assert tree.is_dir()
            assert (tree / "plans" / f"{key}.read.md").read_text(encoding="utf-8") == notes_before
            ok = hook(repo, claude_plan(claude_payload, ready_above))
            assert ok.returncode == 0, ok.stderr
            ready_state = json.loads((tree / ".factory/stories/READY/story.json").read_text(encoding="utf-8"))
            assert ready_state["status"] == "approved"
        else:
            lock_path = repo.path / ".git/forge" / f"plan-{key}.lock"
            with lock_path.open("a+b") as lock:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    busy = repo.forge("read", key)
                    assert busy.returncode != 0
                    assert "still checking the plan turn" in busy.stderr
                    assert not tree.exists()
                finally:
                    if os.name == "nt":
                        lock.seek(0)
                        msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(lock, fcntl.LOCK_UN)
            env = {**os.environ, "PATH": str(repo.bin) + os.pathsep + os.environ["PATH"], "FORGE_RUNNER": "1"}
            ran = subprocess.run(
                [sys.executable, "-c", "from forge.planrun import main; raise SystemExit(main())", key],
                cwd=repo.path, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60,
            )
            assert ran.returncode == 1, ran.stderr
            assert "The plan is ready for your approval." in ran.stdout
            assert tree.is_dir()
            assert (tree / "plans" / f"{key}.read.md").read_text(encoding="utf-8") == notes_before

    # 4. A stale supplied plan source from a closed PR must not recreate a finished story branch.
    repo.git("switch", "-qc", "story/STALE", "main")
    repo.write("plans/STALE.md", DOC.replace("SHOP", "STALE"))
    repo.write(".factory/stories/STALE/story.json",
               json.dumps({"title": "Closed planning PR", "doc": "plans/STALE.md", "status": "planning"}))
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Start STALE story")
    stale_head = repo.git("rev-parse", "HEAD")
    repo.git("push", "-q", "origin", f"{stale_head}:refs/tags/forge-start/story/STALE")
    repo.git("switch", "-q", "main")
    repo.git("branch", "-D", "story/STALE")
    closed_pr = {"headRefName": "story/STALE", "state": "CLOSED", "isCrossRepository": False}
    gh.respond("api", "graphql", "-F", "query=@-",
               stdout=json.dumps(_cleanup_response({}, closed_pr, ("story/STALE",))))
    env = {**os.environ, "PATH": str(repo.bin) + os.pathsep + os.environ["PATH"], "FORGE_RUNNER": "1"}
    stale_run = subprocess.run(
        [sys.executable, "-c", "from forge.planrun import main; raise SystemExit(main())", "STALE", stale_head],
        cwd=repo.path, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert stale_run.returncode == 3, stale_run.stderr
    assert not (repo.path.parent / f"{repo.path.name}-story-STALE").exists()
    assert not repo.git("branch", "--list", "story/STALE")
