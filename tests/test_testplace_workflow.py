"""Generated CI runs the related-test command from a detached pull-request checkout.

Test-audit gate:
1. Protects generated merge-group checks selecting tests against the event's queue base, and
   submitting the required review status on the queue head.
2. If `forge test --change` falls back to `origin/main`, it selects an inherited failing test
   instead of the changes relative to the queue base. A wrong status context or commit
   leaves the required queue review waiting.
3. Extend `test_1_ci_workflow_installs_the_pin_and_runs_change_tests`; it already proves detached
   CI selection but does not distinguish the merge-group base from the default branch.
4. The test runs the generated Forge command in a client checkout; no production seam is needed.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from textwrap import dedent
from threading import Thread

import pytest

from test_setup import _fresh_client

MISSING_TEST_STEP = "does not run forge test --change"
STORY = "FORGE-TESTPLACE-1/CISEL"


def _jobs(workflow: str) -> dict[str, str]:
    return dict(re.findall(r"^  ([\w-]+):\n(.*?)(?=^  [\w-]+:\n|\Z)", workflow, re.M | re.S))


@pytest.mark.platform
def test_1_ci_workflow_installs_the_pin_and_runs_change_tests(repo, gh, tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.git("checkout", "-b", "fix/ci-workflow-test", cwd=client)

    version = tomllib.loads((client / "forge.toml").read_text(encoding="utf-8"))["version"]
    config = (client / "forge.toml").read_text(encoding="utf-8")
    config = "\n".join(line for line in config.splitlines()
                       if line.partition("=")[0].strip() not in {"test", "fast_test"})
    python = json.dumps(Path(sys.executable).as_posix())
    command = f'{python} lint.py && {python} -m pytest tests -q'
    (client / "forge.toml").write_text("test = " + json.dumps(command) + "\n" + config + "\n",
                                        encoding="utf-8")

    receipts = tmp_path / "workflow-test-receipts"
    receipts.mkdir()
    (client / "src").mkdir(exist_ok=True)
    (client / "tests").mkdir(exist_ok=True)
    (client / "lint.py").write_text(
        "from pathlib import Path\n"
        "Path('lint-receipt').write_text('ran', encoding='utf-8')\n",
        encoding="utf-8")
    (client / "src/cart.py").write_text("VALUE = 1\n", encoding="utf-8")
    (client / "tests/test_cart.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))\n"
        "from cart import VALUE\n"
        f"RECEIPT = {json.dumps(str(receipts / 'cart'))}\n"
        "def test_cart():\n"
        "    assert VALUE == 2\n"
        "    with Path(RECEIPT).open('a', encoding='utf-8') as runs:\n"
        "        runs.write('ran\\n')\n",
        encoding="utf-8")
    (client / "tests/test_shipping.py").write_text(
        "def test_shipping():\n"
        f"    with open({json.dumps(str(receipts / 'shipping'))}, 'a', encoding='utf-8') as runs:\n"
        "        runs.write('ran\\n')\n",
        encoding="utf-8")

    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr

    workflow = (client / ".github/workflows/forge.yml").read_text(encoding="utf-8")
    tests_job = _jobs(workflow)["tests"]
    [encoded_step] = re.findall(r'^\s+- run: ("(?:[^"\\]|\\.)*")\s*$', tests_job, re.M)
    run = json.loads(encoded_step)
    assert run == "forge test --change"
    assert f"uv tool install symphony-forge=={version.removeprefix('v')}" in tests_job
    assert "--splits" not in tests_job
    assert "merge_group:" in workflow.split("concurrency:", 1)[0]
    assert "FORGE_MERGE_GROUP_BASE: ${{ github.event.merge_group.base_sha }}" in tests_job
    assert "ref: ${{ github.event.merge_group.head_sha || github.sha }}" in tests_job
    assert "if: github.event_name == 'pull_request'" in tests_job
    assert "&& 'tests' || 'Pull request tests inactive'" in tests_job

    doctor = repo.forge("doctor", cwd=client)
    assert MISSING_TEST_STEP not in doctor.stdout

    no_hooks = tmp_path / "client-hooks"
    no_hooks.mkdir()
    hook_setting = f"core.hooksPath={no_hooks.as_posix()}"
    repo.git("add", "-A", cwd=client)
    repo.git("-c", hook_setting, "commit", "-q", "-m", "Add a client change-test command", cwd=client)
    repo.git("-c", hook_setting, "push", "-q", "-u", "origin", "HEAD:main", cwd=client)
    repo.git("remote", "set-head", "origin", "main", cwd=client)
    base = repo.git("rev-parse", "origin/main", cwd=client)
    (client / "tests/test_queue_base.py").write_text(
        "def test_prior_queue_change():\n"
        "    assert True\n",
        encoding="utf-8")
    repo.git("add", "tests/test_queue_base.py", cwd=client)
    repo.git("-c", hook_setting, "commit", "-q", "-m", "Apply a prior queued change", cwd=client)
    (client / "tests/test_queue_base.py").write_text(
        "def test_prior_queue_change():\n"
        "    assert False, 'this test was already checked in the queue base'\n",
        encoding="utf-8")
    repo.git("add", "tests/test_queue_base.py", cwd=client)
    repo.git("-c", hook_setting, "commit", "-q", "-m", "Change a test in the queue base", cwd=client)
    event_base = repo.git("rev-parse", "HEAD", cwd=client)
    (client / "src/cart.py").write_text("VALUE = 2\n", encoding="utf-8")
    repo.git("add", "src/cart.py", cwd=client)
    repo.git("-c", hook_setting, "commit", "-q", "-m", "Change the cart", cwd=client)
    head = repo.git("rev-parse", "HEAD", cwd=client)
    repo.git("checkout", "--detach", head, cwd=client)
    assert repo.git("rev-parse", "--abbrev-ref", "HEAD", cwd=client) == "HEAD"
    assert repo.git("rev-parse", "origin/main", cwd=client) == base
    assert repo.git("merge-base", "origin/main", "HEAD", cwd=client) == base
    assert event_base != base
    assert repo.git("merge-base", event_base, "HEAD", cwd=client) == event_base

    env = os.environ.copy()
    env.update(GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="merge_group",
               FORGE_MERGE_GROUP_BASE=event_base)
    ran = subprocess.run(run, shell=True, cwd=client, env=env, capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert (client / "lint-receipt").read_text(encoding="utf-8") == "ran"
    assert (receipts / "cart").read_text(encoding="utf-8").splitlines() == ["ran"]
    assert not (receipts / "shipping").exists()

    review = (client / ".github/workflows/forge-review.yml").read_text(encoding="utf-8")
    report = _jobs(review)["review-merge-group"].split("name: Report queue review status", 1)[1]
    assert "HEAD_SHA: ${{ github.event.workflow_run.head_sha }}" in report
    script = report.split("<<'PY'\n", 1)[1].split("\n          PY", 1)[0]
    requests = []

    class GitHub(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(201)
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), GitHub) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            env.update(HEAD_SHA=head, GH_TOKEN="test-token", GITHUB_REPOSITORY="owner/client",
                       GITHUB_RUN_ID="1", GITHUB_SERVER_URL="https://github.example",
                       GITHUB_API_URL=f"http://127.0.0.1:{server.server_port}")
            posted = subprocess.run([sys.executable, "-I", "-", "success"], input=dedent(script),
                                    cwd=client, env=env, capture_output=True, text=True, timeout=10)
        finally:
            server.shutdown()
            thread.join()
    assert posted.returncode == 0, posted.stderr
    assert requests == [(f"/repos/owner/client/statuses/{head}", {
        "context": "forge-pr-check", "state": "success",
        "target_url": "https://github.example/owner/client/actions/runs/1",
    })]


@pytest.mark.platform
def test_4_local_workflow_has_no_test_jobs_even_with_a_tests_check(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.git("checkout", "-b", "fix/local-workflow-test", cwd=client)
    toml = client / "forge.toml"
    config = toml.read_text(encoding="utf-8")
    assert 'test_place = "ci"' in config and 'checks = ["tests", "forge-pr-check"]' in config
    toml.write_text(config.replace('test_place = "ci"', 'test_place = "local"'), encoding="utf-8")

    synced = repo.forge("sync", cwd=client)

    assert synced.returncode == 0, synced.stdout + synced.stderr
    workflow = (client / ".github/workflows/forge.yml").read_text(encoding="utf-8")
    names = _jobs(workflow)
    assert "tests" not in names and "tests-passed" not in names and "docs-check" not in names
    review = (client / ".github/workflows/forge-review.yml").read_text(encoding="utf-8")
    review_jobs = _jobs(review)
    assert "forge-pr-check" in review_jobs
    assert "review-merge-group" in review_jobs
    assert "statuses: write" in review_jobs["review-merge-group"]
