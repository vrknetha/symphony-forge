"""Workflow concurrency requests cancellation, but GitHub rechecks each running job."""
import re

import pytest

from test_ci_cancels_superseded_pull_request_runs import assert_pr_concurrency
from test_fix_gate_on_split_checks import check_gate, jobs
from test_fix_new_repos_get_claude_as_their_worker_by import _new_repo
from workflow_expression import expression

STORY = "FIX-GITHUB-ACTIONS-KEEPS-SUPERSEDED-PULL-REQ"


@pytest.mark.platform
def test_1_new_push_cancels_groups_and_failed_groups_fail_the_summary(repo, gh, tmp_path):
    version = repo.forge("--version").stdout.split()[-1]
    client = _new_repo(repo, gh, tmp_path, f'version = "{version}"\ngroups = 2\n'
                       'test = "vitest run --shard={group}/{groups}"\n'
                       'checks = ["tests", "forge-pr-check"]\n')
    initialized = repo.forge("init", "--actions", "yes", cwd=client)
    assert initialized.returncode == 0, initialized.stderr
    workflow = (client / ".github/workflows/forge.yml").read_text("utf-8")
    assert_pr_concurrency(workflow)
    emitted = jobs(workflow)
    condition = re.search(r"^    if: (.+)$", emitted["tests"], re.M)[1]
    guard = "${{ " + condition + " }}"
    assert expression(guard, event_name="pull_request")
    for parent_conclusion in ("", "success", "failure"):
        assert not expression(guard, event_name="pull_request", reuse="true",
                              parent_conclusion=parent_conclusion)
    assert expression(guard, event_name="merge_group", reuse="true")
    assert expression(guard, event_name="push", reuse="true", **{"event.deleted": False})
    assert not expression(guard, event_name="pull_request", cancelled=True)

    # Without a status function, GitHub implicitly requires successful dependencies.
    summary = re.search(r"^    if: (.+)$", emitted["tests-passed"], re.M)[1]
    assert "always()" in summary or "cancelled()" in summary
    assert expression("${{ " + summary + " }}", event_name="pull_request")
    check_gate(workflow)
