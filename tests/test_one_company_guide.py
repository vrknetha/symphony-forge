"""The company question ships to new apps."""
from __future__ import annotations

import pytest

from test_setup import _fresh_client

STORY = "FORGE-SINGLECO-1"


@pytest.mark.platform
@pytest.mark.parametrize("adoption", ["new init"])
def test_1_the_constitution_asks_one_or_many_companies_once(repo, gh, tmp_path, adoption):
    top, initialized = _fresh_client(repo, gh, tmp_path, "--starter")
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    assert "APP_COMPANIES=many" in (top / ".env.example").read_text("utf-8").splitlines()

    question = (
        'In an app whose .env.example has APP_COMPANIES, ask once: "Is the app for one company, '
        'or for many customer companies?" Write the answer under ## Defaults, set APP_COMPANIES '
        "to one or many in .env.example and in the host's settings, and ask it again only when "
        "the person wants to change it."
    )
    fixed_rule = (
        'When the answer is one company, also copy this line into ## Fixed rules: "- Built in: '
        "APP_COMPANIES=one makes a one-company app: corepack pnpm run setup:company "
        "(uv run --no-sync python -m app.setup_company in the Python starter) makes the company "
        'and its first admin, and people join only from an admin\'s invite."'
    )
    for host in (".claude", ".codex"):
        guide = (top / host / "skills/forge/SKILL.md").read_text("utf-8")
        constitution = guide.split("\n## App constitution\n")[1].split("\n## Upgrade Forge\n")[0]
        # This is the prompt delivered by init/sync, before the post-prototype interview.
        first_half = " ".join(constitution.split("After the customer's sign-off", 1)[0].split())
        assert question in first_half
        assert fixed_rule in first_half
        assert constitution.count("Is the app for one company, or for many customer companies?") == 1
