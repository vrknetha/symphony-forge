"""Live machine status through Forge commands; only agent/GitHub edges are replaced.

The existing machine-view tests cover readiness and timings, not live tool streams,
idle transitions, runner progress or severity. These cases protect that transport
and lifecycle contract without importing Forge or supplying its derived fields.
"""
import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from test_close import env  # noqa: F401
from test_codex_worker import _codex_repo, sdk_data  # noqa: F401
from test_machine_views import github, pull, state, view
from test_run_records import configure, records

# Review selection is reported by Autoreview; legacy pins do not set live defaults.
STORY = "FORGE-MOD-1"


def row(repo, item):
    board = view(repo, "board")
    rows = [r for parent in board["items"] for r in [parent, *parent["children"]]]
    return next(r for r in rows if r["id"] == item), board


# ponytail: each case runs several forge commands; a busy machine needs more than the 150 s default.
@pytest.mark.platform
@pytest.mark.parametrize("case", ["idle", "remote fix", "remote task", "checks", "claude", "claude error", "codex", "read claude", "read codex", "read default claude", "read default codex", "review claude", "review codex", "review default claude", "review default codex", "review fallback claude", "review fallback codex", "progress", "progress parallel", "progress error", "progress teardown", "progress single", "progress selected", "restart", "plan", "plan detached", "ci", "ci red", "ci green"])
@pytest.mark.timeout(600)
def test_7_live_status_in_both_machine_views(env, monkeypatch, request, case):
    # Both commands read at different instants; freeze their clock for timer equality.
    env.repo.enable_claude_sdk()
    monkeypatch.setenv("FORGE_NOW", "2026-10-06T12:00:00+00:00")
    repo = env.repo
    if case.startswith("remote"):
        if case == "remote task":
            folder, _ = _codex_repo(repo, monkeypatch, request.getfixturevalue("sdk_data"))
            item, branch = "BOARD/PAGE", "task/BOARD-PAGE"
        else:
            configure(env)
            item, folder = env.start_fix()
            branch = f"fix/{item}"
        committed = repo.git("log", "-1", "--format=%cI", cwd=folder)
        repo.git("push", "-q", "origin", branch)
        repo.git("worktree", "remove", "--force", str(folder))
        repo.git("branch", "-D", branch)
        monkeypatch.setenv("FORGE_NOW", (datetime.fromisoformat(committed) + timedelta(hours=25)).isoformat())
        result, _ = row(repo, item)
        assert result["idle_since"] == committed and result["stalled"] is True
        return
    if case.startswith("plan"):
        from test_story import setup, new_story, DOC
        setup(repo)
        folder = new_story(repo, "SHOP")
        (folder / "plans/SHOP.md").write_text(DOC, "utf-8")
        assert row(repo, "SHOP")[0]["gates"]["plan_read"] == {"status": "none"}
        assert repo.forge("read", "SHOP").returncode == 0
        assert row(repo, "SHOP")[0]["gates"]["plan_read"] == {"status": "passed"}
        if case == "plan detached":
            stale = repo.path.parent / "stale-task"
            repo.git("worktree", "add", "-b", "task/SHOP-PAGE", str(stale), "story/SHOP")
            env.commit(stale, ".factory/stories/SHOP/tasks/PAGE.json", json.dumps({"branch": "task/SHOP-PAGE", "status": "working"}))
        (folder / "plans/SHOP.md").write_text(DOC.replace("come back", "return"), "utf-8")
        if case == "plan detached":
            repo.git("add", "plans/SHOP.md", cwd=folder)
            repo.git("commit", "-m", "Change the plan", cwd=folder)
            repo.git("push", "origin", "story/SHOP", cwd=folder)
            repo.git("worktree", "remove", "--force", str(folder))
        assert row(repo, "SHOP")[0]["gates"]["plan_read"] == {"status": "blocked"}
        if case == "plan detached":
            repo.git("worktree", "add", str(folder), "story/SHOP")
            assert repo.forge("read", "SHOP").returncode == 0
            repo.git("worktree", "remove", "--force", str(folder))
            assert row(repo, "SHOP")[0]["gates"]["plan_read"] == {"status": "passed"}
        return
    if case.startswith("read"):
        from test_story import setup, new_story, DOC
        from conftest import ROOT, _install
        setup(repo)
        if "default" in case:
            config = repo.path / "forge.toml"
            config.write_text(config.read_text("utf-8").replace('models.grill.claude = { model = "opus", effort = "high" }\n', ''), "utf-8")
            repo.git("add", "forge.toml")
            repo.git("commit", "-m", "Use provider defaults")
        folder = new_story(repo, "SHOP")
        (folder / "plans/SHOP.md").write_text(DOC, "utf-8")
        item, model, effort = "SHOP", "opus", "high"
        if case.endswith("codex"):
            monkeypatch.setenv("XDG_DATA_HOME", str(request.getfixturevalue("sdk_data")))
            home = repo.path.parent / "reader-home"
            home.mkdir()
            (home / "config.toml").write_text(f'[projects.{json.dumps(str(repo.path))}]\ntrust_level = "trusted"\n', "utf-8")
            monkeypatch.setenv("CODEX_HOME", str(home))
            _install(repo.bin, "codex-app-server", (ROOT / "tests/stubs/codex-app-server").read_text("utf-8"))
            stub = repo.bin / "codex-app-server"
            monkeypatch.setenv("STUB_CODEX_TEXT", "No findings.")
            monkeypatch.setenv("CODEX_BIN", str(repo.bin / ("codex-app-server.cmd" if os.name == "nt" else "codex-app-server")))
            monkeypatch.delenv("CODEX_THREAD_ID")
            monkeypatch.setenv("CLAUDECODE", "1")
            config = folder / "forge.toml"
            if "default" not in case:
                config.write_text(config.read_text("utf-8") + 'models.grill.codex = { model = "gpt-6-sol", effort = "high" }\n', "utf-8")
            else:
                # Codex reports a null configured effort. Its matching model's default
                # is on the second catalog page, after a different model's high default.
                stub.write_text(stub.read_text("utf-8").replace('"stub-model"', '"gpt-6.3-astra"'), "utf-8")
            monkeypatch.setenv("STUB_SAY", "No findings.")
            model = "gpt-6-sol"
        if "default" in case:
            model, effort = ("gpt-6.3-astra", "high") if case.endswith("codex") else ("claude-sonnet-5-5", "high")
        assert repo.forge("read", item).returncode == 0
        (folder / "plans/SHOP.md").write_text(DOC.replace("come back", "return"), "utf-8")
    elif case == "codex":
        request.getfixturevalue("claude_session")
        folder, _ = _codex_repo(repo, monkeypatch, request.getfixturevalue("sdk_data"))
        item = "BOARD/PAGE"
        model, effort = "gpt-6-sol", "medium"
    else:
        configure(env)
        if case.startswith("ci"):
            config = repo.path / "forge.toml"
            env.commit(repo.path, "forge.toml", config.read_text("utf-8").replace(
                'test_place = "local"', 'test_place = "ci"'))
            repo.git("push", "-q", "origin", "main")
        if case.startswith("review"):
            config = repo.path / "forge.toml"
            family = case.split()[-1]
            settings = config.read_text("utf-8") + f'tools = "{family}"\n'
            if "default" not in case:
                settings += ('models.review.codex = { model = "gpt-6-sol", effort = "xhigh" }\n'
                             'models.review.claude = { model = "opus", effort = "high" }\n')
            if settings != config.read_text("utf-8"):
                env.commit(repo.path, "forge.toml", settings)
                # Review setup belongs on main, not in the product fix under review.
                repo.git("push", "-q", "origin", "main")
        item, folder = env.start_fix()
        model, effort = "sonnet", "medium"
    number = 1
    if case.startswith("read"):
        number = 2
    if case.startswith("review"):
        if case.endswith("claude"):
            from test_fix_reviews_always_run_on_codex_so_a_team_wi import _claude_only
            _claude_only(env.tmp, monkeypatch, repo.bin, (env.tmp / "autoreview/scripts/autoreview").read_text("utf-8"))
        # Autoreview chooses the defaults; model and effort appear only after it reports them.
        model, effort = None, None
    if case == "restart":
        assert repo.forge("work", item).returncode == 0
        assert row(repo, item)[0]["idle_since"] is not None
        number, case = 2, "claude"
    if case == "idle":
        initial, _ = row(repo, item)
        assert initial["activity"] == {"status": "idle"}
        assert initial["idle_since"] == repo.git("log", "-1", "--format=%cI", cwd=folder)
        monkeypatch.setenv("FORGE_NOW", (datetime.fromisoformat(initial["idle_since"]) +
                                         timedelta(hours=25)).isoformat())
        assert row(repo, item)[0]["stalled"] is True
        for _ in range(11):
            assert repo.forge("work", item).returncode == 0
        ended, board = row(repo, item)
        # The frozen clock stamps events before the recorded worker duration ends.
        finished = max(datetime.fromisoformat(timing["start"]) +
                       timedelta(seconds=timing["seconds"])
                       for timing in records(repo, "timings.jsonl") if timing["item"] == item)
        assert finished > datetime.fromisoformat(board["events"][-1]["time"])
        assert datetime.fromisoformat(ended["idle_since"]) == finished
        assert ended["idle_seconds"] == 0
        assert ended["stalled"] is False
        assert board["events"][-1]["item"] == item
        assert board["events"][-1]["line"] == "Worker finished"
        assert len(board["events"]) == 20
        return
    if case == "checks":
        from test_close import finding
        review = {"status": "blocked", "findings": [finding("P1", "Input lost"),
                  finding("P2", "Copy unclear"), finding("P1", "Already handled")],
                  "dismissals": [{"finding": 3, "because": "Already handled"}]}
        state(folder / f".factory/fixes/{item}.json", review=review)
        prs = [pull(7, f"fix/{item}", "CANCELLED")]
        prs[0]["headRefOid"] = repo.git("rev-parse", f"fix/{item}")
        checks = prs[0]["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
        checks.append({**checks[0], "databaseId": 123, "name": "tests", "conclusion": "FAILURE"})
        checks.append({**checks[0], "databaseId": 124, "name": "manually cancelled"})
        # GitHub cancels both jobs; only its timeout annotation distinguishes them.
        env.gh.respond("api", "--paginate", "--slurp", f'repos/{{owner}}/{{repo}}/check-runs/{checks[0]["databaseId"]}/annotations?per_page=100', stdout=json.dumps([[{"message": "The operation was canceled."}], [{"message": "The job running on runner Hosted Agent has exceeded the maximum execution time of 1 minute."}]]))
        env.gh.respond("api", "--paginate", "--slurp", "repos/{owner}/{repo}/check-runs/124/annotations?per_page=100", stdout=json.dumps([[{"message": "The operation was canceled."}]]))
        github(env.gh, prs)
        result, _ = row(repo, item)
        assert result["pr"]["failures"] == [{"job": "forge-pr-check", "cause": "timeout"},
                                            {"job": "tests", "cause": "failed"},
                                            {"job": "manually cancelled", "cause": "failed"}]
        assert result["findings"]["items"] == [{"title": "Input lost", "priority": "P1"},
                                              {"title": "Copy unclear", "priority": "P2"}]
        assert result["findings"]["dismissed"] == 1
        assert result["gates"] == {"plan_read": {"status": "none"},
                                   "review": {"status": "blocked", "count": 2},
                                   "ci": {"status": "red"}}
        return
        # Raw tool/progress events arrive without a timer sleep. The socket only holds the
    # external process, so Forge must consume and expose both events itself.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(30)
        gate = (f'import socket\nwith socket.create_connection({listener.getsockname()!r}, '
                'timeout=30) as gate:\n    gate.settimeout(None)\n    gate.recv(1)\n')
        expected_steps = ["editing src/forge/close.py", "committing"]
        selections = {}
        if case == "codex" or case.startswith("read") and case.endswith("codex"):
            stub = repo.bin / "codex-app-server"
            source = stub.read_text("utf-8")
            events = ""
            tools = [("commandExecution", {"command": "pytest tests/test_live_status.py", "cwd": str(folder), "status": "inProgress", "processId": "1"}),
                     ("fileChange", {"changes": [{"path": "app.py", "kind": {"type": "update"}, "diff": "+x"}], "status": "inProgress"}),
                     ("webSearch", {"query": "Forge docs", "action": {"type": "search", "query": "Forge docs"}}),
                     ("mcpToolCall", {"server": "docs", "tool": "lookup", "arguments": {}, "status": "inProgress"}),
                     ("dynamicToolCall", {"tool": "lookup", "arguments": {}, "status": "inProgress"}),
                     ("collabAgentToolCall", {"tool": "spawnAgent", "status": "inProgress", "senderThreadId": "parent", "receiverThreadIds": []}),
                     ("imageView", {"path": "screen.png"}), ("imageGeneration", {"status": "inProgress"}), ("sleep", {}),
                     ("subAgentActivity", {"kind": "progress", "agentThreadId": "helper", "agentPath": "helper"}),
                     ("enteredReviewMode", {"review": "Review the change"}), ("exitedReviewMode", {"review": "Done"}), ("contextCompaction", {})]
            expected_steps = ["running pytest tests/test_live_status.py", "editing app.py", "searching the web", "using docs.lookup", "using lookup", "using spawnAgent", "reading screen.png", "generating an image", "waiting", "working with a helper", "reviewing", "finishing the review", "compacting context"]
            for index, (kind, inputs) in enumerate(tools):
                event = {"type": kind, "id": f"live-{index}", **inputs}
                events += f'notify("item/started", threadId=THREAD, turnId=TURN, item={event!r})\n' + gate
            stub.write_text(source.replace('asked = {"stub-ask-1"',
                events.replace("\n", "\n            ") + 'asked = {"stub-ask-1"'), "utf-8")
        elif case in ("claude", "claude error") or case.startswith("read") and case.endswith("claude"):
            worker = not case.startswith("read")
            stub = repo.bin / "claude_agent_sdk/__init__.py"
            events = ""
            if "default" in case:
                events += f'yield SystemMessage("init", {{"model": {model!r}, "effort": {effort!r}}})\n'
            for tool, inputs in (("Edit", {"file_path": "src/forge/close.py"}),
                                 ("Bash", {"command": "git commit -m Done"})):
                events += f'yield AssistantMessage([ToolUseBlock({tool!r}, {tool!r}, {inputs!r})], options.model)\n' + gate
            source = stub.read_text("utf-8")
            question = "Question: May I reuse the parser?"
            marker = '    yield AssistantMessage([TextBlock("SDK worker output")], options.model)'
            if worker:
                replacement = events + f'yield AssistantMessage([TextBlock({question!r})], options.model)\n'
                if case == "claude error":
                    replacement = events + ('yield ResultMessage(subtype="error_during_execution", is_error=True, '
                        'session_id=session, result="", errors=["Provider connection closed"])\nreturn\n')
                source = source.replace('"stub claude: built it\\n"', repr(question))
            else:
                replacement = events + 'yield ResultMessage(session_id=session, result="No findings.")\nreturn\n'
            replacement = "".join("    " + line + "\n" for line in replacement.splitlines())
            stub.write_text(source.replace(marker, replacement), "utf-8")
        elif case.startswith("review"):
            stub = (Path(os.environ["HOME"]) / ".claude/skills/autoreview/scripts/autoreview"
                    if case.endswith("claude") else env.queue.parent / "autoreview/scripts/autoreview")
            source = stub.read_text("utf-8")
            expected_steps = ["preparation: initial source snapshot", "preparation: pre-review verification"]
            if "default" in case or "fallback" in case:
                reported = "gpt-6-sol" if case.endswith("codex") else "opus"
                # The provider edge supplies reports, never machine-view metadata.
                # Hold after partial selection, effort, a change, and later ordinary progress.
                selections = {f"model: {reported}": (reported, effort),
                              "thinking: medium": (reported, "medium")}
                if "fallback" in case:
                    changed = ("codex model gpt-6-sol is unavailable for this account; retrying with gpt-6.1-sol"
                               if case.endswith("codex") else "model: sonnet")
                    reported = "gpt-6.1-sol" if case.endswith("codex") else "sonnet"
                    selections[changed] = (reported, "medium")
                    selections["thinking: high"] = (reported, "high")
                expected_steps = [*selections, *expected_steps]
            events = "".join(f'print({step!r}, flush=True)\n' + gate for step in expected_steps)
            stub.write_text(source.replace('if "--codex-bin" in args:', events + 'if "--codex-bin" in args:'), "utf-8")
        elif case.startswith("ci"):
            stub = repo.bin / "gh"
            source = stub.read_text("utf-8")
            # History rebuilds also read check runs. Hold the live wait's commit-status
            # request, after its run starts, rather than an earlier historical lookup.
            stub.write_text(source.replace('responses = here / "gh-responses.json"',
                'if args and "/status?" in args[-1] and not (here / "ci-held").exists():\n'
                '    (here / "ci-held").touch()\n    ' + gate.replace("\n", "\n    ") +
                '\nresponses = here / "gh-responses.json"'), "utf-8")
            pr = pull(7, f"fix/{item}", None)
            check = pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"][0]
            check["startedAt"] = "2026-10-06T11:59:00Z"
            if case != "ci":
                check.update(status="COMPLETED", conclusion="FAILURE" if case == "ci red" else "SUCCESS")
            else:
                pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"].append({"__typename": "StatusContext", "state": "SUCCESS", "context": "old success", "createdAt": "2026-10-05T00:00:00Z"})
            pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"].append({**check, "databaseId": 123, "name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS"})
            github(env.gh, [pr])
        else:
            # Run actual pytest cases. Its second test holds at the external runner
            # boundary after its first real pass; Forge receives pytest's own progress.
            script = folder / "test_progress.py"
            teardown = ('import pytest\n@pytest.fixture\ndef teardown():\n' +
                        ('    yield\n    raise RuntimeError("teardown failed")\n\n'
                         if case == "progress teardown" else
                         '    raise RuntimeError("setup failed")\n    yield\n\n')
                        if case in ("progress error", "progress teardown") else '')
            script.write_text(teardown + f'def test_one({"teardown" if teardown else ""}):\n    assert 2 + 2 == 4\n\n'
                              'def test_two():\n    ' + gate.replace("\n", "\n    ") +
                              '\ndef test_three():\n    assert True\n\n'
                              'def test_four():\n    assert True\n', "utf-8")
            if case == "progress single":
                script.write_text(script.read_text("utf-8").replace('def test_one():', 'def other_one():').replace('def test_three():', 'def other_three():').replace('def test_four():', 'def other_four():'), "utf-8")
            config = folder / "forge.toml"
            parallel = " -n 2 --dist loadfile" if case == "progress parallel" else ""
            parallel += " -k test_two" if case == "progress selected" else ""
            # Product close now keeps main's settings, including this real pytest command.
            env.commit(repo.path, "forge.toml", config.read_text("utf-8").replace(
                json.dumps(f'"{sys.executable}" -c "print(123)"'),
                json.dumps(f'"{sys.executable}" -m pytest -vv{parallel} test_progress.py')))
            repo.git("push", "-q", "origin", "main")
            repo.git("merge", "--no-edit", "origin/main", cwd=folder)
            repo.git("add", "test_progress.py", cwd=folder)
            repo.git("commit", "-q", "-m", "Add the live progress cases", "-m",
                     "Proof list:\n- Done when: check: The readme opens with a greeting", cwd=folder)
        process = subprocess.Popen([sys.executable, str(repo.bin / "forge"),
                                   "read" if case.startswith("read") else "close" if case.startswith(("progress", "ci", "review")) else "work", item], cwd=repo.path,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        connections, activities = [], []
        try:
            # A setup or teardown failure stays red without retry. Observe its one attempt.
            for expected in ([None] if case.startswith(("progress", "ci")) else expected_steps):
                connection, _ = listener.accept()
                connections.append(connection)
                if case.startswith("ci"):
                    pr["headRefOid"] = repo.git("rev-parse", f"fix/{item}")
                    github(env.gh, [pr])
                # A connection acknowledges emission, not Forge consuming the event.
                # Hold the producer until the real board exposes this step; only then
                # compare snapshots. The test and parent cleanup bound the held run.
                if expected is not None:
                    deadline = time.monotonic() + 30
                    while True:
                        snapshot = view(repo, "board")
                        current = next(r for parent in snapshot["items"]
                                       for r in [parent, *parent["children"]] if r["id"] == item)
                        if (current["worker"] or {}).get("step") == expected:
                            break
                        assert time.monotonic() < deadline, f"Forge did not report {expected}"
                if case.startswith("progress"):
                    # Tests hold their runner; let the concurrent review settle before comparing snapshots.
                    deadline = time.monotonic() + 30
                    while True:
                        snapshot = view(repo, "board")
                        current = next(r for parent in snapshot["items"]
                                       for r in [parent, *parent["children"]] if r["id"] == item)
                        if next(s for s in current["stages"] if s["name"] == "Review")["status"] == "pass":
                            break
                        assert time.monotonic() < deadline, "Forge did not finish the concurrent review"
                result, _ = row(repo, item)
                activities.append(result["activity"])
                assert result["idle_since"] is None and result["stalled"] is False
                if case.startswith("progress"):
                    assert result["tests"]["done"] == (0 if case in ("progress single", "progress selected") else 1)
                    assert result["tests"]["total"] == (1 if case in ("progress single", "progress selected") else 4)
                elif case.startswith("ci"):
                    assert result["gates"]["ci"] == ({"status": "red" if case == "ci red" else "green"} if case != "ci" else {"status": "running", "elapsed": 60})
                    stage = next(s for s in result["stages"] if s["name"] == "CI")
                    assert stage["status"] == "running" and stage["elapsed"] == 0
                else:
                    worker = result["worker"]
                    model, effort = selections.get(expected, (model, effort))
                    # Public review rounds start at one, before the first worker turn.
                    assert (worker["tool"], worker["model"], worker["effort"], worker["round"]) == (
                        "claude" if case == "claude error" else case.split()[-1], model, effort, number if not case.startswith("review") else 1)
                    assert worker["step"] == expected
                    datetime.fromisoformat(worker["started_at"])
                    # The clock stays in one ten-second window throughout this burst.
                    # Keep the latest action visible without retaining every notification.
                    # Live progress is now separate from immutable history. The
                    # worker assertion above checks the merged public view; the
                    # bounded-write regression owns storage and window coalescing.
                connection.sendall(b"1")
        finally:
            for connection in connections:
                connection.close()
            try:
                output, error = process.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
        assert (process.returncode == 0) == (case not in ("progress error", "progress teardown", "claude error")), output + error
        action = ("test" if case.startswith("progress") else "ci" if case.startswith("ci")
                  else "review" if case.startswith("review") else "read" if case.startswith("read")
                  else "worker" if case.startswith("claude") else "work")
        assert all(activity == {"status": "running", "action": action}
                   for activity in activities), activities
        if case == "claude error":
            log = repo.path / ".git/forge" / f"work-{item}.log"
            assert "error_during_execution" in log.read_text("utf-8")
            assert "Provider connection closed" in log.read_text("utf-8")
    ended, board = row(repo, item)
    assert ended["activity"] == {"status": "idle"}
    assert ended["idle_since"] is not None
    assert all(set(e) == {"time", "item", "line"} for e in board["events"])
    assert len(board["events"]) <= 20
    if case.startswith("review"):
        assert {"time": "2026-10-06T12:00:00+00:00", "item": item,
                "line": "Review clean (first review)"} in board["events"]
    if case == "claude":
        assert board["events"][-1]["line"] == question
