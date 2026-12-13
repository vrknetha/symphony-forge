import json

import pytest

from test_close import env  # noqa: F401  # pytest registers the imported fixture
from test_land import ITEM, _fix, _workers

STORY = "FIX-BUILD-ONLY-LAND-REPORTS-PROGRESS-EVEN-WH"


@pytest.mark.parametrize("question", ["Question: Which greeting should I use?", ""])
def test_1_build_only_reports_the_question_or_stops_after_one_empty_round(env, tmp_path, monkeypatch, question):
    env.repo.enable_claude_sdk()
    _fix(env)
    monkeypatch.setenv("STUB_CLAUDE_RESULT", question or "Finished without changes.")
    monkeypatch.setenv("FORGE_RUNNER", "1")
    monkeypatch.setenv("_FORGE_LAND_BUILD_ONLY", ITEM)
    result = tmp_path / "land.result"
    monkeypatch.setenv("_FORGE_LAND_RESULT", json.dumps([str(result), ITEM]))

    done = env.repo.forge("land", ITEM)
    assert len(_workers(env)) == 1, done.stdout + done.stderr
    outcome = json.loads(result.read_text("utf-8"))
    assert "owner" in outcome and ("question" if question else "refusal") in outcome, outcome
    assert done.returncode != 0, done.stdout
    if question:
        assert question in outcome
        assert "The worker is waiting for an answer:" in done.stderr
        assert question in done.stderr
    else:
        assert "The build round did not finish. The worker left no committed work." in done.stderr
        assert f"Next: forge work {ITEM}" in done.stderr
