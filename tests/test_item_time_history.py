"""The board and pull request retain rounds and account for elapsed item time."""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

from conftest import machine_cores
from test_close import GREEN, blocked, body, env, finding, report, run  # noqa: F401
from test_close_holds_after_three_blocked_reviews import client_item
from test_close_test_runs_wait_in_line import Close, ONE, SUITE, _fix, _release, _running, _with_test_command
from test_worker import install_claude
from test_last_task_records_story_outcome import github_merge
from test_upgrade_command import Upgrade

STORY = "FIX-WHERE-TIME-WENT"
CATEGORIES = {"building", "own_tests", "reviewing", "fixing_findings", "waiting_for_ci",
              "waiting_in_line", "waiting_for_owner", "nothing_running"}


def row(repo, item):
    result = repo.forge("board", "--json")
    assert result.returncode == 0, result.stderr
    items = json.loads(result.stdout)["items"]
    flat = [child for parent in items for child in parent.get("children", [])] + items
    return next(current for current in flat if current["id"] == item)


def records(repo, filename):
    return [json.loads(line) for line in
            (repo.path / ".git/forge" / filename).read_text("utf-8").splitlines()]


def queued_first_close(env, item, where):
    # The first test command owns the lane until close has visibly joined its line.
    machine_cores(env.repo, 4)
    log = env.tmp / "runs.log"
    held = subprocess.Popen([sys.executable, str(env.repo.bin / "forge"), "test"], cwd=where,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8")
    waiting = None
    try:
        _running(env, log, f"start {where.name}")
        waiting = Close(env, item)
        waiting.until(ONE)
        assert row(env.repo, item)["time_breakdown"]["waiting_in_line"] is not None
    finally:
        (env.tmp / f"release-{where.name}").touch()
        try:
            output, error = held.communicate(timeout=120)
            assert held.returncode == 0, output + error
        finally:
            if held.poll() is None:
                held.kill()
                held.communicate(timeout=30)
            if waiting:
                try:
                    output, error = waiting.process.communicate(timeout=120)
                finally:
                    if waiting.process.poll() is None:
                        waiting.process.kill()
                        waiting.process.communicate(timeout=30)
    assert waiting is not None
    assert waiting.process.returncode == 1, output + error
    assert "The review left serious findings open" in error


@pytest.mark.parametrize("previous", [False], ids=["new-client"])
def test_1_looping_item_retains_findings_ci_give_up_owner_wait_and_pull_request_history(
        env, tmp_path, previous, monkeypatch):
    # Review reports are third-party inputs; Forge itself must retain and classify the history.
    item, where = client_item(env, tmp_path, previous, part=True)
    if not previous:
        # Init starts a prototype; the owner moves its fetched default branch to live.
        live = tmp_path / "live-default"
        remote = env.repo.git("remote", "get-url", "origin")
        env.repo.git("clone", "-q", remote, str(live))
        config = (live / "forge.toml").read_text("utf-8")
        env.commit(live, "forge.toml", config.replace('stage = "prototype"', 'stage = "live"'),
                   "Take the client live")
        env.repo.git("push", "-q", "origin", "main", cwd=live)
        env.repo.git("fetch", "-q", "origin", "main")
        env.repo.git("merge", "--no-edit", "origin/main", cwd=where)
    install_claude(env.repo)
    version = env.repo.forge("--version").stdout.split()[-1]
    suite = env.tmp / "suite.py"
    suite.write_text(SUITE.format(tmp=env.tmp.as_posix()), "utf-8")
    command = f'"{sys.executable}" "{suite}"'
    # Close now restores main's settings; install the coordinator's test command there.
    env.repo.git("merge", "--ff-only", "origin/main")
    Upgrade(env, tmp_path).on_main("forge.toml", f'version = "{version}"\nstage = "live"\nworkers = "claude"\n'
               'test_place = "local"\n'
               'checks = ["tests", "forge-pr-check"]\n'
               'models.lite = { model = "sonnet", effort = "medium" }\n'
               'models.build = { model = "sonnet", effort = "medium" }\n'
               + f'test = {json.dumps(command)}\n')
    env.repo.git("fetch", "-q", "origin", "main")
    env.repo.git("merge", "-X", "theirs", "--no-edit", "origin/main", cwd=where)
    if previous:
        synced = env.repo.forge("sync", cwd=where)
        assert synced.returncode == 0, synced.stderr
        env.commit(where, "app.py", "print('upgraded client configuration')\n")
    for number in (1, 2, 3):
        env.commit(where, "app.py", f"print('round {number}')\n")
        if number == 3:
            # The owner grants one further review after the review stop in round two.
            # Give this earlier choice no elapsed wait; the later stop below owns the 30 seconds.
            first_wait = next(event for event in reversed(records(env.repo, "events.jsonl"))
                              if event["event"] == "owner wait start" and event.get("reason") == "review loop")
            monkeypatch.setenv("FORGE_NOW", first_wait["at"])
            chosen = env.close(item, "--resolve", "more", "--reason", "One more round")
            assert chosen.returncode == 0, chosen.stdout + chosen.stderr
            monkeypatch.delenv("FORGE_NOW")
        worked = env.repo.forge("work", item)
        assert worked.returncode == 0, worked.stdout + worked.stderr
        # Keep the earlier blocker in the extra round; the new P1 is only advice.
        defects = [{**finding("P0", "Basket disappears", "app.py"),
                    "body": "Gain 5, Work 1, Harm 5\nCase: normal use - Saving loses basket contents."}]
        if number == 3:
            defects.append(finding("P1", "Basket loses quantities", "app.py"))
        env.reviews(blocked(*defects))
        if number == 1:
            queued_first_close(env, item, where)
        else:
            closed = env.close(item)
            assert closed.returncode == 1, closed.stdout + closed.stderr
    # The unresolved P0 in the owner's extra round records another stop before review four.
    env.commit(where, "app.py", "print('attempt another review')\n")
    closed = env.close(item)
    assert closed.returncode == 1, closed.stdout + closed.stderr
    assert len(env.review_calls()) == 3
    assert "One more round, split or accept?" in closed.stderr
    held = row(env.repo, item)
    assert set(held["time_breakdown"]) == CATEGORIES
    for category in ("building", "own_tests", "fixing_findings", "waiting_in_line", "waiting_for_owner"):
        assert held["time_breakdown"][category] is not None
    assert [round_["round"] for round_ in held["rounds"]] == [1, 2, 3]
    assert [(round_["new_findings"], round_["repeat_findings"]) for round_ in held["rounds"]] == [
        (1, 0), (0, 1), (1, 1)]
    assert [(round_["findings"][0]["title"], round_["findings"][0]["priority"],
             round_["findings"][0]["file"]) for round_ in held["rounds"]] == [
        ("Basket disappears", "P0", "app.py"),
        ("Basket disappears", "P0", "app.py"),
        ("Basket disappears", "P0", "app.py")]
    assert [(entry["title"], entry["priority"], entry["file"])
            for entry in held["rounds"][-1]["findings"]] == [
        ("Basket disappears", "P0", "app.py"), ("Basket loses quantities", "P1", "app.py")]
    reviews = [event for event in records(env.repo, "events.jsonl")
               if event["item"] == item and event["event"] == "review result"]
    assert [event["findings"][0]["title"] for event in reviews] == [
        "Basket disappears", "Basket disappears", "Basket disappears"]
    assert [entry["title"] for entry in reviews[-1]["findings"]] == [
        "Basket disappears", "Basket loses quantities"]
    assert all(event["findings"][0]["priority"] == "P0"
               and event["findings"][0]["file"] == "app.py" for event in reviews)
    loop_wait = next(event for event in reversed(records(env.repo, "events.jsonl"))
                     if event["event"] == "owner wait start" and event.get("reason") == "review loop")
    # The published hold and the local wait log mark the same start.
    assert f"On hold: {loop_wait['at']}\n" in body(env.gh_calls("pr", "edit")[-1])
    wait_started = datetime.fromisoformat(loop_wait["at"])
    monkeypatch.setenv("FORGE_NOW", (wait_started + timedelta(seconds=30)).isoformat())
    config = env.repo.path / "forge.toml"
    Upgrade(env, tmp_path).on_main("forge.toml", config.read_text("utf-8").replace(
        'test_place = "local"', 'test_place = "ci"'), "Leave accepted changes to CI")
    env.repo.git("fetch", "-q", "origin", "main")
    env.repo.git("merge", "-X", "theirs", "--no-edit", "origin/main", cwd=where)
    env.checks([run("tests", None, "queued"), run("forge-pr-check")])
    # Acceptance in src/forge/close.py must retain the historical commit of a review still on this branch.
    accepted = env.close(item, "--resolve", "accept", "--reason", "The owner accepts this version")
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    accepted = env.close(item)
    assert accepted.returncode == 1, accepted.stdout + accepted.stderr
    assert "queued" in accepted.stderr
    [ended_wait] = [event for event in records(env.repo, "events.jsonl")
                    if event["event"] == "owner wait end" and event.get("wait_id") == loop_wait["id"]]
    assert datetime.fromisoformat(ended_wait["at"]) - wait_started == timedelta(seconds=30)
    monkeypatch.setenv("FORGE_NOW", (wait_started + timedelta(seconds=90)).isoformat())
    waited = row(env.repo, item)
    assert waited["time_breakdown"]["waiting_for_ci"] is not None
    assert waited["time_breakdown"]["waiting_for_owner"] == 30
    monkeypatch.setenv("FORGE_NOW", (wait_started + timedelta(seconds=120)).isoformat())
    assert row(env.repo, item)["time_breakdown"]["waiting_for_owner"] == 30
    assert "waiting for the owner (ongoing)" not in waited["rounds"][-1]["line"]
    assert "gave up" in waited["rounds"][-1]["line"].lower()
    assert "queued" in waited["rounds"][-1]["line"].lower()
    env.checks(GREEN)
    finished = env.close(item)
    assert finished.returncode == 0, finished.stdout + finished.stderr
    current = row(env.repo, item)
    assert len(current["rounds"]) == 3
    events = records(env.repo, "events.jsonl")
    ready_wait = next(event for event in reversed(events) if event["event"] == "owner wait start"
                      and event.get("reason") == "merge")
    assert not any(event["event"] == "owner wait end" and event.get("wait_id") == ready_wait["id"]
                   for event in events)
    assert "ongoing" in current["rounds"][-1]["line"].lower()
    published = body(env.gh_calls("pr", "edit")[-1])
    assert "How it went" in published
    assert "CI gave up queued, then passed" in published
    for round_ in current["rounds"]:
        assert round_["line"] in published
    assert "Basket disappears" in published and "Basket loses quantities" in published
    for host in (".codex", ".claude"):
        guide = (where / host / "skills/forge/run-reference.md").read_text("utf-8")
        for phrase in ("time_breakdown", "rounds", "How it went", "unknown"):
            assert phrase in guide


@pytest.mark.parametrize("status,conclusion,words", [
    ("queued", None, ("gave up", "queued")),
    ("in_progress", None, ("gave up", "running")),
    ("completed", "failure", ("failed",)),
    ("completed", "success", ("passed",)),
])
def test_2_ci_round_distinguishes_giving_up_from_red_tests(env, status, conclusion, words):
    item, _ = env.start_fix(round=1)
    env.checks([run("tests", conclusion, status), run("forge-pr-check")])
    closed = env.close(item)
    assert closed.returncode == (0 if conclusion == "success" else 1), closed.stderr
    timing = [record for record in records(env.repo, "timings.jsonl")
              if record["step"] == "CI wait"][-1]
    assert timing["outcome"] == ("passed" if conclusion == "success" else
                                  "failed" if conclusion == "failure" else
                                  "gave_up_queued" if status == "queued" else "gave_up_running")
    line = row(env.repo, item)["rounds"][-1]["line"].lower()
    for word in words:
        assert word in line


def test_3_real_lane_wait_is_retained_after_the_lane_is_released(env):
    log = _with_test_command(env)
    for name in ("held", "waiting"):
        _fix(env, name)
    held = Close(env, "held")
    waiting = None
    try:
        _running(env, log, "start fix-held")
        waiting = Close(env, "waiting")
        waiting.until(ONE)
        queued = row(env.repo, "waiting")
        assert queued["time_breakdown"]["waiting_in_line"] is not None
    finally:
        _release(env, "held")
        _release(env, "waiting")
        try:
            held.end()
        finally:
            if waiting:
                waiting.end()
    ended = row(env.repo, "waiting")
    assert ended["time_breakdown"]["waiting_in_line"] >= 0
    events = records(env.repo, "events.jsonl")
    lane_events = [event for event in events if event["item"] == "waiting"
                   and event["event"].startswith("lane ")]
    assert {event["event"] for event in lane_events} >= {"lane joined", "lane left"}


def test_4_board_subtracts_nested_tests_and_includes_idle_time_for_tasks_and_fixes(env):
    # Independent timestamps prove arithmetic at the public boundary; real producers are above.
    task, _ = env.start_task()
    fix, _ = env.start_fix()
    top = env.repo.path / ".git/forge"
    top.mkdir(exist_ok=True)
    began = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=60)
    at = lambda seconds: (began + timedelta(seconds=seconds)).isoformat()
    timings, events = [], []
    for item in (task, fix):
        events.extend([
            # A work phase is new lifecycle evidence; run starts alone predate complete recording.
            {"id": item + "-phase", "item": item, "round": 1, "event": "work phase",
             "phase": "building", "at": at(0)},
            {"id": item + "-start", "item": item, "round": 1, "event": "run start",
             "kind": "worker", "at": at(0)},
            {"id": item + "-end", "item": item, "round": 1, "event": "run end",
             "run_id": item + "-start", "kind": "worker", "at": at(20), "outcome": "completed"},
        ])
        timings.extend([
            {"item": item, "round": 1, "step": "worker round", "start": at(0),
             "seconds": 20, "outcome": "completed"},
            {"item": item, "round": 1, "step": "test run", "start": at(5),
             "seconds": 10, "outcome": "passed"},
            {"item": item, "round": 1, "step": "review", "start": at(25),
             "seconds": 5, "outcome": "clean"},
        ])
    (top / "timings.jsonl").write_text("".join(json.dumps(record) + "\n" for record in timings), "utf-8")
    (top / "events.jsonl").write_text("".join(json.dumps(record) + "\n" for record in events), "utf-8")
    for item in (task, fix):
        current = row(env.repo, item)
        assert current["time_breakdown"]["building"] == 10
        assert current["time_breakdown"]["own_tests"] == 10
        assert current["time_breakdown"]["reviewing"] == 5
        assert current["time_breakdown"]["nothing_running"] is None
        assert current["unknown_seconds"] >= 5
        assert current["total_seconds"] >= 60
        assert current["total_seconds"] == pytest.approx(sum(
            value for value in current["time_breakdown"].values() if value is not None) + current["unknown_seconds"], abs=1)
    parent = row(env.repo, "SHOP")
    # RECORD now gives stories a runway derived from their parts without counting overlaps twice.
    assert parent["time_breakdown"]["working"] == 25
    assert "rounds" not in parent


def test_5_legacy_item_without_recorded_times_or_findings_stays_unknown(env):
    item, _ = env.start_fix(round=2)
    current = row(env.repo, item)
    assert current["total_seconds"] is None
    assert set(current["time_breakdown"]) == CATEGORIES
    assert all(value is None for value in current["time_breakdown"].values())
    assert current["rounds"] == []


@pytest.mark.parametrize("legacy", [True], ids=["legacy-finding-details"])
def test_6_an_earlier_round_without_finding_details_leaves_repeat_counts_unknown(env, legacy):
    item, where = env.start_fix(round=2 if legacy else 3)
    top = env.repo.path / ".git/forge"
    top.mkdir(exist_ok=True)
    # This is the earlier release's event: it knew the review was blocked, not its findings.
    if legacy:
        old = {"id": "old-review", "item": item, "round": 1, "event": "review result",
               "at": datetime.now(timezone.utc).isoformat(), "outcome": "blocked"}
        (top / "events.jsonl").write_text(json.dumps(old) + "\n", "utf-8")
    env.reviews({"exit": 0, "report": report(finding("P2", "Use clearer basket copy"))})
    closed = env.close(item)
    assert closed.returncode == 0, closed.stderr
    history = row(env.repo, item)["rounds"]
    # Worker counters survive adoption, but they do not establish absolute review ordinals.
    assert all(round_["round"] is None for round_ in history)
    assert [round_["worker_round"] for round_ in history] == ([1, 2] if legacy else [3])
    for round_ in history:
        assert round_["new_findings"] is None
        assert round_["repeat_findings"] is None
    assert "unknown" in history[0]["line"].lower()
    env.commit(where, "app.py", "print('clearer basket wording')\n")
    repeated = env.close(item)
    assert repeated.returncode == 0, repeated.stderr
    assert len(env.review_calls()) == 2
    later = row(env.repo, item)["rounds"]
    assert len(later) == len(history) + 1
    assert all(round_["round"] is None for round_ in later)
    assert later[-1]["worker_round"] == (2 if legacy else 3)
    # Earlier missing findings cannot erase a repeat we have now observed in two real reviews.
    assert (later[-1]["new_findings"], later[-1]["repeat_findings"]) == (0, 1)


def test_7_fix_squash_merge_keeps_how_it_went_from_the_published_pull_request(env):
    config = env.repo.path / "forge.toml"
    env.commit(env.repo.path, "forge.toml", config.read_text("utf-8") + 'merge = "agent"\n')
    env.repo.git("push", "-q", "origin", "main")
    item, _ = env.start_fix(round=1)
    env.reviews({"exit": 0, "report": report(finding("P2", "Use clearer basket copy"))})
    closed = env.close(item)
    assert closed.returncode == 0, closed.stderr
    published = body(env.gh_calls("pr", "edit")[-1])
    assert "CI passed, then passed" not in published
    github_merge(env, f"fix/{item}")
    # GitHub returns the body Forge really published, then squashes the real pushed branch.
    gh = env.repo.bin / "gh"
    source = gh.read_text("utf-8")
    gh.write_text(source.replace('"isDraft": False', f'"isDraft": False, "body": {published!r}'), "utf-8")
    merged = env.repo.forge("merge", item)
    assert merged.returncode == 0, merged.stderr
    committed = env.repo.git("log", "-1", "--format=%B", "origin/main")
    assert "How it went" in committed
    assert "Use clearer basket copy" in committed
    assert "CI passed, then passed" in committed


def test_8_answering_a_worker_question_keeps_the_owner_wait_in_the_item_history(env, monkeypatch):
    install_claude(env.repo)
    config = env.repo.path / "forge.toml"
    env.commit(env.repo.path, "forge.toml", config.read_text("utf-8")
               + 'models.lite = { model = "sonnet", effort = "medium" }\n')
    env.repo.git("push", "-q", "origin", "main")
    item, _ = env.start_fix()
    question = "Question: May I reuse the existing parser?"
    monkeypatch.setenv("STUB_CLAUDE_RESULT", "\n\n" + question)
    asked = env.repo.forge("work", item)
    assert asked.returncode == 0, asked.stderr
    assert question in asked.stdout
    waiting = row(env.repo, item)
    assert waiting["time_breakdown"]["waiting_for_owner"] is not None
    # Before review, the observed worker turn supplies the visible round number.
    assert waiting["rounds"][0]["round"] == 1
    assert waiting["rounds"][0]["worker_round"] == 1
    question_event = next(event for event in records(env.repo, "events.jsonl")
                          if event["event"] == "worker question")
    monkeypatch.delenv("STUB_CLAUDE_RESULT")
    answered = env.repo.forge("work", item, "--note", "Yes, reuse it")
    assert answered.returncode == 0, answered.stderr
    current = row(env.repo, item)
    assert current["time_breakdown"]["waiting_for_owner"] is not None
    assert "waiting for the owner" in current["rounds"][0]["line"].lower()
    [ended] = [event for event in records(env.repo, "events.jsonl")
               if event["event"] == "owner wait end" and event["wait_id"] == question_event["id"]]
    assert datetime.fromisoformat(ended["at"]) >= datetime.fromisoformat(question_event["at"])


def test_9_closes_without_another_worker_turn_keep_separate_review_rounds(env):
    item, where = env.start("SHOP/T1", "task/SHOP-T1", ".factory/stories/SHOP/tasks/T1.json",
                            {"round": 1}, {"app.py": "print('saved')\n"})
    # Keep two blocked reviews without another worker; the second P0 stops for the owner.
    env.reviews(blocked({**finding("P0", "Basket disappears", "app.py"),
                         "body": "Gain 5, Work 1, Harm 5\nCase: normal use - Saving loses basket contents."}))
    first = env.close(item)
    assert first.returncode == 1, first.stderr
    env.commit(where, "app.py", "print('attempt to keep basket')\n")
    second = env.close(item)
    assert second.returncode == 1, second.stderr
    history = row(env.repo, item)["rounds"]
    assert [round_["round"] for round_ in history] == [1, 2]
    assert [(round_["new_findings"], round_["repeat_findings"]) for round_ in history] == [
        (1, 0), (0, 1)]


def test_10_adopted_item_time_before_its_first_new_log_is_not_invented_as_idle(env):
    began = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=60)
    at = lambda seconds: (began + timedelta(seconds=seconds)).isoformat()
    item, _ = env.start_fix(round=1, steps=[{"step": "start", "at": at(0)}])
    top = env.repo.path / ".git/forge"
    top.mkdir(exist_ok=True)
    events = [
        {"id": "phase", "item": item, "round": 1, "event": "work phase", "phase": "building", "at": at(30)},
        {"id": "build", "item": item, "round": 1, "event": "run start", "kind": "worker", "at": at(30)},
        {"id": "end", "item": item, "round": 1, "event": "run end", "kind": "worker",
         "run_id": "build", "at": at(40), "outcome": "completed"},
        {"id": "resume", "item": item, "round": 1, "event": "run start", "kind": "worker", "at": at(50)},
        {"id": "resume-end", "item": item, "round": 1, "event": "run end", "kind": "worker",
         "run_id": "resume", "at": at(55), "outcome": "completed"},
    ]
    (top / "events.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events), "utf-8")
    current = row(env.repo, item)
    assert current["total_seconds"] >= 60
    assert current["time_breakdown"]["building"] == 15
    # The ten seconds between these older runs have no recorded cause.
    assert current["time_breakdown"]["nothing_running"] is None
    assert current["unknown_seconds"] == pytest.approx(current["total_seconds"] - 15, abs=1)
    accounting = current["item_time"]
    assert accounting["total_seconds"] >= 60
    assert accounting["seconds"] == {
        "own_tests": 0, "waiting_in_line": 0, "waiting_for_ci": 0, "reviewing": 0,
        "cold_read": 0, "building": 15, "waiting_for_answer": 0, "waiting_for_approval": 0,
        "waiting_for_merge": 0, "waiting_for_default_branch": 0,
        "waiting_for_dependency": 0, "between_steps": 0,
        "unmeasured": accounting["total_seconds"] - 15,
    }


@pytest.mark.parametrize("step,outcome,category", [
    ("review", "clean", "reviewing"),
    ("CI wait", "failed", "waiting_for_ci"),
], ids=["review", "legacy-ci-outcome"])
def test_11_merged_item_with_unknown_end_keeps_observed_step_time(env, step, outcome, category):
    item, _ = env.start_fix(round=1, status="merged")
    top = env.repo.path / ".git/forge"
    top.mkdir(exist_ok=True)
    timing = {"item": item, "round": 1, "step": step, "outcome": outcome, "seconds": 5,
              "start": (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()}
    (top / "timings.jsonl").write_text(json.dumps(timing) + "\n", "utf-8")
    current = row(env.repo, item)
    assert current["total_seconds"] is None
    assert current["time_breakdown"][category] == 5
    # Human durations now use plain rounded units; raw JSON category seconds stay unchanged.
    assert "5 seconds" in current["rounds"][0]["line"]
    if step == "CI wait":
        # Earlier releases recorded both red tests and wait exhaustion as failed.
        assert "CI unknown" in current["rounds"][0]["line"]
        assert "CI failed" not in current["rounds"][0]["line"]


def test_29_board_item_time_counts_overlaps_once_and_keeps_finished_totals_stable(env, monkeypatch):
    part, part_tree = env.start_task()
    second_part, second_tree = env.start_task("T2")
    fix, fix_tree = env.start_fix()
    top = env.repo.path / ".git/forge"
    top.mkdir(exist_ok=True)
    began = datetime(2026, 10, 4, 10, 0, tzinfo=timezone.utc)
    finished = began + timedelta(seconds=30)
    monkeypatch.setenv("FORGE_NOW", finished.isoformat())
    def at(seconds):
        return (began + timedelta(seconds=seconds)).isoformat()

    events, timings = [], []
    for item, tree in ((part, part_tree), (second_part, second_tree), (fix, fix_tree)):
        if "/" in item:
            key, task = item.split("/")
            state_path = f".factory/stories/{key}/tasks/{task}.json"
        else:
            state_path = f".factory/fixes/{item}.json"
        state = json.loads((tree / state_path).read_text("utf-8"))
        state.update(status="done", finished=at(30), accounting_since=at(0), steps=[{"step": "start", "at": at(0)}])
        env.commit(tree, state_path, json.dumps(state), "Record completion")
        is_staggered_part = item == second_part
        worker_start, worker_end = (10, 30) if is_staggered_part else (0, 20)
        test_start, test_end = (10, 20) if is_staggered_part else (5, 15)
        events.extend([
            {"id": item + "-phase", "item": item, "round": 1, "event": "work phase",
             "phase": "building", "at": at(worker_start)},
            {"id": item + "-start", "item": item, "round": 1, "event": "run start",
             "kind": "worker", "at": at(worker_start)},
            {"id": item + "-end", "item": item, "round": 1, "event": "run end",
             "run_id": item + "-start", "kind": "worker", "at": at(worker_end), "outcome": "completed"},
            {"id": item + "-finished", "item": item, "event": "item finished", "at": at(30)},
        ])
        timings.extend([
            {"item": item, "round": 1, "step": "worker round", "start": at(worker_start),
             "seconds": worker_end - worker_start, "outcome": "completed"},
            {"item": item, "round": 1, "step": "test run", "start": at(test_start),
             "seconds": test_end - test_start, "outcome": "passed"},
        ])
        if not is_staggered_part:
            timings.append({"item": item, "round": 1, "step": "review", "start": at(25),
                            "seconds": 5, "outcome": "clean"})
    (top / "timings.jsonl").write_text("".join(json.dumps(record) + "\n" for record in timings), "utf-8")
    (top / "events.jsonl").write_text("".join(json.dumps(record) + "\n" for record in events), "utf-8")

    expected = {
        "own_tests": 10, "waiting_in_line": 0, "waiting_for_ci": 0, "reviewing": 5,
        "cold_read": 0, "building": 10, "waiting_for_answer": 0, "waiting_for_approval": 0,
        "waiting_for_merge": 0, "waiting_for_default_branch": 0, "waiting_for_dependency": 0,
        "between_steps": 5, "unmeasured": 0,
    }
    staggered = {**expected, "own_tests": 10, "reviewing": 0, "building": 10,
                 "between_steps": 0, "unmeasured": 10}
    assert row(env.repo, part)["item_time"] == {"total_seconds": 30, "seconds": expected}
    assert row(env.repo, second_part)["item_time"] == {"total_seconds": 30, "seconds": staggered}
    assert row(env.repo, fix)["item_time"] == {"total_seconds": 30, "seconds": expected}
    story = {**expected, "own_tests": 15, "building": 10, "between_steps": 0}
    assert row(env.repo, "SHOP")["item_time"] == {"total_seconds": 30, "seconds": story}

    monkeypatch.setenv("FORGE_NOW", (finished + timedelta(minutes=5)).isoformat())
    assert row(env.repo, fix)["item_time"] == {"total_seconds": 30, "seconds": expected}


def test_30_event_cleanup_and_live_lanes_ignore_import_order(tmp_path):
    """Fresh-process event API works without prior machine/doctor imports and cleans lowercase fixes."""
    import os
    from pathlib import Path

    top = tmp_path / "repo"
    top.mkdir()
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(top)], check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=top, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=top, check=True)
    (top / ".factory/fixes").mkdir(parents=True)
    (top / ".factory/fixes/fix-login.json").write_text(json.dumps({"status": "merged"}), "utf-8")
    subprocess.run(["git", "add", "-A"], cwd=top, check=True)
    subprocess.run(["git", "commit", "-qm", "Land lowercase fix"], cwd=top, check=True)
    subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=top, check=True)
    subprocess.run(["git", "push", "-q", "origin", "main"], cwd=top, check=True)

    config_home = tmp_path / "config"
    forge_cfg = config_home / "forge"
    forge_cfg.mkdir(parents=True)
    data_home = tmp_path / "data"
    data_home.mkdir()
    forge_dir = top / ".git/forge"
    forge_dir.mkdir(parents=True)
    (forge_dir / "work-fix-login.log").write_text("old log\n", "utf-8")
    (forge_dir / "review-fix-login.json").write_text("{}\n", "utf-8")
    (forge_dir / "test-results-fix-work.txt").write_text("ok\n", "utf-8")

    # Run a fresh Python process that never imports machine or doctor.
    src = str(Path(__file__).resolve().parents[1] / "src")
    script = f"""
import json, os, sys
from pathlib import Path
from forge import repo
from forge.workflows import event_log, item_time

assert "forge.workflows.machine" not in sys.modules
assert "forge.workflows.doctor" not in sys.modules

top = Path({json.dumps(top.as_posix())})
root = event_log.main_checkout(top).as_posix()
runs_path = Path({json.dumps((forge_cfg / "agent-runs.json").as_posix())})
runs_path.write_text(json.dumps([
    {{
        "id": "lane-test-1",
        "run_id": "run-test-1",
        "kind": "test",
        "item": "fix-live",
        "repo_root": root,
        "checkout_root": top.as_posix(),
        "process": {{"pid": os.getpid()}},
        "forge": {{"pid": os.getpid()}},
        "started_at": "2026-12-01T00:00:00+00:00",
    }},
    {{
        "id": "lane-work-1",
        "kind": "work",
        "native": True,
        "round": 1,
        "item": "fix-work",
        "repo_root": root,
        "checkout_root": top.as_posix(),
        "process": {{"pid": os.getpid()}},
        "forge": {{"pid": os.getpid()}},
        "started_at": "2026-12-01T00:00:00+00:00",
    }},
]), "utf-8")

event_log.append(top, {{
    "id": "run-test-1",
    "item": "fix-live",
    "event": "run start",
    "kind": "test",
    "at": "2026-12-01T00:00:01+00:00",
    "process": {{"pid": 99999999}},
}})
assert "lane-test-1" in item_time.live_lanes(top)
rows = event_log.read(top)
assert not any(r.get("event") == "run end" and r.get("run_id") == "run-test-1" and r.get("end_known") is False for r in rows)

repo.record_event(top, "fix-work", "item finished")
remaining = json.loads(runs_path.read_text("utf-8"))
assert [entry["id"] for entry in remaining] == ["lane-test-1"]
assert not (top / ".git/forge/test-results-fix-work.txt").exists()
events = [json.loads(line) for line in (top / ".git/forge/events.jsonl").read_text("utf-8").splitlines()]
assert any(e.get("event") == "lane left" and e.get("lane_id") == "lane-work-1" for e in events)
"""
    env = {
        **os.environ,
        "PYTHONPATH": src,
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(config_home),
        "XDG_DATA_HOME": str(data_home),
        "APPDATA": str(config_home),
    }
    done = subprocess.run([sys.executable, "-c", script], cwd=top, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr

    # Lowercase fix records on the landed branch trigger fallback cleanup even with no finish event.
    cleanup = subprocess.run(
        [sys.executable, "-c", "\n".join([
            "from pathlib import Path",
            "from forge.workflows import doctor, event_log",
            f"top = Path({json.dumps(top.as_posix())})",
            'assert event_log.STATE.fullmatch(".factory/fixes/fix-login.json")',
            "doctor.retain_local(top)",
            'assert not (top / ".git/forge/work-fix-login.log").exists()',
            'assert not (top / ".git/forge/review-fix-login.json").exists()',
        ])],
        cwd=top,
        env=env,
        capture_output=True,
        text=True,
    )
    assert cleanup.returncode == 0, cleanup.stdout + cleanup.stderr


def test_31_large_folded_token_total_survives_fresh_clone_and_refresh(env):
    """Plan read note 5: 15 attempts x 23M cached tokens = 345M (> 10-year duration limit) survive
    compaction, fresh clone, and repeat refresh without double-counting or rejecting the record."""
    import os
    from pathlib import Path

    item = "large-tokens"
    clone = env.tmp / "fresh-large-clone"
    env.repo.git("clone", "-q", env.repo.git("remote", "get-url", "origin"), str(clone))
    src = str(Path(__file__).resolve().parents[1] / "src")
    script = f"""
import json, re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from forge.workflows import run_usage, time_records

top = Path({json.dumps(env.repo.path.as_posix())})
clone = Path({json.dumps(clone.as_posix())})
item = {json.dumps(item)}
logs = top / ".git/forge"
logs.mkdir(parents=True, exist_ok=True)
began = datetime(2026, 10, 15, 10, 0, tzinfo=timezone.utc)
events_path = logs / "events.jsonl"
timings_path = logs / "timings.jsonl"
events_path.write_text("", "utf-8")
timings_rows = []

for i in range(15):
    started = began + timedelta(seconds=i * 10)
    ended = started + timedelta(seconds=3)
    run_ended = ended + timedelta(seconds=2)
    at = started.isoformat()
    end_at = ended.isoformat()
    run_end_at = run_ended.isoformat()
    run_id = f"run-{{i}}"
    with events_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({{"id": run_id, "item": item, "round": i + 1, "event": "run start", "kind": "work", "at": at, "model": "claude-sonnet-5-6"}}) + "\\n")
        handle.write(json.dumps({{"id": f"end-{{i}}", "run_id": run_id, "item": item, "round": i + 1, "event": "run end", "kind": "work", "at": run_end_at, "outcome": "ok", "model": "claude-sonnet-5-6", "input_tokens": 23_000_000, "cached_input_tokens": 23_000_000, "output_tokens": 0}}) + "\\n")
    receipt = run_usage.build_receipt(
        item, "build", attempt_id=f"large-{{i}}", run_id=run_id,
        model="claude-sonnet-5-6", billing="api_key",
        started_at=at, ended_at=end_at, duration_seconds=2.5, status="completed",
        tokens={{"cache_read_tokens": 23_000_000}},
    )
    run_usage.record_attempt(top, receipt, round_number=i + 1)
    review_event = {{
        "id": f"rev-{{i}}", "item": item, "round": i + 1, "event": "review result",
        "at": end_at, "outcome": "blocked", "review_round": i + 1,
        "findings": [{{"priority": "P2", "title": f"Note {{i}}-{{j}} " + "x" * 180, "file": "app.py"}} for j in range(6)],
    }}
    with events_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(review_event) + "\\n")
    timings_rows.append({{"item": item, "round": i + 1, "step": "review", "start": end_at, "seconds": 5, "outcome": "blocked"}})
timings_path.write_text("".join(json.dumps(r) + "\\n" for r in timings_rows), "utf-8")

state = {{"status": "open", "round": 15, "steps": [{{"step": "start", "at": began.isoformat()}}]}}
history = time_records.how_it_went(top, item, state)
published = f"<!-- forge:begin -->\\n{{history}}\\n<!-- forge:end -->"
assert "345,000,000" in published
assert "$34.50 estimated API cost" in published

# Fresh clone with NO local .git/forge/ logs reads the folded record cleanly (even with surviving run end rows).
parsed = time_records.view_body(published)
assert parsed, "Folded record with 345M cached tokens must remain readable"
assert parsed.get("summary"), "Compaction should have folded earlier history into summary"
assert any(e.get("event") == "run end" for e in parsed.get("events", [])), "Unfolded latest round must keep run end rows"
group = parsed["summary"]["usage"]["groups"][0]
assert group["attempts"] == 15
assert group["unknown_attempts"] == 0
assert group["duration_seconds"] == 37.5
assert group["tokens"]["cache_read_tokens"] == 345_000_000
expected_reviewing = parsed["summary"]["time_breakdown"]["reviewing"]
assert expected_reviewing > 0

# Refresh from the fresh clone (no local logs) must NOT recount surviving run end rows as legacy attempts.
clone_refreshed = time_records.refresh_record(clone, item, state, published)
assert "345,000,000" in clone_refreshed
assert "$34.50 estimated API cost" in clone_refreshed
clone_parsed = time_records.view_body(clone_refreshed)
assert len(clone_parsed["summary"]["usage"]["groups"]) == 1
assert clone_parsed["summary"]["usage"]["groups"][0]["tokens"]["cache_read_tokens"] == 345_000_000
assert clone_parsed["summary"]["usage"]["groups"][0]["attempts"] == 15
assert clone_parsed["summary"]["usage"]["groups"][0]["unknown_attempts"] == 0
assert clone_parsed["summary"]["time_breakdown"]["reviewing"] == expected_reviewing

# Refresh TWICE from the original checkout WITH all 15 local events must not double-count unfolded receipts.
local_refreshed_1 = time_records.refresh_record(top, item, state, published)
local_refreshed_2 = time_records.refresh_record(top, item, state, local_refreshed_1)
for refreshed in (local_refreshed_1, local_refreshed_2):
    assert "345,000,000" in refreshed
    assert "$34.50 estimated API cost" in refreshed
    local_parsed = time_records.view_body(refreshed)
    assert len(local_parsed["summary"]["usage"]["groups"]) == 1
    assert local_parsed["summary"]["usage"]["groups"][0]["tokens"]["cache_read_tokens"] == 345_000_000
    assert local_parsed["summary"]["usage"]["groups"][0]["attempts"] == 15

# Backward reading: an older-release record with legacy run-end tokens + one run without counts.
legacy_old_record = {{
    "events": [
        {{"id": "old-1", "run_id": "old-run-1", "item": "legacy-old", "round": 1, "event": "run end",
          "kind": "work", "at": began.isoformat(), "outcome": "ok", "model": "claude-sonnet-5-6",
          "input_tokens": 1200, "cached_input_tokens": 400, "output_tokens": 300}},
        {{"id": "old-2", "run_id": "old-run-2", "item": "legacy-old", "round": 2, "event": "run end",
          "kind": "work", "at": (began + timedelta(seconds=20)).isoformat(), "outcome": "ok",
          "model": "claude-sonnet-5-6"}},
    ],
    "timings": [],
    "state": {{"status": "open", "steps": [{{"step": "start", "at": began.isoformat()}}]}},
    "summary": None,
}}
legacy_old_body = (
    "<!-- forge:begin -->\\n## How it went\\n<!-- forge:time-record "
    + json.dumps(legacy_old_record, separators=(",", ":"))
    + " -->\\n<!-- forge:end -->"
)
legacy_old_refreshed = time_records.refresh_record(clone, "legacy-old", {{"status": "open"}}, legacy_old_body)
assert "Build tokens: input 1,200 (cached 400), output 300; 1 of 2 runs reported tokens" in legacy_old_refreshed
# Refreshing the migrated older record a second time preserves exact totals without recounting.
legacy_old_refreshed_2 = time_records.refresh_record(clone, "legacy-old", {{"status": "open"}}, legacy_old_refreshed)
assert "Build tokens: input 1,200 (cached 400), output 300; 1 of 2 runs reported tokens" in legacy_old_refreshed_2

# Non-token fields remain bounded by the ten-year duration limit.
tampered = re.sub(r'"total_seconds":[0-9.]+', '"total_seconds":345000000', published, count=1)
assert tampered != published
assert time_records.view_body(tampered) == {{}}

# A folded legacy record with no usage denominator shows incomplete historical coverage.
raw = json.loads(re.search(r"<!-- forge:time-record (\\{{.*?\\}}) -->", published, re.S)[1])
raw["summary"].pop("usage", None)
legacy_body = re.sub(
    r"<!-- forge:time-record \\{{.*?\\}} -->",
    lambda _: "<!-- forge:time-record " + json.dumps(raw, separators=(",", ":")) + " -->",
    published,
    count=1,
    flags=re.S,
)
legacy_refreshed = time_records.refresh_record(clone, item, state, legacy_body)
assert "earlier history is incomplete" in legacy_refreshed or "Cost: unavailable" in legacy_refreshed
assert time_records.view_body(legacy_refreshed)["summary"]["usage"]["incomplete_history"] is True
"""
    done = subprocess.run(
        [sys.executable, "-c", script],
        cwd=env.repo.path,
        env={**os.environ, "PYTHONPATH": src},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout + done.stderr
