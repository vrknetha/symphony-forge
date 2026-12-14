"""Both hosts need actionable database guidance before the first close."""

import pytest

from test_setup import _fresh_client

STORY = "FORGE-DB-BOUNDARIES-1"


def assert_boundary_guides(client):
    for host in (".claude", ".codex"):
        for guide in ("forge/close-reference.md", "database/SKILL.md"):
            path = client / host / "skills" / guide
            text = " ".join(path.read_text("utf-8").split())
            assert "forge close" in text and "raw SQL" in text and "public service" in text, path
            assert "forge-db-ignore: <reason>" in text and "only that line" in text, path


@pytest.mark.platform
def test_5_init_installs_database_boundary_guides(repo, gh, tmp_path):
    # The skill inventory alone misses a stale close reference or missing waiver instructions.
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    assert_boundary_guides(client)
