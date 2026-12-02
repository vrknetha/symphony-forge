"""Full reviews keep shared guidance and load app rules where they apply."""

from test_close import env  # noqa: F401 (fixture)
from test_score_notes import _client_repo as setup_client

STORY = "FORGE-GUIDECUT-1"


def test_3_close_loads_app_rules_by_change(env):
    # The database review test proves delivery to a client. It cannot catch excess
    # guidance in Forge source reviews or rules missing from either starter review.
    repo = env.repo
    source = repo.path
    setup_client(env, env.tmp, False)
    client = repo.path
    repo.path = source
    config = (repo.path / "forge.toml").read_text(encoding="utf-8")
    env.commit(repo.path, "forge.toml", config + 'repo = "forge-source"\n', "Set the Forge repo kind")
    repo.git("push", "-q", "origin", "main")

    def review(label, path, content, *, app_rules):
        item, _ = env.start(
            label, f"fix/{label}", f".factory/fixes/{label}.json",
            {"kind": "fix", "why": "Update review fixture", "done_when": "The change is ready"},
            {path: content},
        )
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        prompt = env.prompt()
        assert ("Module tables: <the query>" in prompt) == app_rules, label
        assert "## How to report" in prompt
        assert "## Scores" in prompt
        assert "The coordinator's rulings and dismissals on this branch so far" in prompt
        assert "$rulings" not in prompt
        assert "Your working folder is a read-only checkout" in prompt
        return prompt

    source_only = review("forge-code", "src/forge/review.py", "# Review fixture\n", app_rules=False)
    for starter in ("starter", "starter-python"):
        prompt = review(starter, f"src/forge/templates/{starter}/README.md",
                        "# Starter fixture\n", app_rules=True)
        assert len(prompt) - len(source_only) >= 5_000

    repo.path = client
    review("client-docs", "docs/booking.md", "# Booking rules\n", app_rules=True)
    review("client-app", "apps/api/app.py", "print('booked')\n", app_rules=True)
