"""Forge's data for the /forge pane: who needs the person, and what runs now on this laptop.

Real commands and real git; only the model programs are held or scripted at their edge.
`forge lanes --json` is the one read the pane makes.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import machine_cores
from datetime import datetime, timezone
from test_close import STORY_DOC, env  # noqa: F401
from test_fix_agent_runs_wait_in_line import _other_repo, _until
from test_hotspot_stop import rounds, seed
from test_lanes_tests import shell
from test_lanes_agents import finish, hold_agents, make_work, start
from test_machine_memory_budget import measurements, publish
from test_story import approved_constitution, worktree
from test_worker import install_claude

pytestmark = pytest.mark.platform

STORY = "FORGE-PANE-1"
QUESTION = "\n\nQuestion: May I reuse the basket parser?"
FIX = {"kind": "fix", "done_when": "It works"}
STOPPED_READ = ("---\nround: 2\npassed: no\n---\n\n## Round 1\n\n"
                "1. Blocking: Baskets disappear.\n   Gain 4, Work 1, Harm 4\n   Disposition: cut\n\n"
                "## Round 2\n\n2. Blocking: Saving empties the basket.\n   Gain 4, Work 1, Harm 4\n")


def client(env):
    """A new client on the current release."""
    repo = env.repo
    approved_constitution(repo)
    repo.git("add", "-A")
    install_claude(repo)
    machine_cores(repo, 8)
    assert repo.forge("next").returncode == 0  # a successful next remembers the repo on this laptop


def lanes(env, where=None):
    done = env.repo.forge("lanes", "--json", cwd=where)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def waiting(env, where=None):
    return [(row["title"], row["repo_name"]) for row in lanes(env, where)["needs_you"]]


@pytest.mark.parametrize("_repo_age", [False], ids=["new"])
def test_3_lanes_say_who_needs_the_person_and_what_runs_now(env, tmp_path, monkeypatch, _repo_age):
    client(env)
    repo = env.repo
    assert lanes(env)["needs_you"] == [] and lanes(env)["busy"] is False

    # A worker's question puts the item on the list; the list reads the same from anywhere.
    item, name = make_work(repo, "Asks about parsers")
    folder = worktree(repo, "fix/" + item)
    monkeypatch.setenv("STUB_CLAUDE_RESULT", QUESTION)
    asked = repo.forge("work", item)
    assert asked.returncode == 0 and "May I reuse the basket parser?" in asked.stdout, asked.stderr
    monkeypatch.delenv("STUB_CLAUDE_RESULT")
    shown = [{"title": "Asks about parsers", "repo_name": repo.path.name,
              "repo_root": repo.path.resolve().as_posix()}]
    assert lanes(env)["needs_you"] == shown
    outside = tmp_path / "outside"
    outside.mkdir()
    for where in (repo.path, folder, outside):
        assert lanes(env, where)["needs_you"] == shown, where

    gate = hold_tests(env, folder, "go-question-test")
    tester, _ = start(folder, tmp_path / "question-tests", repo, "test")
    _until(lambda: lanes(env)["tests"]["entries"], "the test run")
    assert lanes(env)["needs_you"] == shown
    gate.touch()
    assert tester.wait(timeout=60) == 0
    # Release forge.toml so later builds in this test can edit it without colliding.
    repo.git("checkout", "main", "--", "forge.toml", cwd=folder)
    repo.git("commit", "-qm", "Restore forge.toml", cwd=folder)

    # A worker's question on a task lists the task by its plan's name.
    task, task_folder = env.start_approved_task(STORY_DOC)
    monkeypatch.setenv("STUB_CLAUDE_RESULT", QUESTION)
    assert repo.forge("work", task).returncode == 0
    monkeypatch.delenv("STUB_CLAUDE_RESULT")
    assert {"title": "Save a basket", **mine_of(repo)} in lanes(env)["needs_you"]
    repo.git("worktree", "remove", "--force", str(task_folder))
    assert all(row["title"] != "Save a basket" for row in lanes(env)["needs_you"])

    # A build round that runs hides it; a round that fails brings it back; a test run does not hide it.
    hold_agents(env)
    monkeypatch.setenv("STUB_CLAUDE_EXIT", "1")
    process, _ = start(folder, tmp_path / "run-note", repo, "work", item, "--note", "Yes, reuse it")
    _until(lambda: (repo.bin / f"started-{name}").exists(), "the build round")
    assert lanes(env)["needs_you"] == []
    finish(repo, [process])
    monkeypatch.delenv("STUB_CLAUDE_EXIT")
    assert lanes(env)["needs_you"] == shown

    # A removed worktree takes its question away.
    repo.git("worktree", "remove", "--force", str(folder))
    assert lanes(env)["needs_you"] == []

    # A review-loop stop waits for the owner, even while a test run of the item goes on.
    seed(env, "src/a.py")
    _, loop = env.start("loop", "fix/loop", ".factory/fixes/loop.json", {**FIX, "why": "Loop"}, {"loop.py": "x\n"})
    rounds(env, "loop", loop, ["src/a.py", "src/b.py"])
    mine = {"repo_name": repo.path.name, "repo_root": repo.path.resolve().as_posix()}
    loops = [{"title": "Loop", **mine}]
    assert lanes(env)["needs_you"] == loops
    gate = hold_tests(env, loop, "go-test")
    tester, _ = start(loop, tmp_path / "tests-run", repo, "test")
    _until(lambda: lanes(env)["tests"]["entries"], "the test run")
    assert [row["item"] for row in lanes(env)["tests"]["entries"]] == ["loop"]
    assert lanes(env)["needs_you"] == loops
    gate.touch()
    assert tester.wait(timeout=60) == 0

    # A cold read stopped at its round limit lists the plan's title; a wait in a second remembered
    # repo with no run is listed; so is a wait in a forge/migrate-v1 checkout.
    assert repo.forge("story", "new", "BASKET", "Shoppers can save a basket").returncode == 0
    (worktree(repo, "story/BASKET") / "plans/BASKET.read.md").write_text(STOPPED_READ, "utf-8")
    other = _other_repo(tmp_path, repo.bin)
    assert other.forge("next").returncode == 0
    (worktree(other, "story/SHOP") / "plans/SHOP.read.md").write_text(STOPPED_READ, "utf-8")
    migrate = tmp_path / "migrate"
    repo.git("worktree", "add", "-q", "-b", "forge/migrate-v1", str(migrate))
    env.commit(migrate, ".factory/fixes/migrate-v1.json", json.dumps({
        **FIX, "why": "Move to Forge v1", "branch": "forge/migrate-v1", "status": "hotspot",
        "stop": {"question": "Choose how to go on.", "tool": "claude"}}), "Stop the move")
    theirs = {"repo_name": other.path.name, "repo_root": other.path.resolve().as_posix()}
    expected = [*loops, {"title": "Move to Forge v1", **mine}, {"title": "Shoppers can save a basket", **mine},
                {"title": "Shoppers can save a basket", **theirs}]
    assert sorted(map(json.dumps, lanes(env)["needs_you"])) == sorted(map(json.dumps, expected))

    # A fix branch checked out in the main checkout counts, and a worktree that is gone does not.
    repo.git("worktree", "remove", "--force", str(loop))
    repo.git("worktree", "remove", "--force", str(migrate))
    made = make_work(repo, "In place")[0]
    repo.git("worktree", "remove", "--force", str(worktree(repo, "fix/" + made)))
    repo.git("switch", "-q", "fix/" + made)
    made_record = repo.path / f".factory/fixes/{made}.json"
    made_record.write_text(json.dumps({**json.loads(made_record.read_text("utf-8")), "scope": [f"{made}.txt"]}), "utf-8")
    monkeypatch.setenv("STUB_CLAUDE_RESULT", QUESTION)
    assert repo.forge("work", made).returncode == 0
    monkeypatch.delenv("STUB_CLAUDE_RESULT")
    titles = [row["title"] for row in lanes(env)["needs_you"] if row["repo_name"] == repo.path.name]
    assert "In place" in titles and "Loop" not in titles and "Move to Forge v1" not in titles

    # Rows: a build's step, its first start across a commit nudge, a build that lends its place to its
    # tests, a run that waits for memory, a review's output file and an entry no release can show.
    repo.git("switch", "-q", "main")
    step_gates(env)
    (repo.bin / "go-all").unlink(missing_ok=True)
    log = repo.bin / "claude-sdk-calls.jsonl"
    base = len(log.read_text("utf-8").splitlines())
    monkeypatch.setenv("STUB_CLAUDE_LEAVE", "leftover.txt")
    monkeypatch.setenv("STUB_CLAUDE_COMMIT_FROM", str(base + 4))
    older = repo.bin / "older-forge"
    older.write_text((repo.bin / "forge").read_text("utf-8").replace(
        "from forge import machine", "import forge\nforge.__version__ = '0.0.0'\nfrom forge import machine"), "utf-8")
    runs = []
    for title, launcher in (("Row one", None), ("Row two", older)):
        item, name = make_work(repo, title)
        folder = worktree(repo, "fix/" + item)
        if launcher:  # this item pins the earlier release, whose Forge runs it
            pin = folder / "forge.toml"
            pin.write_text(pin.read_text("utf-8").replace(repo.forge("--version").stdout.split()[-1], "v0.0.0"), "utf-8")
        process, _ = start(folder, tmp_path / f"run-{item}", repo, "work", item, launcher=launcher)
        runs.append(process)
        _until(lambda name=name: (repo.bin / f"started-{name}").exists(), "the build")
        (repo.bin / f"go-{name}").touch()
        _until(lambda name=name: (repo.bin / f"edited-{name}-1").exists(), "the first step")
        _until(lambda item=item: row_of(env, item)["step"], "Forge to record the step")
        row = row_of(env, item)
        assert (row["kind"], row["step"], row["waiting"], row["place"]) == ("work", "editing land.py", False, 0)
        assert (row["version"] == "0.0.0") is bool(launcher) and row["first_started_at"] == row["started_at"]
        assert lanes(env)["busy"] is False
        (repo.bin / f"release-{name}-1").touch()
        _until(lambda name=name: (repo.bin / f"edited-{name}-2").exists(), "the nudge launch")
        again = row_of(env, item)
        # The commit nudge starts the model again: the launch moves, the first start and the clock do not.
        assert again["started_at"] > row["started_at"] and again["first_started_at"] == row["first_started_at"]
        assert again["elapsed"] >= row["elapsed"] and again["step"] == "editing land.py"
    monkeypatch.delenv("STUB_CLAUDE_LEAVE")
    monkeypatch.delenv("STUB_CLAUDE_COMMIT_FROM")
    finish(repo, runs)
    for row_item in ("row-one", "row-two"):
        row_tree = worktree(repo, "fix/" + row_item)
        repo.git("checkout", "--", "forge.toml", cwd=row_tree)
    (repo.bin / "go-all").unlink()
    assert lanes(env)["agents"]["entries"] == []

    # A build that lends its place to its tests waits for them, and does not wait once it has it back.
    item, name = make_work(repo, "Lends")
    folder = worktree(repo, "fix/" + item)
    gate = hold_tests(env, folder, "go-lent-test")
    builder, _ = start(folder, tmp_path / "lender", repo, "work", item)
    _until(lambda: (repo.bin / f"started-{name}").exists(), "the lending build")
    (repo.bin / f"go-{name}").touch()
    _until(lambda: (repo.bin / f"edited-{name}-1").exists(), "its step")
    tester, _ = start(folder, tmp_path / "lent-tests", repo, "test")
    _until(lambda: lanes(env)["tests"]["entries"], "the test run")
    lent = row_of(env, item)
    assert lent["waiting"] is True and lanes(env)["busy"] is False
    gate.touch()
    assert tester.wait(timeout=60) == 0
    # Release forge.toml so later builds in this test can edit it without colliding.
    repo.git("checkout", "main", "--", "forge.toml", cwd=folder)
    repo.git("commit", "-qm", "Restore forge.toml", cwd=folder)
    _until(lambda: row_of(env, item)["waiting"] is False, "the builder to get its place back")
    finish(repo, [builder])
    (repo.bin / "go-all").unlink()

    # A run that waits for memory has no place in line; once started, its clock counts from its first start.
    item, name = make_work(repo, "Starved")
    memory, _ = measurements(repo, tmp_path, available=800_000_000)
    starved, output = start(repo.path, tmp_path / "starved", repo, "work", item)
    _until(lambda: "waiting for memory" in output.read_text("utf-8"), "the memory wait")
    row = row_of(env, item)
    assert (row["waiting"], row["place"], row["started_at"], row["first_started_at"]) == (True, 0, None, None)
    assert lanes(env)["busy"] is True
    publish(memory, json.dumps({"total_bytes": 16_000_000_000, "available_bytes": 4_000_000_000}))
    _until(lambda: (repo.bin / f"started-{name}").exists(), "the starved build")
    row = row_of(env, item)
    waited = seconds(row["first_started_at"]) - seconds(row["joined_at"])
    assert row["waiting"] is False and waited >= 0.5 and row["elapsed"] <= seconds(now()) - seconds(row["first_started_at"]) + 1
    finish(repo, [starved])
    (repo.bin / "go-all").unlink()

    # A review's output file holds the reviewer's first line while the review still runs.
    helper = Path(os.environ["AUTOREVIEW"])
    helper.write_text(helper.read_text("utf-8").replace(
        '.touch()\n', '.touch()\nprint("Reviewing the change", flush=True)\n', 1), "utf-8")
    item, folder = env.start_fix({"README.md": "Reviewed while the pane looks\n"})
    # finish() opened a go file for every marker an earlier review left: close both, or this review would not hold.
    (repo.bin / "started-review").unlink(missing_ok=True)
    (repo.bin / "go-review").unlink(missing_ok=True)
    reviewer, _ = start(folder, tmp_path / "review", repo, "close", item)
    _until(lambda: (repo.bin / "started-review").exists(), "the review")
    _until(lambda: any(row["kind"] == "review" for row in lanes(env)["agents"]["entries"]), "the review's row")
    review = next(row for row in lanes(env)["agents"]["entries"] if row["kind"] == "review")
    _until(lambda: "Reviewing the change" in Path(review["output_path"]).read_text("utf-8"), "its first line")
    (repo.bin / "go-review").touch()
    finish(repo, [reviewer])

    # An entry that an earlier release wrote with no start or item is left out, and the rest still print.
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        queue = Path(os.environ["APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME"]) / "forge" / "agent-runs.json"
        queue.write_text(json.dumps([{"kind": "work", "repo": str(repo.path), "agent": {"pid": sleeper.pid},
                                      "forge": {"pid": sleeper.pid}}]), "utf-8")
        assert lanes(env)["agents"]["entries"] == [] and lanes(env)["needs_you"]
    finally:
        sleeper.kill()
        sleeper.wait()


def mine_of(repo):
    return {"repo_name": repo.path.name, "repo_root": repo.path.resolve().as_posix()}


def row_of(env, item):
    return next(row for row in lanes(env)["agents"]["entries"] if row["item"] == item)


def seconds(stamp):
    return datetime.fromisoformat(stamp).timestamp()


def now():
    return datetime.now(timezone.utc).isoformat()


def step_gates(env):
    """A held build edits land.py, then waits at its launch's own gate: release-<folder>-<n>."""
    env.repo.enable_claude_sdk()
    sdk = env.repo.bin / "claude_agent_sdk" / "__init__.py"
    marker = '    yield AssistantMessage([TextBlock("SDK worker output")], options.model)'
    sdk.write_text(sdk.read_text("utf-8").replace(marker,
        '    launch = 1\n'
        '    while (here / f"edited-{name}-{launch}").exists():\n'
        '        launch += 1\n'
        '    yield AssistantMessage([ToolUseBlock("e", "Edit", {"file_path": "/work/src/land.py"})], options.model)\n'
        '    (here / f"edited-{name}-{launch}").touch()\n'
        '    while not (here / f"release-{name}-{launch}").exists() and not (here / "go-all").exists():\n'
        '        await asyncio.sleep(0.05)\n' + marker), "utf-8")


def hold_tests(env, folder, name):
    """The item's test command waits until the returned file exists."""
    gate = env.repo.bin / name
    # A script file keeps the command on one line: cmd.exe cuts a command at a newline.
    script = env.repo.bin / f"{name}.py"
    script.write_text(f"import pathlib, time\nwhile not pathlib.Path({gate.as_posix()!r}).exists(): time.sleep(0.05)\n",
                      "utf-8")
    command = json.dumps(shell([sys.executable, str(script)]))
    config = "\n".join(line for line in (folder / "forge.toml").read_text("utf-8").splitlines()
                       if line.partition("=")[0].strip() not in ("test", "fast_test")) + "\n"
    env.commit(folder, "forge.toml", f"test = {command}\nfast_test = {command}\n" + config, "Hold the tests")
    return gate
