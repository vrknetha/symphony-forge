"""Generated CI runs the related-test command from a detached pull-request checkout.

Test-audit gate:
1. Protects generated client checks that pass the pull request base, run a changed related test,
   run an always-test, skip an unrelated test and keep lint. It also protects queue-base validation,
   review status and release selection.
2. A missing event base can select tests against a stale default branch. A broken client fallback
   can skip a changed test, a required test or lint, or include an unrelated test.
3. Extend `test_1_ci_workflow_installs_the_pin_and_runs_change_tests`; it already runs the generated
   check and proves queue selection, but it does not cover client pull request selection.
4. The test runs the generated Forge command in a client checkout; no production seam is needed.

Done-when 2 audit: A button rename and a new locator test each pass alone, but the
queue test fails on their combined tree until the locator is fixed. Running tests
on a member head would miss the failure. The closest test is
`test_1_ci_workflow_installs_the_pin_and_runs_change_tests`, which proves event base
selection, not a failing combination. Both execute the generated test command.

Screenshot upload audit: The generated client workflow must pass the PR number,
head, base, attempt and group to GitHub's artifact action and include the hidden PNG
directory. A missing or misnamed input leaves review without evidence after green
tests. Extend the fresh-client workflow test to inspect that GitHub input contract.
Hosted upload is a separate check of GitHub execution. No production seam is needed.

Batch trigger audit: A CI client must run the generated full tests job for a push to
`forge-batch/**`, and a local-test client must not trigger that job. A missing trigger leaves
combined pull requests without a shared check. Extend the fresh-client and local-workflow tests,
then check that sync, adoption, and installed upgrade deliver the trigger. These tests own the
generated workflow delivery contract. No production seam is needed.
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
import yaml

import conftest
from test_setup import _fresh_client

MISSING_TEST_STEP = "does not run forge test --change"
STORY = "FORGE-TESTPLACE-1/CISEL"


def _jobs(workflow: str) -> dict[str, str]:
    return dict(re.findall(r"^  ([\w-]+):\n(.*?)(?=^  [\w-]+:\n|\Z)", workflow, re.M | re.S))


def _test_command(tests_job: str) -> str:
    [step] = re.findall(r'^\s+- run: ("(?:[^"\\]|\\.)*")\s*$', tests_job, re.M)
    return json.loads(step)


def _triggers(workflow: str) -> dict:
    return yaml.load(workflow, Loader=yaml.BaseLoader)["on"]


@pytest.mark.platform
def test_1_ci_workflow_installs_the_pin_and_runs_change_tests(repo, gh, tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.git("checkout", "-b", "fix/ci-workflow-test", cwd=client)
    initial_workflow = (client / ".github/workflows/forge.yml").read_text(encoding="utf-8")
    assert _triggers(initial_workflow)["push"]["branches"] == ["forge-batch/**"]

    version = tomllib.loads((client / "forge.toml").read_text(encoding="utf-8"))["version"]
    config = (client / "forge.toml").read_text(encoding="utf-8")
    config = "\n".join(line for line in config.splitlines()
                       if line.partition("=")[0].strip() not in {"test", "fast_test", "always_test"})
    config = 'always_test = ["tests/test_required.py"]\n' + config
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
    (client / "tests/test_required.py").write_text(
        "from pathlib import Path\n"
        f"RECEIPT = {json.dumps(str(receipts / 'required'))}\n"
        "def test_required():\n"
        "    with Path(RECEIPT).open('a', encoding='utf-8') as runs:\n"
        "        runs.write('ran\\n')\n",
        encoding="utf-8")

    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr

    workflow = (client / ".github/workflows/forge.yml").read_text(encoding="utf-8")
    assert _triggers(workflow)["push"]["branches"] == ["forge-batch/**"]
    tests_job = _jobs(workflow)["tests"]
    run = _test_command(tests_job)
    assert run == "forge test --change"
    [change_step] = re.findall(
        r'(?ms)^      - run: "forge test --change"\n(.*?)(?=^      - |\Z)', tests_job)
    assert "BASE_SHA: ${{ github.event.pull_request.base.sha }}" in change_step
    assert f"uv tool install symphony-forge=={version.removeprefix('v')}" in tests_job
    assert "--splits" not in tests_job
    assert "merge_group:" in workflow.split("concurrency:", 1)[0]
    assert "FORGE_MERGE_GROUP_BASE: ${{ github.event.merge_group.base_sha }}" in tests_job
    assert "ref: ${{ github.event.merge_group.head_sha || github.sha }}" in tests_job
    assert "if: github.event_name == 'pull_request'" in tests_job
    assert "&& 'tests' || 'Pull request tests inactive'" in tests_job
    assert (
        "name: forge-screens-${{ github.event.pull_request.number }}-"
        "${{ github.event.pull_request.head.sha }}-${{ github.event.pull_request.base.sha }}-"
        "${{ github.run_attempt }}-${{ env.FORGE_GROUP }}"
    ) in tests_job
    assert "path: .forge/screens/*.png\n          include-hidden-files: true" in tests_job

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

    queue_head = repo.git("commit-tree", f"{head}^{{tree}}", "-p", event_base,
                          "-p", head, "-m", "Build queue commit", cwd=client)
    repo.git("checkout", "--detach", queue_head, cwd=client)
    env = os.environ.copy()
    env.update(GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="merge_group",
               FORGE_MERGE_GROUP_BASE=event_base)
    ran = subprocess.run(run, shell=True, cwd=client, env=env, capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert (client / "lint-receipt").read_text(encoding="utf-8") == "ran"
    assert (receipts / "cart").read_text(encoding="utf-8").splitlines() == ["ran"]
    assert not (receipts / "shipping").exists()
    unrelated_base = repo.git("commit-tree", f"{base}^{{tree}}", "-p", base,
                              "-m", "Unrelated queue base", cwd=client)
    for queue_base in ("", "not-a-commit", unrelated_base):
        invalid_base_env = env | {"FORGE_MERGE_GROUP_BASE": queue_base}
        refused = subprocess.run(run, shell=True, cwd=client, env=invalid_base_env,
                                  capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert refused.returncode != 0
        assert ("GitHub's merge queue base is missing or is not part of this checkout. "
                "Rerun the checks on a fresh queue entry.") in (refused.stdout + refused.stderr)

    repo.git("checkout", "--detach", head, cwd=client)
    for receipt in (client / "lint-receipt", receipts / "cart", receipts / "required",
                    receipts / "shipping"):
        receipt.unlink(missing_ok=True)
    pull_request_env = env | {
        "GITHUB_EVENT_NAME": "pull_request",
        "BASE_SHA": event_base,
        "FORGE_MERGE_GROUP_BASE": "",
    }
    pull_request = subprocess.run(run, shell=True, cwd=client, env=pull_request_env,
                                  capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert pull_request.returncode == 0, pull_request.stdout + pull_request.stderr
    assert (client / "lint-receipt").read_text(encoding="utf-8") == "ran"
    assert (receipts / "cart").read_text(encoding="utf-8").splitlines() == ["ran"]
    assert (receipts / "required").read_text(encoding="utf-8").splitlines() == ["ran"]
    assert not (receipts / "shipping").exists()

    review = (client / ".github/workflows/forge-review.yml").read_text(encoding="utf-8")
    review_job = _jobs(review)["review-merge-group"]
    verify_step = review_job.split("- id: verify\n", 1)[1].split(
        "- name: Report queue review status", 1)[0]
    verify_script = verify_step.split("<<'PY'\n", 1)[1].split("\n          PY", 1)[0]
    report = review_job.split("name: Report queue review status", 1)[1]
    assert "REVIEW_OUTCOME: ${{ steps.verify.outcome }}" in report
    assert 'if [ "$REVIEW_OUTCOME" = success ]; then state=success; fi' in report
    assert "HEAD_SHA: ${{ github.event.workflow_run.head_sha }}" in report
    script = report.split("<<'PY'\n", 1)[1].split("\n          PY", 1)[0]
    # The queue parent lands on the default branch after the trusted checkout is frozen.
    branch = "fix/forge-upgrade"
    repo.git("checkout", "-b", branch, base, cwd=client)
    target_version = "99.0.0" if version.removeprefix("v") != "99.0.0" else "99.0.1"
    toml = client / "forge.toml"
    pinned = re.sub(r'(?m)^version *= *"[^"]+"$', f'version = "v{target_version}"',
                    toml.read_text(encoding="utf-8"))
    toml.write_text(pinned, encoding="utf-8")
    repo.git("add", "forge.toml", cwd=client)
    repo.git("-c", hook_setting, "commit", "-q", "-m", "Upgrade Forge", cwd=client)
    member_head = repo.git("rev-parse", "HEAD", cwd=client)
    repo.git("-c", hook_setting, "push", "-q", "origin", f"{member_head}:refs/pull/42/head", cwd=client)
    queue_tree = repo.git("merge-tree", "--write-tree", event_base, member_head, cwd=client)
    queue_head = repo.git("commit-tree", queue_tree, "-p", event_base, "-p", member_head,
                          "-m", "Build queue commit for Forge upgrade", cwd=client)
    repo.git("checkout", "--detach", base, cwd=client)
    origin = Path(repo.git("remote", "get-url", "origin", cwd=client))
    repo.git("-c", hook_setting, "push", "-q", "origin",
             f"{event_base}:refs/heads/prior-queue-entry", cwd=client)
    assert repo.git("rev-parse", "origin/main", cwd=client) == base
    event_path = tmp_path / "merge-group-event.json"
    event_payload = {
        "repository": {"id": 17, "default_branch": "main"},
        "workflow_run": {
            "path": ".github/workflows/forge.yml",
            "head_repository": {"id": 17},
            "head_branch": "gh-readonly-queue/main/pr-42-queue",
            "head_sha": queue_head,
        },
    }
    event_path.write_text(json.dumps(event_payload), encoding="utf-8")
    queue_entry = {
        "headCommit": {"oid": queue_head, "parents": {"nodes": [
            {"oid": event_base}, {"oid": member_head}]}},
        "pullRequest": {"number": 42, "headRefOid": member_head,
                        "headRefName": branch, "baseRefName": "main"},
    }
    queue_response = {"data": {"repository": {"mergeQueue": {
        "entries": {"nodes": [queue_entry]}}}}}
    api_requests = []
    review_statuses = []
    invocations = tmp_path / "uv-invocations.jsonl"
    # Observe the package request at the uv boundary without downloading a release.
    conftest._install(repo.bin, "uv", f"""#!{sys.executable}
import json, sys
from pathlib import Path
with Path({json.dumps(invocations.as_posix())}).open("a", encoding="utf-8") as calls:
    calls.write(json.dumps(sys.argv[1:]) + "\\n")
""")

    class QueueGitHub(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            api_requests.append(("POST", self.path, body))
            is_queue_query = self.path == "/graphql"
            if is_queue_query:
                repo.git("update-ref", "refs/heads/main", event_base, cwd=origin)
            self.send_response(200 if is_queue_query else 201)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            if is_queue_query:
                self.wfile.write(json.dumps(queue_response).encode())

        def do_GET(self):
            api_requests.append(("GET", self.path, None))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"statuses": review_statuses}).encode())

    with HTTPServer(("127.0.0.1", 0), QueueGitHub) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            api = f"http://127.0.0.1:{server.server_port}"
            env.update(HEAD_SHA=queue_head, GH_TOKEN="test-token", GITHUB_REPOSITORY="owner/client",
                       GITHUB_RUN_ID="1", GITHUB_SERVER_URL="https://github.example",
                       GITHUB_API_URL=api, GITHUB_GRAPHQL_URL=f"{api}/graphql",
                       GITHUB_EVENT_PATH=str(event_path))
            for outcome in ("failure", "success"):
                verified = subprocess.run([sys.executable, "-I", "-"], input=dedent(verify_script),
                                          cwd=client, env=env, capture_output=True, text=True, timeout=15)
                state = "success" if verified.returncode == 0 else "failure"
                posted = subprocess.run([sys.executable, "-I", "-", state], input=dedent(script),
                                        cwd=client, env=env, capture_output=True, text=True, timeout=15)
                assert posted.returncode == 0, posted.stderr
                assert state == outcome, verified.stdout + verified.stderr
                if outcome == "failure":
                    assert "Pull request 42 needs a passing Forge review for its current head." in verified.stderr
                    assert not invocations.exists()
                    review_statuses.append({"context": "forge-pr-check", "state": "success"})
        finally:
            server.shutdown()
            thread.join()

    check_path = "/repos/owner/client"
    assert [path for method, path, _ in api_requests if method == "GET"] == [
        f"{check_path}/commits/{member_head}/status"] * 2
    assert [body["variables"] for method, path, body in api_requests
            if method == "POST" and path == "/graphql"] == [
        {"owner": "owner", "name": "client", "branch": "main"}] * 2
    assert [(path, body["context"], body["state"], body["target_url"])
            for method, path, body in api_requests
            if method == "POST" and path != "/graphql"] == [
        (f"{check_path}/statuses/{queue_head}", "forge-pr-check", state,
         "https://github.example/owner/client/actions/runs/1")
        for state in ("failure", "success")
    ]
    assert [json.loads(line) for line in invocations.read_text(encoding="utf-8").splitlines()] == [[
        "tool", "run", "--from", f"symphony-forge=={target_version}", "forge", "hook", "pr-check",
        "--base", event_base, "--head", member_head, "--branch", branch,
    ]]
    assert repo.git("rev-parse", "HEAD", cwd=client) == base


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
    assert "push" not in _triggers(workflow)
    names = _jobs(workflow)
    assert "tests" not in names and "tests-passed" not in names and "docs-check" not in names
    review = (client / ".github/workflows/forge-review.yml").read_text(encoding="utf-8")
    review_jobs = _jobs(review)
    assert "forge-pr-check" in review_jobs
    assert "review-merge-group" in review_jobs
    assert "statuses: write" in review_jobs["review-merge-group"]


@pytest.mark.platform
def test_5_queue_tests_block_a_broken_combination(repo, gh, tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    workflow = (client / ".github/workflows/forge.yml").read_text(encoding="utf-8")
    assert re.search(r"(?m)^  merge_group:", workflow)
    job = _jobs(workflow)["tests"]
    run = _test_command(job)
    [checkout] = re.findall(r"(?m)^ +ref: \$\{\{ (.+?) \}\}$", job)
    [group_base] = re.findall(r"(?m)^ +FORGE_MERGE_GROUP_BASE: \$\{\{ (.+?) \}\}$", job)

    def commit(message):
        repo.git("add", "-A", cwd=client)
        repo.git("-c", "core.hooksPath=" + (tmp_path / "empty-hooks").as_posix(),
                 "commit", "-qm", message, cwd=client)
        return repo.git("rev-parse", "HEAD", cwd=client)

    def check(head, event_sha, queue_head="", queue_base=""):
        # Simulate GitHub's event fields. Keep the fallback distinct even for the
        # queue so checking out the last PR's test merge cannot pass unnoticed.
        fields = {"github.sha": event_sha, "github.event.pull_request.head.sha": head,
                  "github.event.merge_group.head_sha": queue_head,
                  "github.event.merge_group.base_sha": queue_base}
        ref = next(fields[key] for key in checkout.split(" || ") if fields[key])
        repo.git("checkout", "--detach", ref, cwd=client)
        assert repo.git("rev-parse", "HEAD", cwd=client) == (queue_head or event_sha)
        env = os.environ.copy()
        env.update(GITHUB_SHA=event_sha, FORGE_MERGE_GROUP_BASE=fields[group_base])
        if queue_base:
            env.update(GITHUB_EVENT_NAME="merge_group")
            assert env["FORGE_MERGE_GROUP_BASE"] == queue_base
        return subprocess.run(run, shell=True, cwd=client, env=env, capture_output=True,
                              text=True, encoding="utf-8", timeout=60)

    def pr_checkout(head):
        return repo.git("commit-tree", f"{head}^{{tree}}", "-p", base, "-p", head,
                        "-m", "Simulated pull request test merge", cwd=client)

    toml = client / "forge.toml"
    config = toml.read_text(encoding="utf-8")
    command = f'{json.dumps(Path(sys.executable).as_posix())} -m pytest tests -q'
    config = re.sub(r"(?m)^(?:test|fast_test)\s*=.*\n", "", config)
    toml.write_text(f"test = {json.dumps(command)}\n{config}", encoding="utf-8")
    button = client / "src/button.html"
    button.parent.mkdir(exist_ok=True)
    button.write_text("<button>Save</button>", encoding="utf-8")
    smoke = client / "tests/test_button_exists.py"
    smoke.parent.mkdir(exist_ok=True)
    read_button = ("from pathlib import Path\nfrom xml.etree import ElementTree\n"
                   "path = Path(__file__).resolve().parents[1] / 'src/button.html'\n"
                   "button = ElementTree.parse(path).getroot()\n")
    smoke.write_text(read_button + "def test_button_exists():\n    assert button.tag == 'button'\n",
                     encoding="utf-8")
    base = commit("Add a Save button")
    repo.git("update-ref", "refs/remotes/origin/main", base, cwd=client)
    repo.git("remote", "set-head", "origin", "main", cwd=client)

    button.write_text("<button>Publish</button>", encoding="utf-8")
    rename = commit("Rename the Save button")
    repo.git("checkout", "--detach", base, cwd=client)
    locator = client / "tests/test_button_name.py"
    locator.write_text(read_button + "def test_button_name():\n    assert button.text == 'Save'\n",
                       encoding="utf-8")
    old_locator = commit("Test the Save button by name")
    for head, path in ((rename, "src/button.html"), (old_locator, "tests/test_button_name.py")):
        assert repo.git("diff", "--name-only", base, head, cwd=client) == path
        event_sha = pr_checkout(head)
        assert event_sha != head
        passed = check(head, event_sha)
        assert passed.returncode == 0 and "1 passed" in passed.stdout, passed.stdout + passed.stderr

    # GitHub chooses the group after separate admissions. Simulate the first
    # change in the queue base, distinct from main and the submitted PR head.
    queue_base = repo.git("commit-tree", f"{rename}^{{tree}}", "-p", base,
                          "-m", "Simulated first queue squash", cwd=client)
    assert queue_base not in (base, rename)
    for name in ("Save", "Publish"):
        if name == "Publish":
            repo.git("checkout", "--detach", old_locator, cwd=client)
            locator.write_text(locator.read_text(encoding="utf-8").replace("'Save'", "'Publish'"),
                               encoding="utf-8")
        test_head = old_locator if name == "Save" else commit("Test the Publish button by name")
        tree = repo.git("merge-tree", "--write-tree", queue_base, test_head, cwd=client)
        queue_head = repo.git("commit-tree", tree, "-p", queue_base, "-p", test_head,
                              "-m", "Combine queued pull requests", cwd=client)
        result = check(test_head, pr_checkout(test_head), queue_head, queue_base)
        output = result.stdout + result.stderr
        if name == "Save":
            assert result.returncode != 0, output
            assert "tests/test_button_name.py::test_button_name" in output, output
            assert "assert 'Publish' == 'Save'" in output, output
        else:
            assert result.returncode == 0 and "1 passed" in output, output
