"""Command contracts shared with the mod: board, next step, and actionable occurrences.

The old HTML/text tests do not exercise JSON, expiry across processes, or GitHub event ids.
Only GitHub is faked; commands read real repositories and their owned state fixtures.
Owns src/forge/board.py and src/forge/nextstep.py's machine output contract.
"""
import copy
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from test_story import setup, worktree
from test_task import DOC, story
from conftest import ROOT
from test_close import GREEN, STORY_DOC, env  # noqa: F401
from test_last_task_records_story_outcome import github_merge
from test_upgrade_command import Upgrade

pytestmark = pytest.mark.platform

STORY = "FORGE-MOD-1"
FIXTURE = Path(__file__).parent / "fixtures" / "board.json"


def _board_consumes_current_round_times_from_real_runs(env, tests):
    from test_run_records import configure
    repo = configure(env)
    item, folder = env.start_fix(changes={"README.md": "Hello\n"} if tests == "skipped" else None)
    for number in (1, 2):
        if number == 2:
            second_start = datetime.now().astimezone()
        worked = repo.forge("work", item)
        assert worked.returncode == 0, worked.stderr
    if tests == "failed":
        config = folder / "forge.toml"
        env.commit(folder, "forge.toml", config.read_text("utf-8").replace(
            "print(123)", "raise SystemExit(1)"))
        Upgrade(env, env.tmp).on_main("forge.toml", config.read_text("utf-8"))
    closed = env.close(item)
    assert (closed.returncode == 0) == (tests != "failed"), closed.stderr
    row = next(r for r in view(repo, "board")["items"] if r["id"] == item)
    assert row["round"] == 2
    stages = {s["name"]: s for s in row["stages"]}
    assert stages["Build"]["status"] == "pass"
    assert datetime.fromisoformat(stages["Build"]["started_at"]) >= second_start.replace(microsecond=0)
    assert stages["Tests"]["status"] == {"passed": "pass", "failed": "fail", "skipped": "skipped"}[tests]
    for stage in (stages["Build"], stages["Tests"]):
        assert stage["seconds"] >= 0
        assert datetime.fromisoformat(stage["ended_at"]) >= datetime.fromisoformat(stage["started_at"])
    assert row["total_seconds"] > stages["Build"]["seconds"]


def _board_shows_recorded_live_agent_metadata(env, kind):
    env.repo.enable_claude_sdk()
    from test_run_records import configure
    from test_story import new_story, DOC
    repo = env.repo
    if kind == "worker":
        configure(env)
        item, _ = env.start_fix()
        command, model = "work", "sonnet"
    else:
        setup(repo)
        folder = new_story(repo, "SHOP")
        (folder / "plans/SHOP.md").write_text(DOC, "utf-8")
        item, command, model = "SHOP", "read", "opus"
    marker = '    yield AssistantMessage([TextBlock("SDK worker output")], options.model)'
    # Only the external agent waits; the real launcher has already recorded its start.
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.settimeout(30)
    stub = repo.bin / "claude_agent_sdk/__init__.py"
    source = stub.read_text("utf-8")
    wait = ('import socket\n'
            f'with socket.create_connection({listener.getsockname()!r}, timeout=30) as gate:\n    gate.recv(1)\n')
    wait = "".join("    " + line + "\n" for line in wait.splitlines())
    stub.write_text(source.replace(marker, wait + marker), "utf-8")
    process = subprocess.Popen([sys.executable, str(repo.bin / "forge"), command, item],
        cwd=repo.path, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        connection, _ = listener.accept()
        row = next(r for r in view(repo, "board")["items"] if r["id"] == item)
        assert row["worker"]["kind"] == ("build" if kind == "worker" else "read")
        assert row["worker"]["model"] == model
        datetime.fromisoformat(row["worker"]["started_at"])
        if kind == "worker":
            stage = row["stages"][0]
            assert stage["status"] == "running"
            assert stage["started_at"] == row["worker"]["started_at"]
            assert stage["ended_at"] is None
    finally:
        if "connection" in locals():
            connection.sendall(b"1")
            connection.close()
        listener.close()
        try:
            output, error = process.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise
    assert process.returncode == 0, output + error
    assert next(r for r in view(repo, "board")["items"] if r["id"] == item)["worker"] is None


def _board_exposes_produced_questions_reviews_run_ends_and_readiness(env, priority):
    env.repo.enable_claude_sdk()
    from test_run_records import configure, records
    from test_close import blocked, finding, report, CLEAN
    repo = configure(env)
    config = re.sub(r"(?m)^task_review_rounds\s*=.*(?:\r?\n|$)", "",
                    (repo.path / "forge.toml").read_text("utf-8"))
    env.commit(repo.path, "forge.toml", "task_review_rounds = 1\n" + config)
    repo.git("push", "-q", "origin", "main")
    item, folder = env.start_fix()
    stub = repo.bin / "claude_agent_sdk/__init__.py"
    source = stub.read_text("utf-8")
    question = "Question: May I reuse the parser?"
    stub.write_text(source.replace('"stub claude: built it\\n"', repr(question)), "utf-8")
    assert repo.forge("work", item).returncode == 0
    events = records(repo, "events.jsonl")
    row = next(r for r in view(repo, "board")["items"] if r["id"] == item)
    occurrences = {o["id"]: o for o in row["occurrences"]}
    asked = next(e for e in events if e["event"] == "worker question")
    assert occurrences[asked["id"]]["title"] == question
    ends = [e for e in events if e["event"] == "run end"]
    assert ends and all(e["id"] in occurrences for e in ends)
    stub.write_text(source, "utf-8")
    assert repo.forge("work", item, "--note", "Yes").returncode == 0
    problem = finding(priority, "Not done: Parser keeps input" if priority == "P1" else "Parser drops input")
    env.reviews(blocked(problem) if priority == "P1" else {"exit": 0, "report": report(problem)})
    # A finding has a review occurrence until the owner accepts it.
    closed = env.close(item)
    if priority == "P1":
        assert closed.returncode == 1, closed.stdout + closed.stderr
        env.commit(folder, "app.py", "print('parser repair in progress')\n")
        closed = env.close(item)
    row = next(r for r in view(repo, "board")["items"] if r["id"] == item)
    result = [e for e in records(repo, "events.jsonl") if e["event"] == "review result"][-1]
    assert result["id"] in {o["id"] for o in row["occurrences"]}
    previous_review = result["id"]
    assert row["findings"]["count"] == 1
    if priority == "P1":
        assert closed.returncode == 1 and "reached the round limit" in closed.stderr
        closed = env.close(item, "--resolve", "accept", "--reason", "Keep this parser for now")
        assert closed.returncode == 0, closed.stdout + closed.stderr
        closed = env.close(item)
        row = next(r for r in view(repo, "board")["items"] if r["id"] == item)
        # Acceptance clears the finding and exposes readiness for the same review.
        assert row["findings"]["count"] == 0
        assert result["id"] not in {o["id"] for o in row["occurrences"]}
        ready = next(o for o in row["occurrences"] if o["kind"] == "ready_to_merge")
        assert ready["id"] == result["id"] + ":" + repo.git("rev-parse", "HEAD", cwd=folder)
        previous_review = ready["id"]
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert row["stage"] == "ready"
    assert asked["id"] not in {o["id"] for o in row["occurrences"]}
    env.commit(folder, "app.py", "print('repaired')\n")
    env.reviews(CLEAN)
    assert env.close(item).returncode == 0
    env.gh.respond("pr", "list", "--state", "open", stdout=json.dumps([{
        "headRefName": f"fix/{item}", "url": "https://github.com/acme/shop/pull/7"}]))
    row = next(r for r in view(repo, "board")["items"] if r["id"] == item)
    result = [e for e in records(repo, "events.jsonl") if e["event"] == "review result"][-1]
    ready = next(o for o in row["occurrences"] if o["kind"] == "ready_to_merge")
    assert previous_review not in {o["id"] for o in row["occurrences"]}
    assert ready["id"] == result["id"] + ":" + repo.git("rev-parse", "HEAD", cwd=folder)
    # Successful close under human ownership advertises readiness with no runnable merge.
    step, text = plain_next(repo)
    assert step is None or not step.startswith("forge merge")
    assert "ready to merge" in text


def _next_rejects_the_first_placeholder_before_a_later_runnable_step(repo, gh):
    from test_task import DOC
    setup(repo, keys=("BOARD",))
    doc = "\n".join(line for line in DOC.splitlines()
                    if not line.startswith("| ") or line.startswith("| PAGE |") or line.startswith("| ID |"))
    story(repo, doc=doc, approved=doc)
    repo.git("merge", "-q", "--ff-only", "story/BOARD")
    repo.git("push", "-q", "origin", "main")
    started = repo.forge("task", "start", "BOARD/PAGE")
    assert started.returncode == 0, started.stderr
    folder = worktree(repo, "task/BOARD-PAGE")
    # A human's historical merge lacks the outcome trailer now written by forge merge.
    repo.git("merge", "-q", "--squash", "task/BOARD-PAGE")
    repo.git("commit", "--allow-empty", "-qm", "Merge the board task without an outcome")
    repo.git("push", "-q", "origin", "main")
    repo.git("worktree", "remove", str(folder))
    made = repo.forge("fix", "start", "Polish the guide", "--done", "Reads clearly", "--slug", "polish")
    assert made.returncode == 0, made.stderr
    github(gh, [])
    plain = repo.forge("next")
    assert plain.returncode == 0, plain.stderr
    steps = [line for line in plain.stdout.splitlines() if line.startswith("Next: ")]
    # Outcome advice now refreshes remote merges before the command reads them.
    assert steps[0] == 'Next: git fetch origin, then forge story done BOARD "<outcome sentence>"'
    assert "Next: forge land polish" in steps[1:]
    assert "record its outcome" in plain.stdout
    rows = {r["id"]: r for r in view(repo, "board")["items"]}
    assert rows["BOARD"]["next"]["command"] is None
    assert "record its outcome" in rows["BOARD"]["next"]["line"]
    assert rows["polish"]["next"]["command"] == "forge land polish"


def view(repo, command, cwd=None):
    result = repo.forge(command, "--json", cwd=cwd)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def plain_next(repo, cwd=None):
    """The plain `forge next` text and its first "Next: " command, or None when that step is not one forge command."""
    shown = repo.forge("next", cwd=cwd)
    assert shown.returncode == 0, shown.stderr
    step = next((line[6:].split("  # ")[0] for line in shown.stdout.splitlines() if line.startswith("Next: ")), None)
    runnable = step and step.startswith("forge ") and not re.search(r" then | or |[<>;&|$`]", step)
    return step if runnable else None, shown.stdout


def snapshot(board):
    # Repository state remains identical across worktrees/cache reads. OS measurements
    # now refresh on every call; their transport contract belongs to test_lanes_view.
    # Idle elapsed also ticks between calls; its exact value is owned by the board idle test.
    result = json.loads(json.dumps({key: value for key, value in board.items() if key != "machine"}))
    for parent in result["items"]:
        for row in [parent, *parent["children"]]:
            row.pop("idle_seconds", None)
    return result


def state(path, **values):
    data = json.loads(path.read_text("utf-8"))
    path.write_text(json.dumps({**data, **values}), encoding="utf-8")


def pull(number, branch, conclusion="SUCCESS", completed="2026-10-04T10:00:00Z"):
    check = {**json.loads(FIXTURE.read_text("utf-8"))["github"]["check_run"],
             "status": "IN_PROGRESS" if conclusion is None else "COMPLETED",
             "conclusion": conclusion, "completedAt": completed}
    return {"number": number, "headRefName": branch, "headRefOid": "abc123",
            "title": "Improve the page", "url": f"https://github.com/a/b/pull/{number}",
            "isDraft": False, "commits": {"nodes": [{"commit": {"statusCheckRollup": {
                "contexts": {"nodes": [check],
                             "pageInfo": {"hasNextPage": False}}}}}]}}


def github(gh, prs):
    # GraphQL returns the queried commit identity; explicit older check commits
    # remain intact for stale-evidence cases.
    prs = [copy.deepcopy(pr) for pr in prs]
    for pr in prs:
        for node in pr.get("commits", {}).get("nodes", []):
            node["commit"].setdefault("oid", pr.get("headRefOid"))
    gh.respond("api", "graphql", stdout=json.dumps(
        {"data": {"repository": {"pullRequests": {"nodes": prs}}}}))


@pytest.mark.parametrize("context", [None, "commit status", "check start", "live worker", "live read"])
def test_1_board_shows_stories_workers_checks_and_findings(repo, gh, request, context, monkeypatch):
    if context in ("live worker", "live read"):
        _board_shows_recorded_live_agent_metadata(request.getfixturevalue("env"), context.split()[1])
        return
    if context is not None:
        _successful_checks_do_not_replace_close_receipts(repo, gh, context)
        return
    # Elapsed totals are live now; compare repository snapshots at the same instant.
    checked_at = datetime.now(timezone.utc).isoformat()
    monkeypatch.setenv("FORGE_NOW", checked_at)
    setup(repo)
    repo.write("forge.toml", (repo.path / "forge.toml").read_text() +
               'models.build = { model = "gpt-6.1-sol", effort = "medium" }\n'
               'models.fix = { model = "gpt-6-luna", effort = "high" }\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "--allow-empty", "-qm", "Choose build model")
    story(repo)
    repo.git("worktree", "add", str(repo.path.parent / "repo-BOARD"), "story/BOARD")
    assert plain_next(repo)[0] == "forge task start BOARD/PAGE"
    assert repo.forge("task", "start", "BOARD/PAGE").returncode == 0
    folder = worktree(repo, "task/BOARD-PAGE")
    assert plain_next(repo)[0] == "forge land BOARD/PAGE"
    made = repo.forge("fix", "start", "Polish the guide", "--done", "The guide reads clearly", "--slug", "polish")
    assert made.returncode == 0, made.stderr
    file = folder / ".factory/stories/BOARD/tasks/PAGE.json"
    state(file, status="working", worker="codex", review={"findings": [
        {"priority": "P1", "title": "Missing empty state"},
        {"priority": "P2", "title": "Improve copy"}], "dismissals": [{"finding": 2}]})
    # A real living process holds this worker's lock; no model is asked to build the fixture.
    if os.name != "nt":
        identity = subprocess.run(["ps", "-ww", "-o", "lstart=,command=", "-p", str(os.getpid())],
                                  capture_output=True, text=True, check=True).stdout.split(None, 5)
        lock = repo.write(".git/forge/threads/task/BOARD/PAGE.lock", json.dumps(
            {"pid": os.getpid(), "started": " ".join(identity[:5]), "command": identity[5].strip()}))
    prs = [pull(1, "task/BOARD-PAGE"), pull(2, "fix/polish")]
    for pr in prs:
        pr["headRefOid"] = repo.git("rev-parse", pr["headRefName"])
    github(gh, prs)
    result = view(repo, "board")
    assert result["version"] == repo.forge("--version").stdout.strip().split()[-1].lstrip("v")
    assert result["repo_root"] == str(repo.path.resolve())
    rows = {r["id"]: r for r in result["items"]}
    # Roadmap-only stories show a status too.
    assert set(rows) == {"BOARD", "SHOP", "polish"}
    assert rows["SHOP"]["stage"] == "needs a spec"
    assert rows["SHOP"]["status"] == "Not started yet"
    assert rows["polish"]["title"] == "Polish the guide"
    assert rows["polish"]["kind"] == "fix"
    # The pane also receives when GitHub checks were fetched, not the view time.
    assert rows["polish"]["pr"] == {"number": 2, "url": "https://github.com/a/b/pull/2",
                                   "checks": "pass", "failures": [], "checked_at": checked_at}
    item = rows["BOARD"]
    assert item["title"] == "Board shows each story in plain English"
    assert item["approval"] is None
    child = item["children"][0]
    assert child["title"] == "The page"
    assert child["stage"] == "working"
    assert child["pr"] == {"number": 1, "url": "https://github.com/a/b/pull/1",
                           "checks": "pass", "failures": [], "checked_at": checked_at}
    assert child["findings"] == {"count": 1, "titles": ["Missing empty state"],
                                 "items": [{"title": "Missing empty state", "priority": "P1"}],
                                 "dismissed": 1}
    if os.name != "nt":
        assert child["worker"] == {"kind": "build", "model": "gpt-6.1-sol", "started_at": None,
                                   "elapsed": None}
    assert child["round"] is None
    assert all(s["started_at"] is None for s in child["stages"])
    assert snapshot(view(repo, "board", folder)) == snapshot(result)  # common repo root/cache
    if os.name != "nt":
        # The model follows the actual round kind recorded by the Codex command boundary.
        repo.write(".git/forge/threads/task/BOARD/PAGE.log", json.dumps(
            {"kind": "Fix", "conversation": "worker", "turn": "second-round"}) + "\n")
        assert next(r for r in view(repo, "board")["items"] if r["id"] == "BOARD")["children"][0]["worker"]["model"] == "gpt-6-luna"
        # A client design worker with unrecorded family must show an unknown model.
        config = folder / "forge.toml"
        config.write_text(config.read_text().replace('repo = "forge-source"', 'repo = "client"'))
        state(file, worker=None)
        assert next(r for r in view(repo, "board")["items"] if r["id"] == "BOARD")["children"][0]["worker"]["model"] is None
    gh.respond("api", "graphql", exit=1, stderr="offline")
    # Expire without sleeping or changing production time machinery.
    cache = repo.path / ".git/forge/checks-cache.json"
    state(cache, fetched_at="2000-01-01T00:00:00+00:00")
    offline = {r["id"]: r for r in view(repo, "board")["items"]}
    assert set(offline) == {"BOARD", "SHOP", "polish"}
    assert offline["BOARD"]["children"][0]["pr"]["checks"] == "unknown"
    assert offline["polish"]["pr"]["checks"] == "unknown"
    assert offline["BOARD"]["title"] == item["title"]
    assert offline["polish"]["title"] == rows["polish"]["title"]
    if os.name != "nt":
        assert offline["BOARD"]["children"][0]["worker"] is not None
        lock.unlink()
    # A landed task is finished, even though the committed state still says working.
    repo.git("add", "-A", cwd=folder)
    repo.git("commit", "--allow-empty", "-qm", "Finish the task", cwd=folder)
    repo.git("merge", "--no-ff", "-m", "Accept the task", "task/BOARD-PAGE")
    repo.git("push", "-q", "origin", "main")
    child = next(r for r in view(repo, "board")["items"] if r["id"] == "BOARD")["children"][0]
    assert child["stage"] == "merged"
    assert child["next"]["command"] is None


def _successful_checks_do_not_replace_close_receipts(repo, gh, context):
    # Green checks formerly granted machine readiness without close's receipt. The
    # coordinator now requires that receipt; check data stays intact.
    setup(repo, keys=())
    repo.write("forge.toml", (repo.path / "forge.toml").read_text() + 'checks = ["forge-pr-check"]\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "--allow-empty", "-qm", "Choose required check")
    repo.git("push", "-q", "origin", "main")
    story(repo)
    assert repo.forge("task", "start", "BOARD/PAGE").returncode == 0
    task_folder = worktree(repo, "task/BOARD-PAGE")
    state(task_folder / ".factory/stories/BOARD/tasks/PAGE.json", status="waiting for checks")
    made = repo.forge("fix", "start", "Polish the guide", "--done", "The guide reads clearly", "--slug", "polish")
    assert made.returncode == 0, made.stderr
    state(worktree(repo, "fix/polish") / ".factory/fixes/polish.json", status="waiting for checks")
    pr = pull(1, "fix/polish")
    pr["headRefOid"] = repo.git("rev-parse", "fix/polish")
    fixture = json.loads(FIXTURE.read_text("utf-8"))["github"]
    check = ({**fixture["commit_status"], "context": "forge-pr-check", "state": "SUCCESS"}
             if context == "commit status" else
             {**fixture["check_run"], "conclusion": "SUCCESS", "completedAt": None,
              "startedAt": "2026-10-04T10:00:00Z"})
    pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"] = [check]
    task_pr = {**pr, "number": 2, "headRefName": "task/BOARD-PAGE",
               "headRefOid": repo.git("rev-parse", "task/BOARD-PAGE"),
               "url": "https://github.com/a/b/pull/2"}
    github(gh, [pr, task_pr])
    gh.respond("pr", "list", "--state", "all", stdout=json.dumps([{**pr, "state": "OPEN"}]))
    rows = {r["id"]: r for r in view(repo, "board")["items"]}
    row = rows["polish"]
    assert row["pr"]["checks"] == "pass"
    assert row["stage"] == "waiting for checks"
    assert rows["BOARD"]["children"][0]["stage"] == "waiting for checks"
    assert row["next"] == {"command": "forge close polish", "line": "Polish the guide is waiting for its checks.",
                          "step": "forge close polish"}
    # The GitHub request must ask for the fallback; a canned response cannot prove that.
    query = next(c for c in gh.calls("api", "graphql", query="StatusContext"))
    assert "startedAt" in " ".join(query)
    assert "\n" not in query[-1], "Windows .cmd shims must receive the whole query on one line"
    # Failures need work, while other results still need close's receipt.
    optional = {**fixture["check_run"], "name": "optional preview"}
    for draft, nodes, more, stale, expected in (
            (True, [check], False, False, "waiting for checks"),
            (False, [], False, False, "waiting for checks"),
            (False, [check, optional], False, False, "checks failed"),
            (False, [check, {**optional, "status": "IN_PROGRESS", "conclusion": None}], False, False, "waiting for checks"),
            (False, [check, {**optional, "status": "IN_PROGRESS", "conclusion": "SUCCESS"}], False, False, "waiting for checks"),
            (False, [check], True, False, "waiting for checks"),
            (False, [check], False, True, "waiting for checks")):
        pr["isDraft"] = task_pr["isDraft"] = draft
        contexts = pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]
        contexts["nodes"] = nodes
        contexts["pageInfo"]["hasNextPage"] = more
        if stale:
            # A fresh fetch still describes the previous push after a local commit.
            for folder in (worktree(repo, "fix/polish"), task_folder):
                repo.git("commit", "--allow-empty", "-qm", "Change the branch head", cwd=folder)
        github(gh, [pr, task_pr])
        state(repo.path / ".git/forge/checks-cache.json", fetched_at="2000-01-01T00:00:00+00:00")
        rows = {r["id"]: r for r in view(repo, "board")["items"]}
        assert rows["polish"]["stage"] == expected
        assert rows["BOARD"]["children"][0]["stage"] == expected
        for row in (rows["polish"], rows["BOARD"]["children"][0]):
            assert "ready to merge" not in row["next"]["line"]
            assert "checks passed" not in row["next"]["line"]
        assert "ready to merge" not in plain_next(repo)[1]


def _skipped_checks_fail_only_when_required(repo, gh, conclusion, required):
    # Match the existing check gate, including required matrix variants; optional skips
    # must remain harmless. Existing occurrence coverage exercises FAILURE only.
    setup(repo, keys=())
    repo.write("forge.toml", (repo.path / "forge.toml").read_text() + 'checks = ["forge-pr-check"]\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "--allow-empty", "-qm", "Choose required check")
    repo.git("push", "-q", "origin", "main")
    made = repo.forge("fix", "start", "Polish the guide", "--done", "The guide reads clearly", "--slug", "polish")
    assert made.returncode == 0, made.stderr
    pr = pull(1, "fix/polish")
    pr["headRefOid"] = repo.git("rev-parse", "fix/polish")
    nodes = pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
    name = "forge-pr-check (macos)" if required else "optional preview"
    nodes.append({**nodes[0], "databaseId": 111371488291, "name": name, "conclusion": conclusion})
    github(gh, [pr])
    row = view(repo, "board")["items"][0]
    failed = required or conclusion == "STALE"
    assert row["pr"]["checks"] == ("fail" if failed else "pass")
    assert row["occurrences"] == ([{"id": "check-run:111371488291:2026-10-04T10:00:00Z",
                                    "kind": "checks_failed", "title": f"{name} failed"}] if failed else [])


@pytest.mark.parametrize("status,merge,command", [
    ("started", "human", "forge land polish"),
    ("ready", "human", "forge close polish"), ("ready", "agent", "forge close polish"),
    ("reviewing", "human", None), ("", "human", "forge land polish"),
    ("stages passed", "human", None), ("stages failed", "human", None),
    ("stages skipped", "human", None), ("placeholder", "human", None)])
def test_2_next_and_board_share_the_mod_contract(repo, gh, request, status, merge, command, monkeypatch):
    if status.startswith("stages "):
        _board_consumes_current_round_times_from_real_runs(request.getfixturevalue("env"), status.split()[1])
        return
    if status == "placeholder":
        _next_rejects_the_first_placeholder_before_a_later_runnable_step(repo, gh)
        return
    # The two worktrees expose the same state at the same elapsed-time instant.
    monkeypatch.setenv("FORGE_NOW", datetime.now(timezone.utc).isoformat())
    setup(repo, keys=())
    repo.write("forge.toml", (repo.path / "forge.toml").read_text() + f'merge = "{merge}"\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "--allow-empty", "-qm", "Choose merge owner")
    repo.git("push", "-q", "origin", "main")
    made = repo.forge("fix", "start", "Polish the guide", "--done", "The guide reads clearly", "--slug", "polish")
    assert made.returncode == 0, made.stderr
    folder = worktree(repo, "fix/polish")
    state(folder / ".factory/fixes/polish.json", status=status)
    github(gh, [])
    plain = repo.forge("next").stdout
    assert plain_next(repo)[0] == command
    # The pane no longer reads `forge next --json`: the option is refused.
    refused = repo.forge("next", "--json")
    assert refused.returncode != 0 and "--json" in refused.stderr
    row = view(repo, "board")["items"][0]
    # A saved ready label alone no longer grants readiness; the real close receipts
    # and owner-specific merge steps are exercised by the client lifecycle contract.
    assert row["stage"] == ("waiting for checks" if status == "ready" else status or "unknown")
    assert row["next"]["command"] == command
    wait_doc = DOC.replace(
        "`web/templates/board.html` | `tests/test_style.py` | none | no |",
        "`web/templates/board.html` | `tests/test_style.py` | PAGE | no |",
    ).replace(
        "`src/**/routes/*` | `tests/test_routes.py` | none | no |",
        "`src/**/routes/*` | `tests/test_routes.py` | API | no |",
    )
    story(repo, doc=wait_doc, approved=None, key="WAIT")
    repo.git("worktree", "add", str(repo.path.parent / "repo-WAIT"), "story/WAIT")
    waiting = worktree(repo, "story/WAIT")
    # The session checkout has no copy: the consumer must read the story's own worktree.
    assert not (repo.path / "plans/WAIT.md").exists()
    waiting_row = next(r for r in view(repo, "board")["items"] if r["id"] == "WAIT")
    assert waiting_row["approval"] == {"doc": (waiting / "plans/WAIT.md").resolve().as_posix()}
    assert row["approval"] is None
    # Shared mod fixture checks transport types and required fields, not private records.
    fixture = json.loads(FIXTURE.read_text("utf-8"))
    def contract(actual, example):
        if isinstance(example, dict):
            assert isinstance(actual, dict)
            for key, value in example.items():
                contract(actual[key], value)
        elif isinstance(example, list):
            assert isinstance(actual, list)
            if example:
                for value in actual:
                    contract(value, example[0])
        elif example is not None:
            assert isinstance(actual, type(example))
    contract(view(repo, "board"), fixture["board"])
    contract(waiting_row, fixture["board"]["items"][1])
    assert snapshot(view(repo, "board", folder)) == snapshot(view(repo, "board", waiting))
    assert [s["name"] for s in row["stages"]] == [s["name"] for s in fixture["board"]["items"][0]["stages"]]


@pytest.mark.parametrize("conclusion,required", [(None, None)] + [
    (f"review {priority}", None) for priority in ("P1", "P3")] + [
    (c, r) for c in ("SKIPPED", "NEUTRAL", "STALE") for r in (True, False)])
def test_3_board_reports_github_occurrences_after_cache_expiry(repo, gh, monkeypatch, request,
                                                             conclusion, required):
    if conclusion and conclusion.startswith("review "):
        _board_exposes_produced_questions_reviews_run_ends_and_readiness(
            request.getfixturevalue("env"), conclusion.split()[1])
        return
    if conclusion is not None:
        _skipped_checks_fail_only_when_required(repo, gh, conclusion, required)
        return
    setup(repo, keys=())
    assert view(repo, "board")["items"] == []
    check_query = "pullRequests(first: 25"
    initial_calls = len(gh.calls("api", "graphql", query=check_query))
    monkeypatch.setenv("FORGE_NOW", "2026-10-04T10:00:00+00:00")
    for name in ("first", "second", "older"):
        made = repo.forge("fix", "start", name, "--done", "Reads clearly", "--slug", name)
        assert made.returncode == 0, made.stderr
    prs = [pull(n, "fix/first" if n == 30 else "fix/second" if n == 29 else f"fix/other-{n}")
           for n in range(30, 5, -1)]
    github(gh, prs)
    gh.respond("pr", "list", "--state", "open", stdout=json.dumps([
        {"number": n, "headRefName": "fix/older" if n == 1 else f"fix/other-{n}"}
        for n in range(5, 0, -1)]))
    monkeypatch.setenv("FORGE_NOW", "2026-10-04T10:00:00+00:00")
    first = view(repo, "board")
    assert {r["id"]: r["pr"]["checks"] for r in first["items"]} == {
        "first": "pass", "second": "pass", "older": "unknown"}
    prs[0] = pull(30, "fix/first", "FAILURE")
    prs[0]["headRefOid"] = repo.git("rev-parse", "fix/first")
    github(gh, prs)
    monkeypatch.setenv("FORGE_NOW", "2026-10-04T10:00:59+00:00")
    # GitHub checks stay cached, but elapsed item time continues to advance.
    assert all(row["total_seconds"] == 0 for row in first["items"])
    expected = json.loads(json.dumps(first))
    for row in expected["items"]:
        row["total_seconds"] = 59
        row["unknown_seconds"] = 59
        row["item_time"] = {
            "total_seconds": 59,
            "seconds": {
                "own_tests": 0, "waiting_in_line": 0, "waiting_for_ci": 0, "reviewing": 0,
                "cold_read": 0, "building": 0, "waiting_for_answer": 0,
                "waiting_for_approval": 0, "waiting_for_merge": 0,
                "waiting_for_default_branch": 0, "waiting_for_dependency": 0,
                "between_steps": 0, "unmeasured": 59,
            },
        }
        row["intervals"] = [{"start": "2026-10-04T10:00:00+00:00",
                             "end": "2026-10-04T10:00:59+00:00",
                             "category": "unknown", "kind": "unknown"}]
    assert snapshot(view(repo, "board")) == snapshot(expected)
    # The --out board uses the same cache; it must not refresh the open checks early.
    written = repo.forge("board", "--out", str(repo.path / ".git/forge/cache-board.json"))
    assert written.returncode == 0, written.stderr
    assert len(gh.calls("api", "graphql", query=check_query)) == initial_calls + 1
    monkeypatch.setenv("FORGE_NOW", "2026-10-04T10:01:00+00:00")
    rows = {r["id"]: r for r in view(repo, "board")["items"]}
    assert rows["first"]["pr"]["checks"] == "fail"
    event = rows["first"]["occurrences"][0]
    assert event["id"] == "check-run:111371488290:2026-10-04T10:00:00Z"
    assert rows["first"]["next"]["command"] == "forge work first"
    assert rows["second"]["next"]["command"] == "forge land second"
    # A later completion under the same id is a different occurrence; status ids are GitHub's.
    prs[0] = pull(30, "fix/first", None, None)
    github(gh, prs)
    monkeypatch.setenv("FORGE_NOW", "2026-10-04T10:02:00+00:00")
    running = {r["id"]: r for r in view(repo, "board")["items"]}["first"]
    assert running["pr"]["checks"] == "running" and running["occurrences"] == []
    prs[0] = pull(30, "fix/first", "FAILURE", "2026-10-04T10:03:00Z")
    prs[0]["headRefOid"] = repo.git("rev-parse", "fix/first")
    contexts = prs[0]["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]
    contexts["nodes"].append(json.loads(FIXTURE.read_text("utf-8"))["github"]["commit_status"])
    github(gh, prs)
    monkeypatch.setenv("FORGE_NOW", "2026-10-04T10:03:00+00:00")
    events = {r["id"]: r for r in view(repo, "board")["items"]}["first"]["occurrences"]
    assert {e["id"] for e in events} == {"check-run:111371488290:2026-10-04T10:03:00Z", "status:SC_kwDNIULPAAAADOrMkdw"}
    contexts["nodes"][0]["databaseId"] = 111371488291
    contexts["nodes"][1]["id"] = "SC_kwDNIULPAAAADOokTrg"
    github(gh, prs)
    monkeypatch.setenv("FORGE_NOW", "2026-10-04T10:04:00+00:00")
    events = {r["id"]: r for r in view(repo, "board")["items"]}["first"]["occurrences"]
    assert {e["id"] for e in events} == {"check-run:111371488291:2026-10-04T10:03:00Z", "status:SC_kwDNIULPAAAADOokTrg"}
    calls = gh.calls("api", "graphql", query=check_query)
    assert len(calls) == initial_calls + 5
    assert all("CREATED_AT" in " ".join(call) for call in calls)


@pytest.mark.parametrize("phase,history", [
    (phase, "new") for phase in ("checks", "offline", "completion")
])
def test_4_client_machine_views_follow_the_last_task_merge(env, history, phase):
    # The HTML completion test cannot detect an approved JSON row after a squash merge.
    # Exercise both shipped client lifecycles, including real earlier-release adoption output.
    # Independent check, offline and completion flows get separate command-test budgets;
    # the combined Windows case timed out before reaching completion.
    repo = env.repo
    if history == "new":
        client, remote = env.tmp / "new-client", env.tmp / "new-client.git"
        repo.git("init", "-q", "--bare", "-b", "main", str(remote))
        repo.git("init", "-q", "-b", "main", str(client))
        repo.git("remote", "add", "origin", str(remote), cwd=client)
        env.gh.respond("api", stdout="{}")
        initialized = repo.forge("init", "--actions", "yes", cwd=client)
        assert initialized.returncode == 0, initialized.stderr
        checkout = env.tmp / "new-checkout"
        repo.git("clone", "-q", str(remote), str(checkout))
    else:
        repo.git("switch", "-qc", "fix/upgrade-client")
        shutil.copytree(ROOT / "tests/fixtures/adopted-v1.2.2/client", repo.path,
                        dirs_exist_ok=True)
        repo.git("add", "-A")
        repo.git("commit", "--allow-empty", "-qm", "Adopt Forge v1.2.2")
        env.commit(repo.path, ".factory/fixes/upgrade-client.json", json.dumps({
            "kind": "fix", "branch": "fix/upgrade-client", "why": "Upgrade Forge",
            "done_when": "The client uses this release", "status": "started"}))
        config = repo.path / "forge.toml"
        original = config.read_text("utf-8")
        assert 'version = "v1.2.2"' in original
        assert "## Machine views" not in (repo.path / ".claude/skills/forge/SKILL.md").read_text("utf-8")
        version = repo.forge("--version").stdout.split()[-1]
        config.write_text(original.replace('"v1.2.2"', json.dumps(version)), encoding="utf-8")
        synced = repo.forge("sync")
        assert synced.returncode == 0, synced.stderr
        repo.git("add", "-A")
        repo.git("commit", "--allow-empty", "-qm", "Upgrade Forge and sync")
        checkout = env.tmp / "upgraded-checkout"
        remote = repo.git("remote", "get-url", "origin")
        repo.git("clone", "-q", "--branch", "fix/upgrade-client", str(repo.path), str(checkout))
        repo.git("remote", "set-url", "origin", remote, cwd=checkout)
        repo.git("switch", "-qc", "main", cwd=checkout)
        repo.git("push", "-q", "origin", "main", cwd=checkout)
        repo.git("fetch", "-q", "origin", cwd=checkout)
        repo.git("remote", "set-head", "origin", "main", cwd=checkout)
    repo.path = checkout
    for host in (".claude", ".codex"):
        # Machine details now ship beside the short coordinator guide.
        assert "## Machine views" in (checkout / host / "skills/forge/run-reference.md").read_text("utf-8")
    assert 'repo = "client"' in (checkout / "forge.toml").read_text("utf-8")
    # Keep the shipped client files; select the test harness's third-party review configuration.
    version = repo.forge("--version").stdout.split()[-1]
    env.commit(checkout, "forge.toml", f'version = "{version}"\nrepo = "client"\n'
               'workers = "claude"\nmerge = "agent"\ntest_place = "ci"\n'
               'checks = ["tests", "forge-pr-check"]\n'
               'models.build = { model = "opus", effort = "high" }\n')
    repo.git("push", "-q", "origin", "main")
    doc = "\n".join(line for line in STORY_DOC.splitlines() if not line.startswith("| T2 |"))
    item, where = env.start_approved_task(doc)
    row = next(r for r in view(repo, "board")["items"] if r["id"] == "SHOP")
    # Approval is a gate; the visible stage follows the current next-step derivation.
    assert row["stage"] == "building"
    assert row["children"][0]["next"]["command"] == "forge land SHOP/T1"
    assert plain_next(repo)[0] == "forge land SHOP/T1"
    # The shipped views consume the same real run producers on new and upgraded clients.
    from test_worker import install_claude
    install_claude(repo)
    worked = repo.forge("work", item)
    assert worked.returncode == 0, worked.stderr
    env.open_pr("")
    env.checks(GREEN)
    from test_close import finding, report, CLEAN
    env.reviews({"exit": 0, "report": report(finding("P2", "Use clearer basket copy"))})
    closed = env.close(item)
    assert closed.returncode == 0, closed.stderr
    # Close leaves saved state waiting for checks; the reviewed-head receipt makes it ready.
    child = next(r for r in view(repo, "board")["items"] if r["id"] == "SHOP")["children"][0]
    # Live status ships through the same commands after init and earlier adoption.
    for command in ("board",):
        live = view(repo, command)
        current = next(r for r in live["items"] if r["id"] == "SHOP")["children"][0]
        assert current["activity"] == {"status": "idle"}
        assert current["idle_since"] is not None and current["stalled"] is False
        assert current["findings"]["items"][0]["priority"] == "P2"
        assert current["gates"]["review"] == {"status": "clean"}
        assert live["events"][-1]["line"] == "Checks finished"
    assert child["stage"] == "ready"
    assert child["next"]["command"] == "forge merge SHOP/T1"
    assert any(o["kind"] == "run_finished" for o in child["occurrences"])
    assert any(o["kind"] == "ready_to_merge" for o in child["occurrences"])
    assert any(o["kind"] == "review_findings" for o in child["occurrences"])
    stages = {s["name"]: s for s in child["stages"]}
    assert stages["Build"]["status"] == "pass"
    # CI close has no local test receipt or skipped local test stage.
    assert stages["Tests"]["status"] is None
    assert stages["Review"]["status"] == "pass"
    assert stages["Review"]["ended_at"] is not None
    env.reviews(CLEAN)
    fix, fix_tree = env.start_fix(changes={"readme.md": "Welcome.\n"})
    closed = env.close(fix)
    assert closed.returncode == 0, closed.stderr
    row = next(r for r in view(repo, "board")["items"] if r["id"] == fix)
    assert row["stage"] == "ready"
    assert row["next"]["command"] == f"forge merge {fix}"
    if phase == "checks":
        # A same-head rerun can invalidate the receipt's merge advice. A running rerun
        # retains readiness until it fails, per the coordinator's receipt-and-no-failure rule.
        prs = [pull(1, "task/SHOP-T1"), pull(2, f"fix/{fix}")]
        for pr in prs:
            pr["headRefOid"] = repo.git("rev-parse", pr["headRefName"])
            nodes = pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
            nodes.append({**nodes[0], "name": "tests"})
        for conclusion in (None, "FAILURE", "SUCCESS"):
            for pr in prs:
                check = pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"][0]
                check.update(conclusion=conclusion, status="IN_PROGRESS" if conclusion is None else "COMPLETED")
            github(env.gh, prs)
            cache = checkout / ".git/forge/checks-cache.json"
            if cache.exists():
                state(cache, fetched_at="2000-01-01T00:00:00+00:00")
            rows = {r["id"]: r for r in view(repo, "board")["items"]}
            for current, result in ((item, rows["SHOP"]["children"][0]), (fix, rows[fix])):
                assert result["stage"] == ("checks failed" if conclusion == "FAILURE" else "ready")
                assert result["next"]["command"] == f"forge {'work' if conclusion == 'FAILURE' else 'merge'} {current}"
        return
    if phase == "offline":
        # A later commit invalidates that receipt; a machine view must not advertise stale readiness.
        pr = pull(1, f"fix/{fix}")
        pr["headRefOid"] = repo.git("rev-parse", f"fix/{fix}")
        contexts = pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]
        contexts["nodes"].append({**contexts["nodes"][0], "name": "tests"})
        github(env.gh, [pr])
        env.commit(fix_tree, "readme.md", "Welcome back.\n")
        row = next(r for r in view(repo, "board")["items"] if r["id"] == fix)
        assert row["stage"] == "waiting for checks"
        assert row["next"]["command"] == f"forge close {fix}"
        assert env.close(fix).returncode == 0
        remote = repo.git("remote", "get-url", "origin")
        gh = env.gh
        gh.respond("api", "graphql", exit=1, stderr="offline")
        state(checkout / ".git/forge/checks-cache.json", fetched_at="2000-01-01T00:00:00+00:00")
        for merged_fix in (False, True):
            if merged_fix:
                # Retain the merged worktree to cover its permission-dependent cleanup instruction.
                repo.git("merge", "--squash", "fix/tidy-readme")
                repo.git("commit", "--allow-empty", "-qm", "Accept the fix")
                repo.git("push", "-q", "origin", "main")
            repo.git("remote", "set-url", "origin", str(env.tmp / "unreachable.git"))
            offline = {r["id"]: r for r in view(repo, "board")["items"]}
            assert offline["SHOP"]["children"][0]["stage"] == "ready"
            assert offline["SHOP"]["children"][0]["pr"]["checks"] == "unknown"
            assert offline["SHOP"]["children"][0]["next"]["command"] is None
            assert offline[fix]["stage"] == ("merged" if merged_fix else "ready")
            assert offline[fix]["pr"]["checks"] == "unknown"
            assert offline[fix]["next"]["command"] is None
            repo.git("remote", "set-url", "origin", remote)
        return
    github_merge(env, "task/SHOP-T1")
    merged = repo.forge("merge", item)
    assert merged.returncode == 0, merged.stderr
    # Completion is in the merge trailer; the saved story state deliberately remains approved.
    assert json.loads(repo.git("show", "origin/main:.factory/stories/SHOP/story.json"))["status"] == "approved"
    assert "Forge-story-done: " in repo.git("log", "-1", "--format=%B", "origin/main")
    row = next(r for r in view(repo, "board")["items"] if r["id"] == "SHOP")
    assert row["stage"] == "done"
    assert row["children"][0]["stage"] == "merged"
    assert row["next"] == {"command": None, "line": "Shoppers can save a basket is finished.", "step": None}
    assert "record the outcome" not in plain_next(repo)[1]

