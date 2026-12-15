"""Background runner land children send routine stops back to the builder.

Audit:
1. Protects Done-when item 2: inside a single-item runner land child with its per-run result
   request, failing branch checks, default-branch replay conflicts, empty/records-only branches,
   approved uncommitted builder edits, and repairable missing Tasks rows return to the builder
   and finish through normal close, while preserving out-of-scope edits, respecting exhausted
   repair limits, keeping removed Tasks rows stopped, and recording no owner conflict wait when
   the builder can repair the conflict.
2. Credible regressions: dropping runner-result gating, parking any of the five routine stops as
   an owner choice, recording an owner merge-conflict wait before builder repair, cleaning or
   committing out-of-scope edits, ignoring the repair limit, or inventing a removed Tasks row.
3. New; closest tests/test_runner_uses_land_outcomes.py::test_1_runner_uses_land_outcomes_with_different_command_output;
   proves the five background repair routes and their limits through real runner land children.
4. No production seam is needed: runs real `forge land <item>` with runner result env and
   existing GitHub/review/worker test stubs.
"""
import json
import re
from pathlib import Path

import pytest

from test_close import GREEN, STORY_DOC, approve_story, env  # noqa: F401 -- pytest fixture
from test_land import ITEM, RUNS, _agent, _fix, _queue, _runs, _workers, land  # noqa: F401 -- pytest fixture
from test_land_checks import LINK, RED, _failing
from test_stacked_fixes_count_only_their_own_changes import land_on_default

STORY = "FORGE-LANDOUTCOME-1"
pytestmark = pytest.mark.platform

WORKER_SCRIPT = '''if options.permission_mode != "plan" and not int(os.environ.get("STUB_CLAUDE_EXIT", "0")):
    import re, subprocess
    if match := re.search(r"run git merge ([0-9a-f]{7,64})", prompt):
        merge = subprocess.run(["git", "merge", "--no-edit", match[1]], capture_output=True, text=True,
                               stdin=subprocess.DEVNULL, timeout=60)
        if merge.returncode:
            for conflicted in subprocess.check_output(
                    ["git", "diff", "--name-only", "--diff-filter=U"], text=True,
                    stdin=subprocess.DEVNULL, timeout=60).splitlines():
                Path(conflicted).write_text("RESOLVED = True\\n", encoding="utf-8")
                subprocess.run(["git", "add", "--", conflicted], check=True, stdin=subprocess.DEVNULL, timeout=60)
            subprocess.run(["git", "commit", "-q", "--no-edit"], check=True, stdin=subprocess.DEVNULL, timeout=60)
    else:
        target = "src/app.py" if "src/app.py" in prompt else "app.py"
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = path.read_text(encoding="utf-8") if path.is_file() else ""
        if not existing or "repaired" not in existing:
            path.write_text((existing + "\\n" if existing else "") + "repaired = True\\n", encoding="utf-8")
        subprocess.run(["git", "add", "--", target], check=True, stdin=subprocess.DEVNULL, timeout=60)
        if subprocess.run(["git", "diff", "--cached", "--quiet", "--", target],
                          stdin=subprocess.DEVNULL, timeout=60).returncode:
            subprocess.run(["git", "commit", "-q", "-m",
                            "Builder repair\\n\\nProof list:\\n- 1: check: verified\\n- Done when: check: verified",
                            "--", target], check=True, stdin=subprocess.DEVNULL, timeout=60)
'''


def _install_scoped_worker(land):
    root = Path(__file__).resolve().parent
    stub = (root / "stubs" / "claude_agent_sdk.py").read_text("utf-8")
    module = land.repo.bin / "claude_agent_sdk" / "__init__.py"
    body = "".join("    " + line + "\n" for line in WORKER_SCRIPT.splitlines())
    module.write_text(stub.replace("    yield ResultMessage(session_id=session",
                                   body + "    yield ResultMessage(session_id=session"), "utf-8")


def _runner_land(land, item: str, tmp_path: Path, monkeypatch):
    result = tmp_path / f"{item.replace('/', '-')}.result"
    result.unlink(missing_ok=True)
    monkeypatch.setenv("FORGE_RUNNER", "1")
    monkeypatch.setenv("_FORGE_LAND_RESULT", json.dumps([str(result), item]))
    done = land.repo.forge("land", item)
    outcome = json.loads(result.read_text(encoding="utf-8")) if result.is_file() else None
    return done, outcome


def _start_task(land, tmp_path: Path, key: str = "SHOP", part: str = "T1",
                *, publish_plan: bool = False) -> tuple[str, Path]:
    doc = STORY_DOC.replace("`app.py`", "`src/app.py`")
    approve_story(land.repo, doc, key)
    if publish_plan:
        story_tree = Path(re.search(rf"^worktree (.+)\n[^\n]*\nbranch refs/heads/story/{key}$",
                                    land.repo.git("worktree", "list", "--porcelain"), re.M)[1])
        land.repo.git("merge", "-q", "--no-edit", f"story/{key}")
        land.repo.git("worktree", "remove", "--force", str(story_tree))
        land.repo.git("branch", "-D", f"story/{key}")
        land.repo.git("push", "-q", "origin", "--delete", f"story/{key}")
    land.repo.git("push", "-q", "origin", "main")
    item = f"{key}/{part}"
    started = land.repo.forge("task", "start", item)
    assert started.returncode == 0, started.stdout + started.stderr
    tree = tmp_path / f"repo-{key}-{part}"
    assert tree.is_dir()
    _install_scoped_worker(land)
    return item, tree


@pytest.mark.parametrize("case", [
    "failing_check",
    "replay_conflict",
    "empty_branch",
    "uncommitted_edits",
    "uncommitted_out_of_scope_only",
    "missing_row_repaired",
    "missing_row_removed",
    "repair_limit_exhausted",
])
def test_2_runner_land_child_routes_routine_stops_to_builder(case, land, tmp_path, monkeypatch):
    _install_scoped_worker(land)
    local_mode = case == "uncommitted_out_of_scope_only"
    settings = ('merge = "agent"\ntest_place = "local"\ntest = "true"\nfast_test = "true"\n'
                if local_mode else
                'merge = "agent"\ntest_place = "ci"\ntest = "true"\nfast_test = "true"\n')
    _agent(land, settings)
    item = ITEM
    tree = None
    out_of_scope = None

    if case == "failing_check":
        tree = _fix(land, "working", worked=True, changes={"app.py": "value = 1\n"})
        _queue(land, RUNS, *_runs(RED, GREEN))
        _failing(land, ("tests", LINK.format(9), 'File "app.py", line 1: AssertionError\n'))
    elif case == "replay_conflict":
        parent = "parent-fix"
        assert land.repo.forge("fix", "start", "Parent change", "--done", "Parent done",
                               "--slug", parent).returncode == 0
        parent_tree = tmp_path / f"repo-fix-{parent}"
        land.commit(parent_tree, "shared.txt", "PARENT = 1\n",
                    "Parent work\n\nProof list:\n- Done when: check: parent")
        land.repo.git("push", "-q", "-u", "origin", f"fix/{parent}", cwd=parent_tree)
        item = "stacked-child"
        assert land.repo.forge("fix", "start", "Child change", "--done", "Child done",
                               "--slug", item, "--parent", f"fix/{parent}", cwd=parent_tree).returncode == 0
        tree = tmp_path / f"repo-fix-{item}"
        land.commit(tree, "shared.txt", "CHILD = 2\n",
                    "Child work\n\nProof list:\n- Done when: check: child")
        land.repo.git("push", "-q", "-u", "origin", f"fix/{item}", cwd=tree)
        writer = tmp_path / "default-writer"
        land.repo.git("clone", "-q", str(tmp_path / "remote.git"), str(writer))
        land_on_default(land.repo, parent)
        land.commit(writer, "shared.txt", "MAIN = 3\n", "Main update")
        land.repo.git("push", "-q", "origin", "main", cwd=writer)
        land.repo.git("fetch", "-q", "origin")
        _queue(land, RUNS, *_runs(GREEN))
    elif case == "empty_branch":
        tree = _fix(land, "working", changes={
            ".factory/threads/fix/tidy-readme.json": '{"thread": "interrupted"}\n',
            "plans/spotted/tidy-readme.json": '{"items": []}\n',
        })
        (tree / "app.py").write_text("# unfinished approved work\n", encoding="utf-8")
        _queue(land, RUNS, *_runs(GREEN))
    elif case in {"uncommitted_edits", "uncommitted_out_of_scope_only"}:
        item, tree = _start_task(land, tmp_path)
        land.commit(tree, "src/app.py", "base = 1\n",
                    "Initial part commit\n\nProof list:\n- 1: check: initial")
        out_of_scope = tree / "notes" / "scratch.txt"
        out_of_scope.parent.mkdir(parents=True, exist_ok=True)
        out_of_scope.write_text("keep this unrelated note\n", encoding="utf-8")
        if case == "uncommitted_edits":
            (tree / "src" / "app.py").write_text("base = 2\n", encoding="utf-8")
        _queue(land, RUNS, *_runs(GREEN))
    elif case in {"missing_row_repaired", "missing_row_removed"}:
        item, tree = _start_task(land, tmp_path, publish_plan=True)
        land.commit(tree, "src/app.py", "base = 1\n",
                    "Initial part commit\n\nProof list:\n- 1: check: initial")
        doc = tree / "plans" / "SHOP.md"
        damaged = re.sub(r"(?m)^\| T1 \|.*\n", "", doc.read_text("utf-8"))
        land.commit(tree, "plans/SHOP.md", damaged, "Damage checkout Tasks row")
        out_of_scope = tree / "notes" / "scratch.txt"
        out_of_scope.parent.mkdir(parents=True, exist_ok=True)
        out_of_scope.write_text("keep this unrelated note\n", encoding="utf-8")
        if case == "missing_row_removed":
            land.commit(land.repo.path, "plans/SHOP.md", damaged, "Remove T1 row on main")
            land.repo.git("push", "-q", "origin", "main")
        _queue(land, RUNS, *_runs(GREEN))
    elif case == "repair_limit_exhausted":
        tree = _fix(land, "working", changes={
            ".factory/threads/fix/tidy-readme.json": '{"thread": "interrupted"}\n',
        })
        state_path = tree / f".factory/fixes/{ITEM}.json"
        state = json.loads(state_path.read_text("utf-8"))
        state["land"] = {"rounds": 1, "stop": None}
        land.commit(tree, f".factory/fixes/{ITEM}.json", json.dumps(state), "Exhaust repair round")
        _queue(land, RUNS, *_runs(GREEN))

    done, outcome = _runner_land(land, item, tmp_path, monkeypatch)
    output = done.stdout + done.stderr

    if case in {"failing_check", "replay_conflict", "empty_branch", "uncommitted_edits", "missing_row_repaired"}:
        assert done.returncode == 0, output
        assert outcome is not None and outcome[2:4] == ["merged", "verified"], (outcome, output)
        workers = _workers(land)
        assert len(workers) == 1, output
        brief = workers[0]["prompt"]
        if case == "failing_check":
            assert "Failing branch checks: tests" in brief, brief
        elif case == "replay_conflict":
            assert "run git merge " in brief, brief
            events_path = land.repo.path / ".git/forge/events.jsonl"
            events = [json.loads(line) for line in events_path.read_text("utf-8").splitlines() if line]
            assert not any(e.get("item") == item and e.get("event") == "owner wait start"
                           and e.get("reason") == "merge conflict" for e in events), events
        elif case == "uncommitted_edits":
            assert "src/app.py" in brief and "notes/scratch.txt" in brief, brief
        elif case == "missing_row_repaired":
            assert "plans/SHOP.md" in brief and "src/app.py" in brief, brief
            assert "| T1 |" in land.repo.git("show", "origin/main:plans/SHOP.md")
        if out_of_scope is not None:
            assert out_of_scope.is_file()
            if out_of_scope.name == "scratch.txt":
                assert out_of_scope.read_text("utf-8") == "keep this unrelated note\n"
                assert "notes/scratch.txt" not in land.repo.git("ls-tree", "-r", "--name-only", "origin/main")
    else:
        assert done.returncode != 0, output
        assert outcome is not None and outcome[2:4] == ["owner", "refusal"], (outcome, output)
        assert not _workers(land), output
        if case == "repair_limit_exhausted":
            assert "Stopped after one fix round" in output, output
        if out_of_scope is not None:
            assert out_of_scope.read_text("utf-8") == "keep this unrelated note\n"
