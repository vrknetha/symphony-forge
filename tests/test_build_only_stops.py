import json
from pathlib import Path

import pytest

from test_close import GREEN, env, run  # noqa: F401  # pytest registers env here
from test_land import ITEM, RUNS, _runs, _workers
from test_runner_answers_builder_questions import _configure_ask
from test_runner_moves_approved_work_to_merge import (
    _install_multi_gh,
    _runner_exited,
    _runner_log,
    _start_runner_fix,
    _wait_for,
    runner_cleanup,  # noqa: F401  # cleans up detached runner children
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier, _notices
from test_worker import calls

STORY = "FIX-BUILD-ONLY-LAND-REPORTS-PROGRESS-EVEN-WH"


@pytest.mark.platform
@pytest.mark.parametrize("question", ["Question: Which greeting should I use?", ""], ids=["question", "empty"])
def test_1_build_only_reports_the_question_or_stops_after_one_empty_round(env, tmp_path, monkeypatch, question):
    repo = env.repo
    repo.enable_claude_sdk()
    _install_multi_gh(env, tmp_path)
    _configure_ask(env)
    notices = _install_notifier(env)
    started = repo.forge("fix", "start", "Greet readers", "--slug", ITEM, "--done", "Add a greeting")
    assert started.returncode == 0, started.stderr
    record = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1]) / f".factory/fixes/{ITEM}.json"
    record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "scope": [f"{ITEM}.txt"]}), "utf-8")
    _start_runner_fix(env, "ready-pr", "ready.md")
    closed = env.close("ready-pr")
    assert closed.returncode == 0 and "Ready: ready-pr " in closed.stdout, closed.stdout + closed.stderr

    head = repo.git("rev-parse", "origin/fix/ready-pr")
    route = f"/commits/{head}/check-runs"
    previous = env.gh_calls(*RUNS, path=route)
    env.gh.respond(*previous[-1], stdout=_runs([run("tests", None, "in_progress"), *GREEN[1:]])[0])
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "180")
    monkeypatch.setenv("FORGE_CHECKS_POLL", "0.5")
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("STUB_CLAUDE_RESULT", question or "Finished without changes.")
    if question:
        # Leave work so a second build cannot rescue a missed question.
        monkeypatch.setenv("STUB_CLAUDE_LEAVE", "greeting.txt")
        monkeypatch.setenv("STUB_CLAUDE_COMMIT_FROM", "1")
    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert repo.forge("lanes").returncode == 0

    _wait_for(lambda: len(env.gh_calls(*RUNS, path=route)) > len(previous) and
              (_notices(notices) or len(_workers(env)) > 1),
              timeout=45, detail=lambda: _runner_log(env))
    assert len(_workers(env)) == 1, _runner_log(env)
    assert not (repo.bin / "merged-fix-ready-pr").exists()
    message = question or "The build round did not finish. The worker left no committed work."
    notice = " ".join(_notices(notices)[0])
    assert message in notice, notice
    if question:
        assert any(question in call["prompt"] for call in calls(repo.bin / "claude-calls.jsonl"))
    else:
        assert f"Next: forge work {ITEM}" in notice

    env.gh.respond(*previous[-1], stdout=_runs(GREEN)[0])
    _wait_for(lambda: _runner_exited(tmp_path), timeout=90, detail=lambda: _runner_log(env))
    assert (repo.bin / "merged-fix-ready-pr").exists()
    assert len(_workers(env)) == 1, _runner_log(env)
