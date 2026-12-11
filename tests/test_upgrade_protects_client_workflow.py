"""A Forge upgrade moves client steps into a repo-owned action."""

import pytest
import yaml

from test_setup import _fresh_client
from test_upgrade_command import RELEASE, env, unsynced_up, up  # noqa: F401

STORY = "FIX-A-FORGE-UPGRADE-SILENTLY-REMOVED-THE-CLI"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("steps", [
    ("Terraform check",),
    ("actions/setup-go@v5", "Install gcc"),
    ("Terraform check", "actions/setup-go@v5", "Install gcc"),
])
def test_1_upgrade_moves_client_steps_into_the_setup_called_by_ci(up, steps):
    path = ".github/workflows/forge.yml"
    setup = ".github/actions/forge-setup/action.yml"
    additions = {
        "Terraform check": "      - name: Terraform check\n        run: terraform fmt -check\n",
        "actions/setup-go@v5": "      - uses: actions/setup-go@v5\n        with: {go-version: '1.24'}\n",
        "Install gcc": "      - name: Install gcc\n        run: sudo apt-get install gcc\n",
    }
    workflow = (up.repo.path / path).read_text(encoding="utf-8")
    if (up.repo.path / setup).exists():
        up.on_main(setup, None)
    header, body = workflow.split("\n", 1)
    if body.startswith("# Generated workflow digest: "):
        body = body.split("\n", 1)[1]
    workflow = header.replace(";", "-legacy;", 1) + "\n" + body
    hook = "      - uses: ./.github/actions/forge-setup\n"
    workflow = workflow.replace(hook + "        if: steps.parent-tests.outputs.reuse != 'true'\n", "")
    workflow = workflow.replace(hook, "")
    up.on_main(path, workflow, "Save earlier generated workflow")
    before, job = workflow.split("  tests:\n", 1)
    marker = "    steps:\n"
    custom = before + "  tests:\n" + job.replace(
        marker, marker + "".join(additions[name] for name in steps), 1)
    up.on_main(path, custom, "Add client checks to CI")

    result = up.run(RELEASE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert up.env.gh_calls("pr", "create")
    migrated = yaml.safe_load(up.show(setup))["runs"]["steps"]
    assert [step.get("name", step.get("uses")) for step in migrated] == list(steps)
    for name, step in zip(steps, migrated):
        expected = yaml.safe_load(additions[name])[0]
        assert {key: step[key] for key in expected} == expected
    updated = yaml.safe_load(up.show(path))["jobs"]["tests"]["steps"]
    assert any(step.get("uses") == "./.github/actions/forge-setup" for step in updated)
    assert all(step.get("name", step.get("uses")) not in steps for step in updated)


def test_2_init_creates_client_setup_and_sync_preserves_client_edits(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stderr
    setup = ".github/actions/forge-setup/action.yml"
    original = repo.git("show", f"HEAD:{setup}", cwd=client)
    steps = yaml.safe_load(original)["runs"]["steps"]
    assert all(step.get("run") == ":" for step in steps)
    workflow = yaml.safe_load(repo.git("show", "HEAD:.github/workflows/forge.yml", cwd=client))
    assert any(step.get("uses") == "./.github/actions/forge-setup"
               for step in workflow["jobs"]["tests"]["steps"])

    repo.git("switch", "-c", "client-setup", cwd=client)
    edited = original.replace("Set up tools and run client checks", "Install the client tools").encode("utf-8")
    assert edited != original.encode("utf-8")
    (client / setup).write_bytes(edited)
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stderr
    assert (client / setup).read_bytes() == edited
