"""The generated review step shows the reason for a failed required check."""
import os
import subprocess

import pytest

from test_close import env  # noqa: F401
from test_close_keeps_reviews_for_unchanged_branch_diffs import client
from test_runner_without_gh import read_job

STORY = "the-pull-request-check-sends-its-error-m"


@pytest.mark.platform
@pytest.mark.skipif(os.name == "nt", reason="The trusted workflow runs in bash on Linux")
def test_1_failed_pull_request_check_shows_reason_and_posts_failure(env, tmp_path):
    client(env, False)
    repo = env.repo
    base = repo.git("rev-parse", "main")
    workflow = repo.git("show", "main:.github/workflows/forge-review.yml")
    job = workflow.split("\n  forge-pr-check:\n", 1)[1]
    _, steps = read_job(job.split("\n  review-merge-group:\n", 1)[0])
    review = next(step for step in steps if step.get("id") == "review")
    report = next(step for step in steps if step.get("name") == "Report review status")

    repo.git("checkout", "-qb", "feature/readme")
    env.commit(repo.path, "README.md", "# An outside change\n")
    head = repo.git("rev-parse", "HEAD")
    endpoint = f"repos/example/client/statuses/{head}"
    env.gh.respond("api", "repos/example/client/actions/runs/123/jobs",
                   stdout="https://github.com/example/client/actions/runs/123/job/456")
    env.gh.respond("api", "--method", "POST", endpoint, stdout="{}")
    variables = dict(os.environ, BASE_SHA=base, HEAD_SHA=head, HEAD_REF="feature/readme",
                     GH_TOKEN="test-token", GITHUB_REPOSITORY="example/client", GITHUB_RUN_ID="123",
                     RUNNER_TEMP=str(tmp_path), GITHUB_OUTPUT=str(tmp_path / "outputs"))
    shell = ["bash", "-e", "-o", "pipefail", "-c"]
    checked = subprocess.run([*shell, review["run"]], cwd=repo.path, env=variables,
                             capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert checked.returncode == 1, checked.stdout + checked.stderr
    assert "This branch was not started by Forge" in checked.stdout + checked.stderr

    reported = subprocess.run([*shell, report["run"]], cwd=repo.path,
                              env=dict(variables, REVIEW_OUTCOME="failure", REVIEW_PENDING=""),
                              capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert reported.returncode == 1, reported.stdout + reported.stderr
    [posted] = env.gh_calls("api", "--method", "POST", endpoint)
    assert "context=forge-pr-check" in posted and "state=failure" in posted
