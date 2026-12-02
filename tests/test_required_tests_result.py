"""The generated required check uses a Bash-safe result variable."""
import re

import pytest

from test_fix_gate_on_split_checks import bash, jobs
from test_setup import _fresh_client

STORY = "FIX-WORKFLOW-GROUPS-RENAME"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("_kind", [pytest.param("new", id="new")])
def test_1_init_and_sync_keep_the_required_tests_result(repo, gh, tmp_path, _kind):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stderr
    repo.git("switch", "-q", "-c", "fix/result-variable", cwd=client)

    # The result aggregator belongs only to a genuinely split suite.
    settings = client / "forge.toml"
    text = re.sub(r"^groups = .*\n", "", settings.read_text("utf-8"), flags=re.M)
    text = re.sub(r'^test = .*$', 'test = "vitest run --shard={group}/{groups}"', text, flags=re.M)
    settings.write_text("groups = 3\n" + text, encoding="utf-8")
    assert repo.forge("sync", cwd=client).returncode == 0
    gate = jobs((client / ".github/workflows/forge.yml").read_text("utf-8"))["tests-passed"]
    # Use the environment key GitHub supplies, rather than choosing one in the test.
    variable = re.search(r"^          (\w+): \$\{\{ needs.tests.result \}\}$", gate, re.M)[1]
    assert variable == "TEST_GROUP_RESULT"
    command = re.search(r"run: (.+)$", gate, re.M)[1]
    for docs_check, result, docs_only, expected in [
        ("success", "success", "false", True),
        ("success", "failure", "false", False),
        ("success", "cancelled", "false", False),
        ("success", "skipped", "false", False),
        ("success", "skipped", "true", True),
        ("failure", "success", "false", False),
        ("failure", "skipped", "true", False),
    ]:
        checked = bash("-e", "-c", command, env={variable: result,
                       "DOCS_CHECK": docs_check, "DOCS_ONLY": docs_only})
        assert (checked.returncode == 0) == expected
