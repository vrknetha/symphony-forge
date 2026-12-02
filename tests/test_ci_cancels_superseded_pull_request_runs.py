"""Workflow settings retire superseded PR runs without cancelling other work.

This is the configuration contract consumed by GitHub, checked on shipped output.
Previously workflows queued every commit without retiring the replaced run.
"""
import re
import shutil
import subprocess
import sys

import pytest

from conftest import FORGE_SHIM, ROOT, _install
from test_ci_limits_pull_requests_to_linux import expression
from test_setup import _fresh_client, _version

STORY = "FIX-CI-CANCEL-SUPERSEDED"


def assert_pr_concurrency(workflow, *, runs_on_close):
    block = re.search(r"^concurrency:\n((?:  .+\n)+)", workflow, re.M)
    assert block, "Missing workflow-level concurrency"
    settings = dict(line.strip().split(": ", 1) for line in block[1].splitlines())
    def run(event, run_id, number=None, action=None, name="forge"):
        github = {"workflow": name, "event_name": event, "run_id": run_id,
                  "event.pull_request.number": number, "event.action": action}
        group = re.sub(r"\$\{\{.+?\}\}", lambda part: str(expression(part[0], **github)),
                       settings["group"])
        return group, bool(expression(settings["cancel-in-progress"], **github))

    pr, cancel_pr = run("pull_request", 1, 7, "synchronize")
    target, cancel_target = run("pull_request_target", 2, 7, "synchronize")
    assert cancel_pr and cancel_target
    assert run("pull_request", 3, 7, "opened") == (pr, True)
    assert run("pull_request_target", 4, 7, "opened") == (target, True)
    assert len({pr, target, run("pull_request", 5, 8)[0],
                run("pull_request", 6, 7, name="other")[0]}) == 4
    for event in ("push", "schedule", "workflow_dispatch"):
        first, cancel_first = run(event, 7)
        second, cancel_second = run(event, 8)
        assert len({first, second, pr, target}) == 4
        assert not cancel_first and not cancel_second
    if runs_on_close:
        closed, cancel_closed = run("pull_request_target", 9, 7, "closed")
        assert closed != target and not cancel_closed


# forge-next's concurrency contract: test_ci_limits_pull_requests_to_linux.py.
@pytest.mark.parametrize("name", ["forge", "codex-smoke"])
def test_1_own_workflows_cancel_only_superseded_runs_of_the_same_pr_and_event(name):
    assert_pr_concurrency((ROOT / f".github/workflows/{name}.yml").read_text("utf-8"),
                          runs_on_close=name == "forge")


@pytest.mark.parametrize("adoption", ["new"])
def test_2_init_and_previous_release_sync_ship_pr_concurrency(repo, gh, tmp_path, adoption):
    if adoption == "new":
        client, done = _fresh_client(repo, gh, tmp_path)
    else:
        # Generate the old workflow with the actual release's command from its
        # plain-text fixture, then sync with today's release.
        shutil.copytree(ROOT / "tests/fixtures/adopted-v1.2.2/client", repo.path,
                        dirs_exist_ok=True)
        repo.git("add", "-A")
        repo.git("commit", "-q", "-m", "Adopt the earlier release")
        repo.git("checkout", "-q", "-b", "fix/upgrade-ci")
        old = tmp_path / "old-release"
        shutil.copytree(ROOT / "tests/fixtures/forge-v1.2.2", old)
        (old / "src/forge/cli-py.txt").rename(old / "src/forge/cli.py")
        _install(repo.bin, "old-forge", FORGE_SHIM.format(
            python=sys.executable, src=str(old / "src")))
        previous = subprocess.run([sys.executable, str(repo.bin / "old-forge"), "sync"],
                                  cwd=repo.path, capture_output=True, text=True, timeout=60)
        assert previous.returncode == 0, previous.stdout + previous.stderr
        assert "concurrency:" not in (repo.path / ".github/workflows/forge.yml").read_text("utf-8")
        config = (repo.path / "forge.toml").read_text("utf-8")
        repo.write("forge.toml", config.replace('version = "v1.2.2"',
                                               f'version = "{_version(repo)}"'))
        client, done = repo.path, repo.forge("sync")
    assert done.returncode == 0, done.stdout + done.stderr
    assert_pr_concurrency((client / ".github/workflows/forge.yml").read_text("utf-8"),
                          runs_on_close=True)
