"""Score lines and dispositions for deterministic inputs."""
import pytest

from forge.score import bar, parse

STORY = "FORGE-TESTCPU-1"


@pytest.mark.parametrize(("text", "scores"), [
    ("Gain 4, Work 2, Harm 2\nRaise: Functional", (4, 2, 2)),
    ("Raise: Plan gap\n   Gain 3, Work 2, Harm 2\n", (3, 2, 2)),
    ("Gain 3, Work 2, Harm 1.5\nDemo cannot finish", None),
    ("Evidence from before scores", None),
], ids=["review-line", "indented-reader-line", "fractional-harm", "unscored"])
def test_2_score_line_accepts_only_whole_scores_in_range(text, scores):
    assert parse(text) == scores


@pytest.mark.parametrize(("scores", "outcome"), [
    ((5, 5, 1), "block"),
    ((1, 5, 4), "block"),
    ((2, 5, 5), "block"),
    ((4, 1, 1), "fix now"),
    ((4, 2, 2), "fix now"),
    ((3, 1, 3), "fix now"),
    ((3, 2, 3), "fix now"),
    ((3, 1, 1), "follow-up"),
    ((3, 2, 2), "follow-up"),
    ((3, 3, 3), "follow-up"),
    ((4, 3, 2), "follow-up"),
    ((2, 1, 1), "live with"),
    ((1, 1, 3), "live with"),
    ((2, 2, 3), "live with"),
], ids=[
    "top-gain", "high-harm", "top-harm", "gain-four-cheap", "gain-four-work-two",
    "gain-three-harm-three-cheap", "gain-three-harm-three-work-two", "low-harm-cheap",
    "low-harm-work-two", "harm-three-work-three", "gain-four-work-three",
    "gain-two-low-harm", "gain-one-harm-three", "gain-two-harm-three",
])
def test_4_scores_choose_a_disposition(scores, outcome):
    assert bar(scores) == outcome
