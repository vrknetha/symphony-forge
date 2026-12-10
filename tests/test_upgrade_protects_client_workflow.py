"""A Forge upgrade stops before it removes client work from a generated workflow."""

import pytest

from test_upgrade_command import RELEASE, env, unsynced_up, up  # noqa: F401

STORY = "FIX-A-FORGE-UPGRADE-SILENTLY-REMOVED-THE-CLI"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("steps", [
    ("Terraform check",),
    ("actions/setup-go@v5", "Install gcc"),
    ("Terraform check", "actions/setup-go@v5", "Install gcc"),
])
def test_1_upgrade_names_every_lost_client_step_before_it_writes_or_opens_a_pr(up, steps):
    path = ".github/workflows/forge.yml"
    additions = {
        "Terraform check": "      - name: Terraform check\n        run: terraform fmt -check\n",
        "actions/setup-go@v5": "      - uses: actions/setup-go@v5\n        with: {go-version: '1.24'}\n",
        "Install gcc": "      - name: Install gcc\n        run: sudo apt-get install gcc\n",
    }
    workflow = (up.repo.path / path).read_text(encoding="utf-8")
    marker = "    steps:\n"
    custom = workflow.replace(marker, marker + "".join(additions[name] for name in steps), 1)
    up.on_main(path, custom, "Add client checks to CI")

    result = up.run(RELEASE)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "Forge upgrade would remove client workflow entries" in result.stderr
    assert path in result.stderr
    for name in steps:
        assert name in result.stderr
    assert (up.folder / path).read_bytes() == (up.repo.path / path).read_bytes()
    assert not up.env.gh_calls("pr", "create")
