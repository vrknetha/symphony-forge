"""Upgrade replaces Terra review pins and reports each edit."""

import pytest

from test_upgrade_command import RELEASE, assert_ready, env, ours, unsynced_up, up  # noqa: F401

STORY = "FIX-EXISTING-REPOS-KEEP-TERRA-FOR-CODEX-REVI"
pytestmark = pytest.mark.platform


def test_1_upgrade_reports_and_replaces_terra_review_pins(up):
    # The installed-release test preserves custom models but has no Terra pins.
    # Use the real upgrade and inspect its committed settings, with no production seam.
    settings = up.toml() + (
        'models.light_review = { model = "gpt-6.1-terra" }\n'
        'models.explore.codex = { model = "gpt-6.1-terra", effort = "medium" }\n'
        '\n[models.review.codex]\n'
        "model = 'gpt-6.1-terra' # Keep the comment.\n"
        'effort = "max"\n'
        '\n[models.review.claude]\n'
        'model = "claude-sonnet-5-5"\n'
        'effort = "high"\n'
    )
    up.on_main("forge.toml", settings)
    reviews_before = up.env.review_calls()

    result = up.run(RELEASE)

    assert_ready(up, result, ours(up))
    for entry in ("models.review.codex", "models.light_review"):
        assert f"Set {entry} to gpt-6.2-sol at high effort in forge.toml." in result.stdout
    expected = settings.replace(
        'models.light_review = { model = "gpt-6.1-terra" }',
        'models.light_review = { model = "gpt-6.2-sol", effort = "high" }',
    ).replace(
        "model = 'gpt-6.1-terra' # Keep the comment.\neffort = \"max\"",
        "model = 'gpt-6.2-sol' # Keep the comment.\neffort = \"high\"",
    )
    old_version = settings.split('version = "', 1)[1].split('"', 1)[0]
    expected = expected.replace(f'version = "{old_version}"', f'version = "{RELEASE}"', 1)
    assert up.show("forge.toml") == expected.rstrip("\n")
    assert up.env.review_calls() == reviews_before
