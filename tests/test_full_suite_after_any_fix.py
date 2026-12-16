"""A merged fix restarts a failed full suite even without a run reference."""
import base64
import json
import os
import subprocess

import pytest

from test_runner_without_gh import github, read_job  # noqa: F401
from test_setup import _fresh_client
from test_testplace_workflow import _jobs

STORY = "forge-skips-the-rerun-when-a-merged-fix"
pytestmark = [pytest.mark.platform,
              pytest.mark.skipif(os.name == "nt", reason="The generated launch step uses bash")]


def test_1_any_merged_fix_restarts_the_failed_default_branch_suite(repo, gh, github, tmp_path):
    server, calls, answers = github
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    generated = (client / ".github/workflows/forge-review.yml").read_text("utf-8")
    _, steps = read_job(_jobs(generated)["launch-full-suite"])
    [step] = [step for step in steps if "run" in step]
    started = repo.forge("fix", "start", "The sample settings are wrong",
                         "--done", "The sample settings match the defaults", "--kind", "mechanical",
                         "--slug", "sample-settings", cwd=client)
    assert started.returncode == 0, started.stdout + started.stderr
    merged = tmp_path / "merged"
    repo.git("clone", "-q", "--branch", "main", str(client), str(merged))
    repo.git("merge", "--no-ff", "-m", "Merge the settings fix", "origin/fix/sample-settings", cwd=merged)
    sha = repo.git("rev-parse", "HEAD", cwd=merged)
    record = repo.git("show", f"{sha}:.factory/fixes/sample-settings.json", cwd=merged)
    api = "/repos/acme/shop"
    answers[f"{api}/contents/.factory/fixes/sample-settings.json"] = {
        "content": base64.b64encode(record.encode()).decode()}
    answers[f"{api}/commits/{sha}/pulls"] = [{
        "merged_at": "2030-01-02T00:00:00Z", "merge_commit_sha": sha,
        "head": {"ref": "fix/sample-settings", "repo": {"id": 7}}, "base": {"ref": "main"}}]
    workflow = f"{api}/actions/workflows/forge.yml"
    dispatch = f"{workflow}/dispatches"
    answers[dispatch] = {"html_url": "https://github.com/acme/shop/actions/runs/99"}
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"ref": "refs/heads/main", "after": sha,
                                 "repository": {"id": 7, "default_branch": "main"}}), encoding="utf-8")

    failed = {"id": 97, "conclusion": "failure", "created_at": "2030-01-01T01:00:00Z"}
    answers[f"{workflow}/runs"] = {"workflow_runs": [failed]}
    result = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=client,
                            env={**os.environ, "GH_TOKEN": "test-token",
                                 "FULL_WORKFLOW": json.loads(step["env"]["FULL_WORKFLOW"]),
                                 "GITHUB_API_URL": server, "GITHUB_REPOSITORY": "acme/shop",
                                 "GITHUB_RUN_ATTEMPT": "1", "GITHUB_EVENT_PATH": str(event)},
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert [(path, json.loads(body)["ref"]) for method, path, _, body in calls
            if method == "POST"] == [(dispatch, "main")]
