"""A merged repair retires the old repair suggestion until a fresh result."""
import base64
import json
import os
import shlex
import subprocess
from http import HTTPStatus

import pytest

from test_board_server import clone, pushed
from test_failed_full_run_needs_you import Clock, answer, client, log, run  # noqa: F401
from test_runner_without_gh import github, read_job  # noqa: F401
from test_setup import _fresh_client
from test_testplace_workflow import _jobs

STORY = "a-merged-repair-can-leave-tasks-waiting"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("conclusion", ["failure", "success"])
def test_1_next_waits_for_full_result_after_repair(client, gh, monkeypatch, tmp_path, conclusion):
    clock = Clock(monkeypatch)
    failed = run(41)
    log(gh, 41)
    answer(gh, schedule=[failed])

    def next_output():
        result = client.forge("next")
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    suggested = 'Next: forge fix start "The scheduled forge (forge.yml) run fails on main"'
    command = next(line for line in next_output().splitlines() if line.startswith(suggested))
    args = shlex.split(command.removeprefix("Next: forge "))
    repair = clone(client, tmp_path)
    with monkeypatch.context() as dated:
        dated.setenv("GIT_COMMITTER_DATE", "2030-01-01T18:00:00Z")
        dated.setenv("GIT_AUTHOR_DATE", "2030-01-01T18:00:00Z")
        pushed(repair, "Merge the repair", {".factory/fixes/repair.json": json.dumps({
            "kind": "fix", "branch": "fix/repair", "why": args[2], "done_when": args[4]})})
    client.git("fetch", "origin")
    output = next_output()
    assert "The repair merged. Wait for the next full test result on main." in output
    assert suggested not in output

    proof = run(42, conclusion=None, event="workflow_dispatch")
    clock.tick()
    answer(gh, schedule=[failed], manual=[proof])
    assert suggested not in next_output()
    clock.tick()
    log(gh, 42)
    answer(gh, schedule=[failed], manual=[{**proof, "conclusion": conclusion}])
    output = next_output()
    manual = 'Next: forge fix start "The manual forge (forge.yml) run fails on main"'
    assert (manual in output) == (conclusion == "failure")
    assert "Wait for the next full test result" not in output


@pytest.mark.skipif(os.name == "nt", reason="The generated launch step uses bash")
@pytest.mark.parametrize("available", [True, False], ids=["run-link", "manual-command"])
def test_2_merge_dispatches_full_suite_or_gives_manual_command(repo, gh, github, tmp_path, available):
    server, calls, answers = github
    checkout, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.git("switch", "-c", "fix/configure-nightly", cwd=checkout)
    config = checkout / "forge.toml"
    config.write_text('full_suite_workflow = "nightly.yml"\n' + config.read_text("utf-8"), encoding="utf-8")
    synced = repo.forge("sync", cwd=checkout)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    workflow = (checkout / ".github/workflows/forge-review.yml").read_text("utf-8")
    _, steps = read_job(_jobs(workflow)["launch-full-suite"])
    [step] = [step for step in steps if "run" in step]
    started = repo.forge("fix", "start", "The scheduled Nightly (nightly.yml) run fails on main: test_setup",
                         "--done", "Setup passes in the full test suite", "--kind", "mechanical",
                         "--slug", "repair", cwd=checkout)
    assert started.returncode == 0, started.stdout + started.stderr
    merged = tmp_path / "merged"
    repo.git("clone", "-q", "--branch", "main", str(checkout), str(merged))
    repo.git("merge", "--no-ff", "-m", "Merge the repair", "origin/fix/repair", cwd=merged)
    sha = repo.git("rev-parse", "HEAD", cwd=merged)
    record = repo.git("show", f"{sha}:.factory/fixes/repair.json", cwd=merged)
    api = "/repos/acme/shop"
    answers[f"{api}/contents/.factory/fixes/repair.json"] = {
        "content": base64.b64encode(record.encode()).decode()}
    answers[f"{api}/commits/{sha}/pulls"] = [{
        "merged_at": "2030-01-01T20:00:00Z", "merge_commit_sha": sha,
        "head": {"ref": "fix/repair", "repo": {"id": 7}},
        "base": {"ref": "main", "repo": {"id": 7}}}]
    endpoint = f"{api}/actions/workflows/nightly.yml/dispatches"
    answers[f"{api}/actions/workflows/nightly.yml/runs"] = {"workflow_runs": [{"conclusion": "failure"}]}
    link = "https://github.com/acme/shop/actions/runs/99"
    answers[endpoint] = {"workflow_run_id": 99, "html_url": link} if available else HTTPStatus.FORBIDDEN
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"ref": "refs/heads/main", "after": sha,
                                 "repository": {"id": 7, "default_branch": "main"}}), encoding="utf-8")
    result = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=checkout,
                            env={**os.environ, **step["env"], "GH_TOKEN": "test-token",
                                 "FULL_WORKFLOW": json.loads(step["env"]["FULL_WORKFLOW"]),
                                 "GITHUB_API_URL": server, "GITHUB_REPOSITORY": "acme/shop",
                                 "GITHUB_RUN_ATTEMPT": "1", "GITHUB_EVENT_PATH": str(event)},
                            capture_output=True, text=True, timeout=30)
    if available:
        assert result.returncode == 0 and link in result.stdout, result.stdout + result.stderr
    else:
        assert result.returncode != 0
        assert "gh workflow run nightly.yml --ref main" in result.stdout + result.stderr
    assert [(path, json.loads(body)["ref"]) for method, path, _, body in calls
            if method == "POST"] == [(endpoint, "main")]
