"""Forge's extra workflow selects plugin and dispatch changes on pull requests.

Test-audit: The workflow is GitHub's configuration boundary. An absent job
condition, a dependency on selection or an incorrect path filter skips necessary
checks or restores unused runners. Existing platform matrix tests do not check
plugin admission or the installed-forge event guard. No seam is added.
Source inspection is the cheapest independent guard for this config contract.
"""
import re
import shlex
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

from test_ci_limits_pull_requests_to_linux import expression

STORY = "FIX-TRIM-FORGE-CI-JOBS"
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.platform
def test_1_pull_requests_filter_plugin_changes():
    workflow = (ROOT / ".github/workflows/forge-next.yml").read_text(encoding="utf-8")
    # Filter pull requests without a separate selector runner. The installed
    # checks keep their nightly, release tag, and manual triggers.
    trigger = workflow.split("\n  pull_request:\n", 1)[1].split("\n  push:\n", 1)[0]
    paths = [shlex.split(value)[0] for value in re.findall(r"^      - (.+)$", trigger, re.M)]
    assert sorted(paths) == [
        ".claude-plugin/marketplace.json",
        ".github/workflows/forge-next.yml",
        "src/forge/mod/**",
        "tests/test_dispatch.py",
    ]
    plugin, rest = workflow.split("\n  plugin:\n", 1)[1].split("\n  installed-forge:\n", 1)
    installed, dispatch = rest.split("\n  dispatch:\n", 1)
    assert "os: [ubuntu-24.04, macos-latest, windows-latest]" in dispatch
    assert not re.search(r"^    (?:if|needs):", dispatch, re.M)
    # The plugin needs to run when a path matches.
    assert not re.search(r"^    needs:", plugin, re.M), "Plugin checks must run independently"
    plugin_guard = re.search(r"^    if: (.+)$", plugin, re.M)
    permitted = not plugin_guard or bool(expression(
        "${{ " + plugin_guard[1] + " }}", event_name="pull_request"))
    for path, expected in [
        ("src/forge/mod/index.ts", True),
        ("src/forge/mod/.claude-plugin/plugin.json", True),
        (".claude-plugin/marketplace.json", True),
        (".github/workflows/forge-next.yml", True),
        ("src/forge/runner.py", False),
        ("src/forge/runner_events.py", False),
        ("tests/test_runner_events.py", False),
        ("tests/test_dispatch.py", True),
        ("src/forge/stops.py", False),
        ("src/forge/sync.py", False),
        ("src/forge/merge.py", False),
        ("src/forge/land.py", False),
        ("src/forge/approval.py", False),
        ("src/forge/close.py", False),
        ("docs/README.md", False),
        (".github/workflows/forge.yml", False),
    ]:
        assert (permitted and any(fnmatchcase(path, pattern) for pattern in paths)) == expected, path
    assert "os: [ubuntu-24.04, macos-latest, windows-latest]" in installed
    installed_guard = re.search(r"^    if: (.+)$", installed, re.M)
    assert installed_guard, "installed-forge must guard its trigger events"
    for event, ref, expected in [
        ("schedule", "refs/heads/main", True),
        ("workflow_dispatch", "refs/heads/main", True),
        ("push", "refs/tags/v1.2.3", True),
        ("push", "refs/heads/main", False),
        ("push", "refs/tags/other", False),
        ("pull_request", "refs/pull/5/merge", False),
    ]:
        assert bool(expression(
            "${{ " + installed_guard[1] + " }}", event_name=event, ref=ref)) == expected, (event, ref)
    assert "  schedule:\n    - cron: '17 3 * * *'" in workflow
    assert "  workflow_dispatch:\n" in workflow
    assert "  push:\n    tags: ['v*']" in workflow
