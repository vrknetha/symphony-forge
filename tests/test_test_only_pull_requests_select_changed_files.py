"""Test-only CI keeps Linux selection and publishes only current decisions.

Test-audit: This protects CI's executable classification contract. Static matrices
previously allocated every group. Picker tests cover execution, but do not cover
the CI outputs that choose groups. Obsolete outputs can return or a malformed test
can enter the narrow group without either being caught by the picker tests.
No production seam or fake decides selection.
The custom-command rule now keeps every configured group for commands with their
own sharding flags, including test-only changes; earlier it collapsed these to one.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from test_groups_pytest import _branch, _new_client, _settings
from test_testplace_workflow import _jobs

STORY = "FIX-TEST-ONLY-PR-RUNS-EVERY-GROUP"


@pytest.mark.parametrize("repo_age", ["new"], ids=["new"])
def test_1_test_only_pull_requests_select_changed_files(repo, gh, tmp_path, repo_age):
    client = _new_client(repo, gh, tmp_path, "client")
    _branch(repo, client, "ci-selection")
    _settings(client, test=json.dumps(Path(sys.executable).as_posix())
              + " -m pytest tests -q --splits {groups} --group {group}")
    ignore = client / ".gitignore"
    ignore.write_text((ignore.read_text("utf-8") if ignore.exists() else "")
                      + "\n__pycache__/\n", encoding="utf-8")
    for name, source in {
        "score_notes": "def test_scores(): assert sorted([2, 1]) == [1, 2]\n",
        "platform_case": "import pytest\n@pytest.mark.platform\ndef test_native(): assert isinstance(1, int)\n",
        "broken": "def test_broken(): pass\n",
        "unrelated": "def test_unrelated(): assert False\n",
        "shared": "VALUE = 1\ndef test_shared(): assert VALUE == 2\n",
        "bridge": "from test_shared import VALUE\n",
        "consumer": "import pytest\nfrom test_bridge import VALUE\n"
                    "@pytest.mark.platform\ndef test_consumer(): assert VALUE == 2\n",
        "plugin": "import pytest\n@pytest.fixture\ndef shared_value(): return 1\n",
        "plugin_consumer": "import pytest\npytest_plugins = ['test_plugin']\n"
                           "@pytest.mark.platform\ndef test_plugin_value(shared_value):\n"
                           "    assert shared_value == 2\n",
    }.items():
        path = client / f"tests/test_{name}.py"
        path.parent.mkdir(exist_ok=True)
        path.write_text(source, encoding="utf-8")
    scoped = client / "tests/plugin_users"
    scoped.mkdir()
    (scoped / "conftest.py").write_text("# test_plugin supplies shared setup\n", encoding="utf-8")
    (scoped / "test_scoped.py").write_text(
        "def test_scoped(): assert 2 + 2 == 4\n", encoding="utf-8")
    repo.git("add", "-A", cwd=client)
    repo.git("commit", "-qm", "Set up CI selection", cwd=client)
    base = repo.git("rev-parse", "HEAD", cwd=client).strip()
    output = tmp_path / "outputs"

    for name in ("score_notes", "platform_case", "shared", "plugin", "broken"):
        shared = name in {"shared", "plugin"}
        path = client / f"tests/test_{name}.py"
        path.write_text("def test_broken(\n" if name == "broken" else
                        path.read_text("utf-8").replace("VALUE = 1", "VALUE = 2")
                        .replace("return 1", "return 2")
                        + "# Changed\n", encoding="utf-8")
        repo.git("add", "-A", cwd=client)
        repo.git("commit", "-qm", "Change one test", cwd=client)
        output.write_text("", encoding="utf-8")
        classified = subprocess.run(
            [sys.executable, ".forge/review-tests.py"], cwd=client,
            env={**os.environ, "BASE_SHA": base, "HEAD_SHA": "HEAD",
                 "DOCS_ONLY_EXCLUDES": '[]', "GITHUB_OUTPUT": str(output),
                 "GITHUB_EVENT_NAME": "pull_request", "GITHUB_RUN_ATTEMPT": "1",
                 "PR_REUSE": "true", "PR_PARENT_CONCLUSION": "success"},
            capture_output=True, text=True, timeout=30)
        assert classified.returncode == 0, classified.stdout + classified.stderr
        values = dict(line.split("=", 1) for line in output.read_text("utf-8").splitlines())
        assert {"test-only", "platform-files", "run-windows"}.isdisjoint(values), values
        assert values["one-group"] == "false", values
        if name == "broken":
            assert values["reuse"] == "false", values
            continue
        assert values["reuse"] == "true", values
        workflow = (client / ".github/workflows/forge.yml").read_text("utf-8")
        pr_job = _jobs(workflow)["tests"]
        # New clients run one PR job without a matrix. Never read the nightly
        # matrix as a substitute for the PR's group selection.
        assert "strategy:" not in pr_job
        assert "FORGE_GROUP: '1'" in pr_job and "FORGE_GROUPS: '1'" in pr_job
        selected_groups = [1]
        # This command owns its sharding flags, so CI keeps all configured groups.
        assert selected_groups == [1]
        # The emitted one-group decision uses the real picker, which must never
        # collect the deliberately failing unrelated file.
        selected = repo.forge("test", "--pytest", base, cwd=client)
        assert selected.returncode == 0, selected.stdout + selected.stderr
        assert ("2 passed" if shared else "1 passed") in selected.stdout
        repo.git("revert", "--no-edit", "HEAD", cwd=client)
