"""The trusted review workflow finds a fork pull request and reports its exact head.

Test-audit:
1. Protects the observable workflow_run contract: an approved fork's completed test run selects
   the matching open pull request and publishes forge-pr-check on that exact commit.
2. A regression that relies on workflow_run.pull_requests, branch alone, or the base repository
   would miss the fork pull request or report against a different commit.
3. The closest test is tests/test_pull_request_review_pending.py::test_1_generated_gate_reports_review_state;
   that test covers review outcomes and reporting in the former pull_request_target job, but it
   does not resolve a fork pull request from workflow_run data.
4. No production seam is needed; the test executes the generated workflow's resolver and reporter.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from urllib.parse import parse_qs, urlsplit

import pytest

from test_close import GREEN, env, run  # noqa: F401
from test_land import ITEM, RUNS, _fix, _queue, _runs, land  # noqa: F401
from test_setup import _fresh_client
from test_runner_without_gh import github
from test_testplace_workflow import _jobs

STORY = "github-blocks-the-event-forge-uses-to-st"


def _script(workflow: str, marker: str) -> str:
    step = next(step for step in re.split(r"^      - ", workflow.split("jobs:\n", 1)[1], flags=re.M)
                if marker in step)
    lines = step.splitlines()
    start = lines.index("        run: |") + 1
    script = []
    for line in lines[start:]:
        if line.startswith("          "):
            script.append(line[10:])
        elif not line.strip():
            script.append("")
        else:
            break
    return textwrap.dedent("\n".join(script))


@pytest.mark.platform
@pytest.mark.skipif(os.name == "nt", reason="The generated trusted workflow runs on Linux")
def test_1_trusted_workflow_reports_the_exact_fork_pull_request_head(repo, gh, github, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    workflow_path = client / ".github/workflows/forge-review.yml"
    assert workflow_path.is_file(), "forge init must install the trusted review workflow"
    workflow = workflow_path.read_text(encoding="utf-8")
    client_workflow = (client / ".github/workflows/forge.yml").read_text(encoding="utf-8")
    test_job = _jobs(client_workflow)["tests"]
    assert "statuses: write" not in test_job
    assert "secrets." not in client_workflow
    assert "statuses: write" not in client_workflow.split("jobs:\n", 1)[0]
    assert "  workflow_run:\n    workflows: [forge]\n    types: [completed]\n" in workflow
    assert re.search(r"^permissions: \{\}$", workflow, re.M)
    review_job = workflow.split("\n  forge-pr-check:\n", 1)[1].split("\n  launch-full-suite:\n", 1)[0]
    permission_lines = re.search(r"^    permissions:\n((?:      .+\n)+)", review_job, re.M)[1]
    assert {tuple(line.strip().split(": ", 1)) for line in permission_lines.splitlines()} == {
        ("contents", "read"), ("actions", "read"), ("pull-requests", "read"),
        ("statuses", "write"),
    }
    checkout = next(step for step in re.split(r"^      - ", review_job, flags=re.M)
                    if "actions/checkout@" in step)
    assert re.search(r"^          ref: \$\{\{ github\.sha \}\}$", checkout, re.M)
    assert "steps.pull.outputs.head" not in checkout
    assert "actions/download-artifact" not in workflow
    assert "actions/cache" not in workflow
    resolver = _script(workflow, "id: pull")
    reporter = _script(workflow, "Report review status")

    server, calls, answers = github
    expected_sha = "a" * 40
    base_sha = "b" * 40
    job_url = "https://github.example/acme/shop/actions/runs/123/job/456"
    answers["/repos/acme/shop/pulls"] = [{
        "number": 41,
        "head": {"sha": expected_sha, "ref": "feature", "repo": {"id": 22}},
        "base": {"sha": base_sha},
    }, {
        "number": 42,
        "head": {"sha": "c" * 40, "ref": "feature", "repo": {"id": 22}},
        "base": {"sha": base_sha},
    }, {
        "number": 43,
        "head": {"sha": expected_sha, "ref": "feature", "repo": {"id": 23}},
        "base": {"sha": base_sha},
    }]
    answers["/repos/acme/shop/actions/runs/123/jobs"] = {
        "jobs": [{"name": "Review pull request", "html_url": job_url}]}
    event = {
        "workflow_run": {
            "event": "pull_request",
            "path": ".github/workflows/forge.yml@refs/heads/main",
            "head_repository": {"id": 22, "owner": {"login": "contrib"}},
            "head_branch": "feature",
            "head_sha": expected_sha,
            "pull_requests": [],
        }
    }
    event_path = tmp_path / "workflow-event.json"
    event_path.write_text(json.dumps(event), encoding="utf-8")
    output_path = tmp_path / "workflow-output.txt"
    env = {
        **os.environ,
        "GITHUB_EVENT_PATH": str(event_path),
        "GITHUB_OUTPUT": str(output_path),
        "GITHUB_API_URL": server,
        "GITHUB_REPOSITORY": "acme/shop",
        "GH_TOKEN": "trusted-token",
    }
    resolved = subprocess.run(["bash", "-e", "-c", resolver], cwd=client, env=env,
                              capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert resolved.returncode == 0, resolved.stdout + resolved.stderr
    outputs = dict(line.split("=", 1) for line in output_path.read_text("utf-8").splitlines())
    assert outputs == {"number": "41", "base": base_sha, "head": expected_sha,
                       "branch": "feature"}

    # The reporting step receives the resolver's SHA and sends the required status for that commit.
    no_gh = tmp_path / "trusted-bin"
    no_gh.mkdir()
    (no_gh / "python").symlink_to(sys.executable)
    report_env = {
        **env,
        "PATH": str(no_gh),
        "GITHUB_RUN_ID": "123",
        "HEAD_SHA": outputs["head"],
        "REVIEW_OUTCOME": "success",
        "REVIEW_PENDING": "",
        "RUNNER_TEMP": str(tmp_path),
    }
    reported = subprocess.run([shutil.which("bash"), "-e", "-c", reporter], cwd=client, env=report_env,
                              capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert reported.returncode == 0, reported.stdout + reported.stderr
    pull_call = next(call for call in calls if call[0] == "GET" and "/pulls?" in call[1])
    assert parse_qs(urlsplit(pull_call[1]).query) == {
        "state": ["open"], "head": ["contrib:feature"], "per_page": ["100"]}
    assert pull_call[2] == "Bearer trusted-token"
    post = next(call for call in calls if call[0] == "POST")
    assert post[:3] == ("POST", f"/repos/acme/shop/statuses/{expected_sha}", "Bearer trusted-token")
    assert json.loads(post[3]) == {
        "context": "forge-pr-check", "state": "success", "target_url": job_url}


@pytest.mark.parametrize("fake_clock", [400], indirect=True)
def test_2_close_waits_for_trusted_review_after_long_tests(land, fake_clock, monkeypatch):
    monkeypatch.delenv("FORGE_CHECKS_WAIT")
    _fix(land, "working", worked=True)
    running = [run("tests", None, "in_progress")]
    _queue(land, RUNS, *_runs(running, running, [run("tests")], GREEN))
    closed = land.repo.forge("close", ITEM)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "clean review and green checks" in closed.stdout


def test_3_local_review_trigger_uses_configured_runner(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.git("switch", "-qc", "fix/configure-runner", cwd=client)
    config = client / "forge.toml"
    config.write_text(re.sub(r'^runner = .*\n', '', config.read_text("utf-8"), flags=re.M)
                      .replace('test_place = "ci"', 'test_place = "local"\nrunner = "self-hosted"'),
                      encoding="utf-8")
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    workflow = (client / ".github/workflows/forge.yml").read_text("utf-8")
    assert 'runs-on: "self-hosted"' in _jobs(workflow)["review-trigger"]
