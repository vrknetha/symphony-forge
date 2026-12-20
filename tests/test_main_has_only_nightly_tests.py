"""Pull requests use change tests, and a merged repair launches a full run.

Audit: sync is the public delivery boundary. A restored push trigger repeats
tests after merges. Existing workflow cases protected the opposite contract.
Only GitHub setup is faked; no production seam is needed.
"""
import base64
import json
import os
import re
import subprocess

import pytest
import yaml

from test_setup import _fresh_client
from test_runner_without_gh import github, read_job  # noqa: F401
from test_testplace_workflow import _jobs

STORY = "fewer-main-runs"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("groups", [1, 3])
def test_1_sync_keeps_automatic_main_tests_only_in_the_nightly_run(repo, gh, tmp_path, groups):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.git("switch", "-q", "-c", "fix/main-tests", cwd=client)
    config_path = client / "forge.toml"
    config = re.sub(r"(?m)^(groups|test|fast_test)\s*=.*\n", "",
                    config_path.read_text("utf-8"))
    config_path.write_text(
        f'groups = {groups}\ntest = "python -m pytest tests -q --splits {{groups}} --group {{group}}"\n'
        + config, encoding="utf-8")
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    workflow = (client / ".github/workflows/forge.yml").read_text("utf-8")
    # Batch branches now start tests. A push to main must still wait for the nightly run.
    triggers = yaml.load(workflow, Loader=yaml.BaseLoader)["on"]
    assert triggers["push"] == {"branches": ["forge-batch/**"]}
    assert "FORGE_PUSH_BASE" not in workflow
    jobs = _jobs(workflow)
    assert "github.event_name == 'push'" not in jobs["full-suite"]
    assert "github.event_name == 'schedule'" in jobs["full-suite"]
    assert "github.event_name == 'workflow_dispatch'" in jobs["full-suite"]
    assert "  workflow_dispatch:" in workflow
    assert "forge test --full" in jobs["full-suite"]
    assert "github.event_name == 'pull_request'" in jobs["tests"]


@pytest.mark.skipif(os.name == "nt", reason="The generated launch step uses bash")
@pytest.mark.parametrize(("kind", "workflow", "squash"), [
    ("scheduled", "forge.yml", False),
    ("manual", "nightly.yml", True),
    ("green", "forge.yml", False),
])
def test_7_merged_repair_launches_the_selected_full_suite_once(repo, gh, github, tmp_path,
                                                               kind, workflow, squash):
    # Real fix start and Git merge produce the record. The API fixture only serves
    # that blob and records requests from the generated step.
    server, calls, answers = github
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    path = client / ".github/workflows/forge-review.yml"
    job = "launch-full-suite"
    assert job in _jobs(path.read_text("utf-8"))
    title = f"Nightly tests ({workflow})"
    why = f"The {kind} {title} run fails on main"
    done = f"tests of the {kind} {title} workflow pass again on the next {kind} run on main"
    if kind == "green":
        # A repair suggestion can be stale by the time it merges.
        why = why.replace("green", "scheduled")
        done = done.replace("green", "scheduled")
    started = repo.forge("fix", "start", why, "--done", done, "--kind", "mechanical",
                         "--slug", "repair", cwd=client)
    assert started.returncode == 0, started.stdout + started.stderr
    branch = "fix/repair"
    merged = tmp_path / "github-merge"
    repo.git("clone", "-q", str(client), str(merged))
    if squash:
        repo.git("merge", "--squash", f"origin/{branch}", cwd=merged)
        repo.git("commit", "-m", "Merge repair as Forge does", cwd=merged)
    else:
        repo.git("merge", "--no-ff", "-m", "Merge repair in GitHub", f"origin/{branch}", cwd=merged)
    sha = repo.git("rev-parse", "HEAD", cwd=merged)
    record = repo.git("show", f"{sha}:.factory/fixes/repair.json", cwd=merged)

    # Restore stale generated output on a work branch, then sync the selected target.
    repo.git("switch", "-c", "fix/refresh-workflow", cwd=client)
    path.write_text("name: stale\n", encoding="utf-8")
    if workflow != "forge.yml":
        config = client / "forge.toml"
        config.write_text(f'full_suite_workflow = "{workflow}"\n' + config.read_text("utf-8"),
                          encoding="utf-8")
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    generated = path.read_text("utf-8")
    jobs = _jobs(generated)
    permissions, steps = read_job(jobs[job])
    assert permissions == {"contents": "read", "pull-requests": "read", "actions": "write"}
    assert generated.count("actions: write") == 1
    assert "  push:" in generated.split("permissions:", 1)[0]
    assert "github.event_name == 'push'" in jobs[job]
    [step] = [step for step in steps if "run" in step]
    event_file = tmp_path / "event.json"
    pr = {"merged_at": "2026-12-03T00:00:00Z", "merge_commit_sha": sha,
          "head": {"ref": branch, "repo": {"id": 7}},
          "base": {"ref": "main", "repo": {"id": 7}}}
    event = {"ref": "refs/heads/main", "after": sha,
             "repository": {"id": 7, "default_branch": "main"}}
    env = {**os.environ, **step["env"], "GH_TOKEN": "test-token", "GITHUB_API_URL": server,
           "FULL_WORKFLOW": json.loads(step["env"]["FULL_WORKFLOW"]),
           "GITHUB_REPOSITORY": "acme/shop", "GITHUB_EVENT_PATH": str(event_file)}
    record_path = "/repos/acme/shop/contents/.factory/fixes/repair.json"
    answers[record_path] = {"encoding": "base64", "content": base64.b64encode(record.encode()).decode()}
    association = f"/repos/acme/shop/commits/{sha}/pulls"

    def launch(attempt, payload):
        event_file.write_text(json.dumps(payload), encoding="utf-8")
        result = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=client,
                                env={**env, "GITHUB_RUN_ATTEMPT": attempt},
                                capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stdout + result.stderr

    for rejected in ({"merged_at": None}, {"base": {**pr["base"], "ref": "other"}},
                     {"head": {**pr["head"], "repo": {"id": 8}}}):
        answers[association] = [{**pr, **rejected}]
        launch("1", event)
    assert [(method, url) for method, url, _, _ in calls] == [("GET", association)] * 3
    calls.clear()

    answers[association] = [pr]
    runs_path = f"/repos/acme/shop/actions/workflows/{workflow}/runs"
    answers[runs_path] = {"workflow_runs": [{"conclusion": "success" if kind == "green" else "failure"}]}
    answers[f"/repos/acme/shop/actions/workflows/{workflow}/dispatches"] = {
        "html_url": "https://github.com/acme/shop/actions/runs/789"}
    launch("1", event)
    launch("2", event)
    dispatched = [(url, auth, json.loads(body)) for method, url, auth, body in calls if method == "POST"]
    expected = (f"/repos/acme/shop/actions/workflows/{workflow}/dispatches",
                "Bearer test-token", {"ref": "main", "return_run_details": True})
    assert dispatched == ([] if kind == "green" else [expected])
