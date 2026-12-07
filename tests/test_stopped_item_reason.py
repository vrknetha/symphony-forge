"""A stop gives the owner and the next builder the same reason."""
import json
import os
import sys
from pathlib import Path

import pytest

from test_close import env  # noqa: F401
from test_land import ITEM, _agent, _workers, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (  # noqa: F401
    _install_multi_gh, _runner_exited, _wait_for, runner_cleanup,
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier, _notices

STORY = "FIX-A-STOPPED-ITEM-CAN-SHOW-AN-EMPTY-HEADING"


@pytest.mark.platform
@pytest.mark.parametrize("command, evidence", [
    ("close", "test"), ("runner", "test"), ("runner", "proof"), ("close", "refusal"),
    ("close", "github"), ("runner", "github"),
])
def test_1_stopped_item_reports_first_failure(command, evidence, land, tmp_path, monkeypatch):
    _install_multi_gh(land, tmp_path)
    github_error = "GitHub does not allow this account to open pull requests."
    if evidence == "github":
        gh = land.repo.bin / "gh"
        shebang, _, stub = gh.read_text("utf-8").partition("\n")
        gh.write_text(f"{shebang}\nimport sys\n"
                      f"if sys.argv[1:3] == ['pr', 'create']:\n    sys.exit({github_error!r})\n"
                      + stub, "utf-8")
    python = Path(sys.executable).as_posix()
    test = f'"{python}" -m pytest -q -p no:cacheprovider'
    _agent(land, f'test_place = "local"\ntest = {json.dumps(test)}\nfast_test = {json.dumps(test)}\n')
    if evidence == "refusal":
        config = (land.repo.path / "forge.toml").read_text("utf-8")
        land.commit(land.repo.path, "forge.toml", config.replace('test_place = "local"', 'test_place = "ci"')
                    .replace('checks = ["tests", "forge-pr-check"]', 'checks = []'))
        land.repo.git("push", "-q", "origin", "main")
    started = land.repo.forge("fix", "start", "Show the greeting", "--done", "The greeting appears", "--slug", ITEM)
    assert started.returncode == 0, started.stderr
    tree = tmp_path / f"repo-fix-{ITEM}"
    land.commit(tree, "tests/test_example.py",
                "def test_first():\n    assert False\n\ndef test_second():\n    assert False\n",
                "Add tests\n\nProof list:\n- Done when: `tests/test_example.py::test_first`"
                if evidence == "test" else "Add tests")
    reason = {
        "test": "- tests/test_example.py::test_first",
        "proof": "Done-when proof: The fix's Done-when line names no test in the Proof list.",
        "refusal": "forge.toml runs change tests in CI but names no checks.",
        "github": f"gh pr failed: {github_error}",
    }[evidence]
    if command == "runner":
        notice_log = _install_notifier(land)
        monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
        monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0.05")
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        wake = land.repo.forge("next")
        assert wake.returncode == 0, wake.stderr
        _wait_for(lambda: _runner_exited(tmp_path), timeout=45)
        monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    else:
        stopped = land.close(ITEM)
        assert stopped.returncode != 0 and reason in stopped.stdout + stopped.stderr
    report = land.repo.forge("next")
    assert f"{ITEM} needs you:\n{reason}\n" in report.stdout, report.stdout + report.stderr
    if command == "runner" and os.name != "nt":
        assert any(any(body.startswith(reason + "\n") for body in args)
                   for args in _notices(notice_log)), _notices(notice_log)
    if command == "close" or evidence == "github":
        worked = land.repo.forge("work", ITEM)
        assert worked.returncode == 0, worked.stdout + worked.stderr
    assert _workers(land)[-1]["brief"].startswith(f"## Why Forge stopped\n\n{reason}\n")
