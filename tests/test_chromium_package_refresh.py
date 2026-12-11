"""Ubuntu package setup at the starter command and generated workflow boundaries.

The starter must refresh the package list directly before installing Chromium.
Generated CI must refresh it before the test command, including when Forge
regenerates an older workflow.
Omitting either refresh can leave Playwright with stale package URLs. The
affected-starter tests check selection and the CI workflow test checks test
routing. Neither checks package setup. No production seam is needed.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from test_setup import _fresh_client
from test_testplace_workflow import _jobs

STORY = "FIX-CLIENT-CI-CAN-FAIL-BEFORE-ANY-BROWSER-TE"


@pytest.mark.platform
@pytest.mark.parametrize("starter", ["react", "python"])
def test_1_ubuntu_refreshes_packages_before_chromium_setup(repo, gh, tmp_path, starter):
    client, initialized = _fresh_client(repo, gh, tmp_path, "--starter", starter)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    workflow = client / ".github/workflows/forge.yml"

    def check_workflow():
        for job, command in (("tests", "forge test --change"), ("full-suite", "forge test --full")):
            steps = re.split(r"(?m)^      - ", _jobs(workflow.read_text(encoding="utf-8"))[job])
            test_step = next(i for i, step in enumerate(steps) if command in step)
            refresh = steps[test_step - 1]
            assert "sudo apt-get update" in refresh, (job, refresh)
            assert "runner.os == 'Linux'" in refresh, (job, refresh)

    check_workflow()
    repo.git("checkout", "-b", "fix/upgrade-browser-ci", cwd=client)
    stale = re.sub(
        r"(?ms)^      - name: Refresh Ubuntu package list for Playwright\n.*?(?=^      - |\Z)",
        "",
        workflow.read_text(encoding="utf-8"),
    )
    stale_jobs = _jobs(stale)
    for job in ("tests", "full-suite"):
        assert "sudo apt-get update" not in stale_jobs[job]
    workflow.write_text(stale, encoding="utf-8")
    # Upgrade invokes the installed version's sync to regenerate this workflow.
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    check_workflow()

    node = shutil.which("node")
    assert node, "Node.js is required to list the starter's test commands"
    result = subprocess.run([node, "scripts/test.mjs", "--list"], cwd=client,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    commands = result.stdout.splitlines()
    install = next(i for i, line in enumerate(commands) if "playwright install --with-deps chromium" in line)
    if sys.platform == "linux" and (release := Path("/etc/os-release")).exists() and re.search(
            r'^ID="?ubuntu"?$', release.read_text(encoding="utf-8"), re.M):
        assert commands[install - 1] == "sudo apt-get update", commands
    else:
        assert "sudo apt-get update" not in commands, commands
