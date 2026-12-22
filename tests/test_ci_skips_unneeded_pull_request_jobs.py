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


@pytest.mark.platform
def test_2_pull_requests_isolate_slack_windows_workflow():
    slack_workflow = (ROOT / ".github/workflows/slack-windows.yml").read_text(encoding="utf-8")
    next_workflow = (ROOT / ".github/workflows/forge-next.yml").read_text(encoding="utf-8")

    slack_trigger = slack_workflow.split("\n  pull_request:\n", 1)[1].split("\n  push:\n", 1)[0]
    slack_paths = [shlex.split(value)[0] for value in re.findall(r"^      - (.+)$", slack_trigger, re.M)]
    assert sorted(slack_paths) == [
        ".github/workflows/slack-windows.yml",
        "src/forge/slack*.py",
        "src/forge/state/slack*.py",
        "src/forge/workflows/slack*.py",
        "tests/test_slack_windows.py",
        "tests/test_upgrade_to_installed_release.py",
    ]

    next_trigger = next_workflow.split("\n  pull_request:\n", 1)[1].split("\n  push:\n", 1)[0]
    next_paths = [shlex.split(value)[0] for value in re.findall(r"^      - (.+)$", next_trigger, re.M)]

    for path, expect_slack, expect_next in [
        ("src/forge/slack.py", True, False),
        ("src/forge/slack_inbox.py", True, False),
        ("src/forge/slack_platform.py", True, False),
        ("src/forge/state/slack_inbox.py", True, False),
        ("src/forge/workflows/slack_service.py", True, False),
        ("tests/test_slack_windows.py", True, False),
        ("tests/test_upgrade_to_installed_release.py", True, False),
        (".github/workflows/slack-windows.yml", True, False),
        ("src/forge/mod/index.ts", False, True),
        (".claude-plugin/marketplace.json", False, True),
        (".github/workflows/forge-next.yml", False, True),
        ("tests/test_dispatch.py", False, True),
        ("src/forge/runner.py", False, False),
        ("docs/README.md", False, False),
        (".github/workflows/forge.yml", False, False),
    ]:
        assert any(fnmatchcase(path, pattern) for pattern in slack_paths) == expect_slack, path
        assert any(fnmatchcase(path, pattern) for pattern in next_paths) == expect_next, path

    assert "runs-on: windows-latest" in slack_workflow
    assert "timeout-minutes: 10" in slack_workflow
    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in slack_workflow
    assert "  push:\n    tags: ['v*']" in slack_workflow
    assert "  schedule:\n    - cron: '17 3 * * *'" in slack_workflow
    assert "  workflow_dispatch:\n" in slack_workflow
    assert "-o faulthandler_timeout=120 --timeout=150 --timeout-method=thread" in slack_workflow
    assert "--junitxml=slack-windows.xml" in slack_workflow
    assert "tests/test_slack_windows.py" in slack_workflow
    assert (
        "tests/test_upgrade_to_installed_release.py::"
        "test_2_earlier_starter_repos_upgrade_and_sync_with_the_installed_ui_wheel"
    ) in slack_workflow
    assert "'skipped'" in slack_workflow
