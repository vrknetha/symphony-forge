"""Init and upgrade must deliver test jobs with Node ready before pnpm."""
import json

import pytest

from test_close import env  # noqa: F401
from test_testplace_workflow import _jobs
from test_upgrade_command import RELEASE, unsynced_up  # noqa: F401
from test_upgrade_skips_model_review import _ready

STORY = "FIX-THE-GENERATED-WORKFLOW-TRIES-TO-INSTALL"
pytestmark = pytest.mark.platform


def _assert_bootstrap(workflow):
    jobs = _jobs(workflow)
    for name in ("tests", "full-suite"):
        job = jobs[name]
        node = job.index("uses: actions/setup-node@")
        pnpm = job.index("uses: pnpm/action-setup@")
        assert node < pnpm < job.index("forge test")
        assert 'node-version: ">=24"' in job[node:pnpm]
        assert job[pnpm:].splitlines()[0] == "uses: pnpm/action-setup@v6"


def test_1_init_and_pnpm_12_upgrade_set_up_node_before_pnpm(unsynced_up):
    up = _ready(unsynced_up, False, "--starter")
    path = ".github/workflows/forge.yml"
    initial = (up.repo.path / path).read_text("utf-8")

    package = json.loads((up.repo.path / "package.json").read_text("utf-8"))
    package["packageManager"] = "pnpm@12.0.0"
    up.on_main("package.json", json.dumps(package))
    upgraded = up.run(RELEASE)
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    _assert_bootstrap(up.show(path))
    _assert_bootstrap(initial)
