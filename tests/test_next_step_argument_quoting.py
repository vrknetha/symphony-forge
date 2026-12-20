"""Printed recovery commands omit needless quotes and retain shell protection.

Test-audit: the release hook owns the observable next command. Always quoting
on Windows breaks its plain-filename contract; removing all quotes breaks names
with spaces or shell operators. Plain names use the same safe set as POSIX
shlex.quote, so both platforms print them alike; Windows keeps double quotes
for any name that needs quoting. Existing tests exercise only the host platform.
The launcher selects the quote function's OS without changing its logic or adding
a production seam. Only GitHub is faked at the external boundary.
"""
import json

import pytest

from conftest import _install
from test_testplace_fullrun import _set_status

STORY = "on-windows-the-printed-next-step-puts-do"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("platform,workflow,expected,adopted", [
    ("posix", "nightly.yml", "nightly.yml", False),
    ("nt", "nightly.yml", "nightly.yml", False),
    ("posix", "nightly@2am.yml", "nightly@2am.yml", False),
    ("nt", "nightly@2am.yml", "nightly@2am.yml", False),
    ("posix", "nightly & tests.yml", "'nightly & tests.yml'", False),
    ("nt", "nightly & tests.yml", '"nightly & tests.yml"', False),
])
def test_1_nightly_next_command_quotes_only_when_needed(repo, gh, platform, workflow, expected, adopted):
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nchecks = ["tests", "forge-pr-check"]\n'
               f'full_suite_workflow = {json.dumps(workflow)}\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "-q", "-m", "Configure nightly tests")
    repo.git("push", "-q", "origin", "main")
    shim = (repo.bin / "forge").read_text("utf-8")
    override = (
        "from forge.workflows import repo_runtime as repo\nfrom types import FunctionType, SimpleNamespace\n"
        "repo.quote = FunctionType(repo.quote.__code__, "
        f"dict(repo.quote.__globals__, os=SimpleNamespace(name={platform!r})))\n"
    )
    _install(repo.bin, "forge", shim.replace("from forge.cli import main", override + "from forge.cli import main"))
    sha = repo.git("rev-parse", "origin/main")
    _set_status(gh, sha, None)
    refused = repo.forge("hook", "pre-push", input=f"refs/tags/v1.0.0 {sha} refs/tags/v1.0.0 {'0' * 40}\n")
    assert refused.returncode != 0
    assert f"gh workflow run {expected} --ref main" in refused.stderr
