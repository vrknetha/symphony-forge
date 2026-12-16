"""Builders leave wider checks to CI on new and upgraded clients."""
import shutil

import pytest

from conftest import ROOT
from test_setup import _fresh_client
from test_worker import calls, install_claude

STORY = "builder-checks-own-repair-test"


@pytest.mark.parametrize("previous", [False], ids=["new-client"])
def test_1_builders_check_exact_repair_tests_before_committing(repo, gh, tmp_path, previous):
    # Prompt delivery is the contract; the Claude stub only records Forge's actual input.
    # The earlier adoption is release output from a text fixture, not today's sync output.
    if previous:
        shutil.copytree(ROOT / "tests/fixtures/adopted-v1.2.2/client", repo.path,
                        dirs_exist_ok=True)
    else:
        client, initialized = _fresh_client(repo, gh, tmp_path)
        assert initialized.returncode == 0, initialized.stdout + initialized.stderr
        repo.path = client
    repo.git("switch", "-q", "-c", "fix/ci-guidance")
    version = repo.forge("--version").stdout.split()[-1]
    config = (repo.path / "forge.toml").read_text("utf-8")
    config = config.replace('version = "v1.2.2"', f'version = "{version}"')
    config = config.replace('workers = "codex"', 'workers = "claude"').replace(
        'workers = "split"', 'workers = "claude"')
    repo.write("forge.toml", config)
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    repo.git("add", "-A")
    # Seed a landed setup before the client has an active fix, as the upgrade tests do.
    repo.git("-c", f"core.hooksPath={tmp_path / 'no-hooks'}", "commit", "--allow-empty", "-q", "-m",
             "Upgrade worker guidance")
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--ff-only", "fix/ci-guidance")
    repo.git("-c", f"core.hooksPath={tmp_path / 'no-hooks'}", "push", "-q", "origin", "main")
    log = install_claude(repo)
    started = repo.forge("fix", "start", "Check worker CI guidance", "--done",
                         "Workers leave CI to close", "--kind", "mechanical")
    assert started.returncode == 0, started.stdout + started.stderr
    for round_number in (1, 2):
        worked = repo.forge("work", "check-worker-ci-guidance")
        assert worked.returncode == 0, worked.stdout + worked.stderr
        call = calls(log)[-1]
        assert (bool(call["options"].get("resume"))) == (round_number == 2)
        brief = " ".join(call["brief"].split())
        assert "forge test --round " in brief
        assert "leave all automated tests" not in brief.lower()
        for host in (".codex", ".claude"):
            audit = " ".join((repo.path / host / "skills/test-audit/SKILL.md").read_text("utf-8").split())
            assert "wider related tests, lint and type checks stay in pull request CI." in audit
        assert "`forge close` pushes the committed branch and runs CI on every platform." in brief
        assert "CI output reaches you in your next round." in brief
        assert ("If you need CI evidence, commit and stop instead of asking the coordinator "
                "to push or run CI.") in brief
        # CI gates merging; workers record local proof without waiting for CI timings or results.
        assert "CI is the merge gate." in brief
        assert ("Commit your local proof in the `Proof list:` without waiting for CI results "
                "or timings.") in brief
