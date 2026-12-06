"""A part's design copies and documentation do not trigger a size warning."""
import tomllib

import pytest

from test_close import GREEN, STORY_DOC, env  # noqa: F401
from test_setup import _fresh_client
from test_upgrade_command import unsynced_up  # noqa: F401

STORY = "part-size-code-only"


@pytest.mark.parametrize("adoption", ["new init"], ids=["new init"])
def test_1_close_counts_code_without_design_copies_or_markdown(unsynced_up, adoption):
    # Audit: real close must show no warning for 300 code lines even with 600 design lines.
    # The main size test covers tests/plans, but not every design or Markdown path.
    # Only external tools are faked; no seam supplies the size decision.
    up = unsynced_up
    env = up.env
    settings = up.toml()
    up.version = tomllib.loads(settings)["version"]
    client, made = _fresh_client(up.repo, env.gh, up.tmp)
    assert made.returncode == 0, made.stdout + made.stderr
    up.repo.path = client
    # Give the new client the close harness's worker and check configuration.
    up.on_main("forge.toml", settings, "Configure test worker")
    # The approval harness simulates the human's commits and merges on main.
    up.repo.git("config", "core.hooksPath", (up.tmp / "no-hooks").as_posix())
    env.checks(GREEN)
    changes = {
        "app.py": "value = 1\n" * 300,
        "docs/board-design/screen.dc.html": "<div>Design</div>\n" * 600,
        "README.md": "Documentation\n" * 600,
        "notes/DESIGN.MD": "Design notes\n" * 600,
        "plans/notes.txt": "Builder notes\n" * 600,
        ".factory/design.html": "Design copy\n" * 600,
        "tests/test_app.py": "assert True\n" * 600,
    }
    item, _ = env.start_approved_task(STORY_DOC, changes=changes)
    reviews = len(env.review_calls())
    publications = len(env.gh_calls("pr", "create"))

    done = env.close(item)

    assert done.returncode == 0, done.stdout + done.stderr
    assert "Warning: This part changes" not in done.stdout + done.stderr
    assert len(env.review_calls()) == reviews + 1
    assert len(env.gh_calls("pr", "create")) == publications + 1
    for host in (".codex", ".claude"):
        guide = " ".join((up.repo.path / host / "skills/forge/plan-reference.md").read_text("utf-8").split())
        assert "outside tests, Markdown files, docs/, plans/ and .factory/." in guide
