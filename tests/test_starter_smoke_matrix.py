"""Scheduled and manual starter smoke runs launch the same independent jobs."""
import os
import shutil
import subprocess
from pathlib import Path

import yaml

STORY = "FIX-STARTER-SMOKE-STILL-RUNS-A-SEPARATE-SELE"
ROOT = Path(__file__).resolve().parents[1]


def test_1_starter_smoke_runs_all_jobs_independently(repo, gh):
    workflow = yaml.load((ROOT / ".github/workflows/starter-smoke.yml").read_text("utf-8"),
                         Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"schedule", "workflow_dispatch"}
    assert "concurrency" not in workflow
    # Only the combined status waits. Every test job must start on every run.
    jobs = workflow["jobs"]
    report = jobs.pop("result")
    assert set(report["needs"]) == set(jobs) == {"smoke", "companions", "wheels"}
    assert all("needs" not in job and "if" not in job for job in jobs.values())
    for job in ("smoke", "companions"):
        assert jobs[job]["strategy"]["fail-fast"] == "false"
    names = [row["name"] for row in jobs["smoke"]["strategy"]["matrix"]["include"]]
    assert len(set(names)) == len(names) == 8
    assert set(jobs["companions"]["strategy"]["matrix"]["group"]) == {
        "forge_setup", "forge_starters", "forge_ui", "forge_aws"}
    assert report["permissions"]["statuses"] == "write"
    assert "always()" in report["if"]
    step = report["steps"][-1]
    assert step["env"]["HEAD_SHA"] == "${{ github.sha }}"
    assert step["env"]["ARTIFACT"] == "${{ needs.wheels.outputs.artifact }}"
    assert jobs["wheels"]["outputs"]["artifact"] == "${{ steps.upload.outputs.artifact-id }}"
    upload = jobs["wheels"]["steps"][-1]
    assert upload["id"] == "upload" and upload["with"]["if-no-files-found"] == "error"
    assert upload["with"]["name"] == "forge-wheels-${{ github.sha }}"
    gh.respond("api", "--method", "POST", stdout="{}")
    sha = repo.git("rev-parse", "HEAD")
    env = dict(os.environ, HEAD_SHA=sha, GITHUB_REPOSITORY="owner/project", GITHUB_RUN_ID="123",
               GITHUB_SERVER_URL="https://github.example", ARTIFACT="42")
    for job in jobs:
        assert step["env"][job.upper()] == "${{ needs." + job + ".result }}"
        env[job.upper()] = "success"
    for change in ({}, {"SMOKE": "failure"}, {"COMPANIONS": "skipped"},
                   {"WHEELS": "cancelled"}, {"ARTIFACT": ""}):
        before = len(gh.calls())
        ran = subprocess.run([shutil.which("bash"), "-e", "-c", step["run"]], cwd=repo.path,
                             env=env | change, capture_output=True, text=True, timeout=30)
        [posted] = gh.calls()[before:]
        assert f"repos/owner/project/statuses/{sha}" in posted
        assert "context=forge-companion-suite" in posted
        assert f"state={'failure' if change else 'success'}" in posted
        assert ran.returncode == int(bool(change)), ran.stderr
