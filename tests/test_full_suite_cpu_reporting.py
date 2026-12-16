"""The full-suite job reports runner CPU time in the step log and job summary.

Test-audit gate: Incorrect tick fields, a missing failure report, a masked
test failure or client reporting would break the generated workflow contract.
Writing the measurement only to the summary hides it from log readers.
The nightly group result test covers status aggregation, without measuring CPU.
Run the real sync and full-test commands and the generated shell steps.
Only the runner's CPU snapshots and clock rate need fixed inputs.
"""

import os
import shlex
import shutil
import subprocess

import pytest
import yaml

from test_groups_pytest import _new_client, _settings

STORY = "FORGE-TESTCPU-1"


@pytest.mark.platform
def test_1_reports_cpu_for_the_forge_source_full_suite(repo, gh, tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    client = _new_client(repo, gh, tmp_path, "cpu-client")
    repo.git("checkout", "-qb", "fix/cpu-client", cwd=client)
    _settings(client, test="python -m pytest tests -q", groups=2)
    repo.git("checkout", "-qb", "fix/cpu-source")
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\n'
               'test = "python -m pytest -q test_sample.py"\nchecks = ["tests"]\n'
               'runner = "ubuntu-24.04"\n')
    repo.write("test_sample.py", "import os\n\ndef test_sample():\n"
               "    assert os.environ['SAMPLE_RESULT'] == 'pass'\n")
    repo.write(".gitignore", "__pycache__/\n.pytest_cache/\n")

    jobs = []
    for checkout in (client, repo.path):
        synced = repo.forge("sync", cwd=checkout)
        assert synced.returncode == 0, synced.stdout + synced.stderr
        workflow = yaml.safe_load((checkout / ".github/workflows/forge.yml").read_text("utf-8"))
        jobs.append(workflow["jobs"]["full-suite"])
    client_job, source_job = jobs
    assert "/proc/stat" not in yaml.safe_dump(client_job)
    assert "GITHUB_STEP_SUMMARY" not in yaml.safe_dump(client_job)
    steps = source_job["steps"]
    [sample] = [step for step in steps if step.get("name") == "Sample runner CPU"]
    [report] = [step for step in steps if step.get("name") == "Report runner CPU"]
    [test] = [step for step in steps if step.get("id") == "full-test"]
    assert steps.index(sample) < next(i for i, step in enumerate(steps) if "uses" in step)
    assert steps.index(report) == steps.index(test) + 1
    assert report["if"] == "success() || steps.full-test.outcome == 'failure'"
    assert not test.get("continue-on-error", False)

    hooks = tmp_path / "empty-hooks"
    hooks.mkdir()
    repo.git("config", "core.hooksPath", hooks.as_posix())
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Configure the sample suite")
    repo.git("push", "-q", "origin", "HEAD:main")
    repo.git("checkout", "-q", "--detach", "origin/main")

    bash = shutil.which("bash")
    assert bash, "The generated CPU steps need Bash (Git Bash on Windows)."
    # The five active fields gain 225 ticks. Other fields and CPU rows also
    # change to catch accidental inclusion of idle, wait, steal or guest time.
    (tmp_path / "start.stat").write_text(
        "cpu  1000 20 300 4000 50 10 15 8 7 6\ncpu0 1 2 3 4 5 6 7\n", encoding="utf-8")
    (tmp_path / "end.stat").write_text(
        "cpu  1100 40 370 4500 90 25 35 20 11 8\ncpu0 9 9 9 9 9 9 9\n", encoding="utf-8")
    monkeypatch.setenv("GITHUB_ENV", "actions.env")
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    monkeypatch.setenv("FORGE_GROUP", "1")
    monkeypatch.setenv("FORGE_GROUPS", "1")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", "summary.md")
    command, *args = shlex.split(test["run"])
    assert command == "forge"
    actions_env = tmp_path / "actions.env"
    summary = tmp_path / "summary.md"
    for result, status in (("pass", 0), ("fail", 1)):
        actions_env.write_text("", encoding="utf-8")
        summary.write_text("", encoding="utf-8")
        ran = subprocess.run([bash, "-e", "-c", sample["run"].replace("/proc/stat", "start.stat")],
                             cwd=tmp_path, capture_output=True, text=True, timeout=30)
        assert ran.returncode == 0, ran.stdout + ran.stderr
        monkeypatch.setenv("SAMPLE_RESULT", result)
        ran = repo.forge(*args)
        assert ran.returncode == status, ran.stdout + ran.stderr
        assert f"1 {'failed' if status else 'passed'}" in ran.stdout
        env = dict(line.split("=", 1) for line in actions_env.read_text("utf-8").splitlines())
        script = "getconf() { test \"$1\" = CLK_TCK && echo 125; }\n" + report["run"]
        ran = subprocess.run([bash, "-e", "-c", script.replace("/proc/stat", "end.stat")],
                             cwd=tmp_path, env={**os.environ, **env},
                             capture_output=True, text=True, timeout=30)
        assert ran.returncode == 0, ran.stdout + ran.stderr
        assert "1.80 CPU seconds" in summary.read_text("utf-8").splitlines()
        assert "1.80 CPU seconds" in ran.stdout.splitlines()
