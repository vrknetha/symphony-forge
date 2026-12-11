"""A run reference in a fix cannot override the current full-suite result."""
import base64
import json
import os
import subprocess

import pytest

from test_setup import _fresh_client
from test_runner_without_gh import github, read_job  # noqa: F401
from test_testplace_workflow import _jobs

STORY = "full-run-repair-reference"
pytestmark = pytest.mark.platform


@pytest.mark.skipif(os.name == "nt", reason="The generated launch step uses bash")
def test_1_a_fix_that_cites_an_old_failed_run_does_not_restart_a_green_suite(repo, gh, github, tmp_path):
    # Real fix start and Git merge produce the record. The API fixture only serves
    # that blob and records requests from the generated step.
    server, calls, answers = github
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    path = client / ".github/workflows/forge-review.yml"
    job = "launch-full-suite"
    assert job in _jobs(path.read_text("utf-8"))
    slug = "notes"
    why = "The release notes check failed in GitHub run 123"
    done = "The check passes again"
    started = repo.forge("fix", "start", why, "--done", done, "--kind", "mechanical",
                         "--slug", slug, cwd=client)
    assert started.returncode == 0, started.stdout + started.stderr
    branch = f"fix/{slug}"
    merged = tmp_path / "github-merge"
    repo.git("clone", "-q", str(client), str(merged))
    repo.git("merge", "--no-ff", "-m", "Merge repair in GitHub", f"origin/{branch}", cwd=merged)
    sha = repo.git("rev-parse", "HEAD", cwd=merged)
    record = repo.git("show", f"{sha}:.factory/fixes/{slug}.json", cwd=merged)

    _, steps = read_job(_jobs(path.read_text("utf-8"))[job])
    [step] = [step for step in steps if "run" in step]
    event_file = tmp_path / "event.json"
    pr = {"merged_at": "2026-12-03T00:00:00Z", "merge_commit_sha": sha,
          "head": {"ref": branch, "repo": {"id": 7}},
          "base": {"ref": "main", "repo": {"id": 7}}}
    event = {"ref": "refs/heads/main", "after": sha,
             "repository": {"id": 7, "default_branch": "main"}}
    env = {**os.environ, **step["env"], "GH_TOKEN": "test-token", "GITHUB_API_URL": server,
           "FULL_WORKFLOW": json.loads(step["env"]["FULL_WORKFLOW"]),
           "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "acme/shop",
           "GITHUB_EVENT_PATH": str(event_file)}
    record_path = f"/repos/acme/shop/contents/.factory/fixes/{slug}.json"
    answers[record_path] = {"encoding": "base64", "content": base64.b64encode(record.encode()).decode()}
    answers[f"/repos/acme/shop/commits/{sha}/pulls"] = [pr]

    failed = {"id": 123, "event": "schedule", "conclusion": "failure", "head_branch": "main",
              "path": ".github/workflows/forge.yml", "created_at": "2026-12-02T00:00:00Z"}
    answers["/repos/acme/shop/actions/runs/123"] = failed
    answers["/repos/acme/shop/actions/workflows/forge.yml/runs"] = {
        "workflow_runs": [failed, {**failed, "id": 124, "conclusion": "success",
                                   "created_at": "2026-12-02T01:00:00Z"}]}
    answers["/repos/acme/shop/actions/workflows/forge.yml/dispatches"] = {
        "html_url": "https://github.com/acme/shop/actions/runs/789"}
    event_file.write_text(json.dumps(event), encoding="utf-8")
    result = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=client,
                            env={**env, "GITHUB_RUN_ATTEMPT": "1"},
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not any(method == "POST" for method, _, _, _ in calls)
