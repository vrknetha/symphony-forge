"""Pull request reruns select against the updated merge checkout.

Test-audit:
1. Protects changed-path selection on the new pull request merge checkout, including always-run
   tests, and the accepted BASE_SHA rules.
2. A rerun can use a stale base, skip a failing related test, or run tests added by an intervening
   default-branch change. Invalid event values can also select an unrelated commit.
3. New; closest test_1_pull_request_that_merged_the_default_branch_runs_normal_groups; proves the
   generated check selects related tests again after the default branch advances. That test checks
   the group count, not the tests selected by the rerun.
4. The test runs the generated workflow command through Forge. No production seam is needed.
"""
import json
import os
import subprocess
import sys

import pytest

from test_function_selection import SHOP, _map, _source_repo, _tests
from test_groups_pytest import _branch, _commit_setup, _group, _new_client, _settings
from test_merged_default_branch_pull_requests_run_normal_groups import _commit
from test_testplace_workflow import _jobs, _test_command

STORY = "FORGE-PRTESTS-1/SELECT"


@pytest.mark.platform
@pytest.mark.skipif(sys.platform == "win32", reason="A file retry needs pytest-timeout signal recovery")
def test_1_mapped_timeout_still_fails_when_an_always_run_test_passes(repo, tmp_path, monkeypatch):
    # The grouped fixture-change retry already picks the whole file. Only the release map
    # selects test_a here, so dropping it on retry would let its passing sibling hide the timeout.
    log = tmp_path / "ran.log"
    file = "tests/test_shop.py"
    timeout = "import pytest, threading\n@pytest.mark.timeout(0.2, method='signal')\n"
    shop_tests = (_tests(log, file, ["test_a"], timeout)
                  + "    threading.Event().wait(timeout=5)\n"
                  + _tests(log, file, ["test_b", "test_other"]))
    repo.write(".forge/always-tests.txt", f"{file}::test_other\n")
    cut = _source_repo(repo, tmp_path, log, shop_tests=shop_tests)
    repo.git("switch", "-qc", "change-a")
    repo.write("src/forge/shop.py", SHOP.replace("return 1", "return 10"))
    repo.git("commit", "-qam", "Change a")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv("FORGE_FUNCTION_MAP_PATH", str(_map(tmp_path / "map.gz", cut)))
    monkeypatch.setenv("FORGE_FUNCTION_MAP_TAG", "v9.9.9")

    results = [_group(repo, repo.path, monkeypatch, group, 2) for group in (1, 2)]
    output = "".join(result.stdout + result.stderr for result in results)
    ran = log.read_text("utf-8").splitlines()
    assert ran.count(f"{file}::test_a") == 2, output
    assert f"{file}::test_other" in ran and f"{file}::test_b" not in ran, output
    assert sum(result.returncode != 0 for result in results) == 1, output
    assert "Timeout" in output and "Flaky test files:" not in output, output


def test_2_pull_request_rerun_selects_again_after_main_moves(repo, gh, tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    client = _new_client(repo, gh, tmp_path, "rerun-client")
    _branch(repo, client, "rerun")
    _settings(client, test="pytest tests -q", groups=1, always_test=["tests/test_always.py"])
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    workflow = (client / ".github/workflows/forge.yml").read_text("utf-8")
    command = _test_command(_jobs(workflow)["tests"])
    log = tmp_path / "ran"
    (client / "src").mkdir(exist_ok=True)
    (client / "tests").mkdir(exist_ok=True)
    (client / "src/app.py").write_text("VALUE = 1\n", "utf-8")
    (client / "src/intervening.py").write_text("VALUE = 1\n", "utf-8")
    (client / "revision").write_text("first", "utf-8")
    for name, check in {
        "selected": "    assert Path('src/app.py').read_text().strip() == 'VALUE = 2' and revision == 'first'\n",
        "intervening": "    assert Path('src/intervening.py').is_file()\n",
        "always": "", "unrelated": "",
    }.items():
        (client / f"tests/test_{name}.py").write_text(
            "from pathlib import Path\n"
            f"def test_{name}():\n"
            "    revision = Path('revision').read_text()\n"
            f"    with open({json.dumps(log.as_posix())}, 'a') as runs:\n"
            f"        runs.write('{name}:' + revision + '\\n')\n" + check, "utf-8")
    _commit_setup(repo, client, "Prepare the pull request checks")
    original = repo.git("rev-parse", "HEAD", cwd=client)
    mine = {"src/app.py": "VALUE = 2\n"}
    branch = _commit(repo, client, tmp_path, [original], mine)
    first = _commit(repo, client, tmp_path, [original, branch], mine)
    advanced = _commit(repo, client, tmp_path, [original], {
        "src/intervening.py": "VALUE = 2\n", "revision": "second"})
    updated = _commit(repo, client, tmp_path, [advanced, branch], mine)
    side = _commit(repo, client, tmp_path, [original], {"side": "other"})

    def run(base, revision, warning=None):
        log.unlink(missing_ok=True)
        env = dict(os.environ, GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="pull_request",
                   FORGE_GROUP="1", FORGE_GROUPS="1")
        env.pop("BASE_SHA", None)
        if base is not None:
            env["BASE_SHA"] = base
        result = subprocess.run(command, shell=True, cwd=client, env=env, capture_output=True,
                                text=True, encoding="utf-8", timeout=60)
        output = result.stdout + result.stderr
        assert ("Ignoring BASE_SHA" in output) == bool(warning), output
        if warning:
            assert warning in output, output
        if revision == "first":
            assert result.returncode == 0, output
        else:
            assert result.returncode != 0 and "test_selected" in output, output
        assert sorted(log.read_text("utf-8").splitlines()) == [
            f"always:{revision}", f"selected:{revision}"], output

    repo.git("checkout", "--detach", first, cwd=client)
    run(original, "first")
    repo.git("update-ref", "refs/remotes/origin/main", advanced, cwd=client)
    repo.git("checkout", "--detach", updated, cwd=client)
    for base in (advanced, None, "", original):
        run(base, "second")
    run("bad-sha", "second", "40 lowercase hexadecimal")
    run("f" * 40, "second", "commit is missing")
    run(side, "second", "outside the history of HEAD")
    repo.git("update-ref", "-d", "refs/remotes/origin/main", cwd=client)
    run(advanced, "second")
