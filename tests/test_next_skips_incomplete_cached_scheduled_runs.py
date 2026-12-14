"""Rule: next skips a cached failed run without a workflow name and reports the other failures."""

import json

import pytest

from test_setup import _fresh_client

STORY = "forge-next-still-crashes-while-building"


@pytest.mark.platform
def test_1_next_skips_incomplete_cached_scheduled_runs(repo, gh, tmp_path, monkeypatch):
    client, made = _fresh_client(repo, gh, tmp_path)
    assert made.returncode == 0, made.stdout + made.stderr
    monkeypatch.setenv("FORGE_NOW", "2030-01-01T10:00:00+00:00")
    gh.respond("api", "repos/{owner}/{repo}/actions/runs", stdout=json.dumps({"workflow_runs": [
        {"id": 1, "workflow_id": 1, "name": "Nightly checks", "conclusion": "failure",
         "path": ".github/workflows/nightly.yml"},
    ]}))
    gh.respond("run", "view", "1", "--log-failed", stdout="Nightly jobs\tRun tests\tx")
    initial = repo.forge("next", cwd=client)
    assert initial.returncode == 0, initial.stderr

    cache, = (client / ".git" / "forge").glob("failed-runs-*-cache.json")
    saved = json.loads(cache.read_text(encoding="utf-8"))
    incomplete = {**saved["data"][0], "file": "incomplete.yml"}
    del incomplete["workflow"]
    saved["data"].insert(0, incomplete)
    cache.write_text(json.dumps(saved), encoding="utf-8")
    gh.respond("api", "repos/{owner}/{repo}/actions/runs", exit=1)

    report = repo.forge("next", cwd=client)
    assert report.returncode == 0, report.stderr
    assert "The latest scheduled Nightly checks (nightly.yml) run on main failed in: Nightly jobs." in report.stdout
    assert "incomplete.yml" not in report.stdout
