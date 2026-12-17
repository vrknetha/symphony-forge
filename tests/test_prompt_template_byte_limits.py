"""Keep the three routine prompt templates below their byte budgets."""
from conftest import ROOT

STORY = "routine-forge-runs-still-carry-rarely-us"


def test_1_routine_prompt_templates_fit_their_byte_limits():
    limits = {"skill.md": 63_000, "brief.md": 48_000, "review.md": 43_500}
    over_budget = []
    for name, limit in limits.items():
        size = len((ROOT / "src/forge/templates" / name).read_bytes())
        if size > limit:
            over_budget.append(f"{name}: {size:,} bytes exceeds the {limit:,}-byte limit")
    assert not over_budget, "\n".join(over_budget)
