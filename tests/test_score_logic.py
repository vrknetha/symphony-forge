"""Score lines and dispositions for deterministic inputs."""
import pytest

from forge.score import (
    RARE_REASON, added_work_value, bar, below_added_work_value, clear_dismissal, floored, holds, parse, remember,
)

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


@pytest.mark.parametrize(("body", "expected"), [
    ("Gain 4, Work 2, Harm 1\nAdds work: retry lookup; F 1 x H 2 = 2; 2 x C 2 = 4", (2, 4)),
    ("Gain 4, Work 2, Harm 1\nAdds work: retry lookup; F 1 × H 2 = 9; 2 × C 2 = 1", (2, 4)),
    ("Gain 4, Work 2, Harm 1\nAdds work: retry lookup; F 2 x H 2 = 4; 2 x C 2 = 99", (4, 4)),
    ("Gain 4, Work 2, Harm 1\nAdds work: a retry; F 1 x H 1 = 1; 2 x C = 4", (1, 4)),
    ("Gain 4, Work 2, Harm 1\nAdds work: a retry; F 1 x H 1 = 1; 2 x C = 5", None),
    ("Gain 4, Work 2, Harm 1\nAdds work: retry after a temporary failure", None),
], ids=[
    "explicit", "explicit-wrong-totals-unicode-x", "explicit-passing-wrong-doubled",
    "legacy", "legacy-invalid-doubled", "figureless",
])
def test_5_added_work_value_parses_explicit_legacy_and_figureless(body, expected):
    assert added_work_value(body) == expected


@pytest.mark.parametrize(("finding", "migration", "expected_below", "expected_floored", "expected_holds_p0"), [
    ({"priority": "P1", "title": "Retry lookup", "gain": 4, "work": 2, "harm": 1,
      "body": "Gain 4, Work 2, Harm 1\nAdds work: retry; F 1 x H 2 = 6; 2 x C 2 = 4"},
     False, True, False, False),
    ({"priority": "P1", "title": "Retry lookup", "gain": 4, "work": 2, "harm": 1,
      "body": "Gain 4, Work 2, Harm 1\nAdds work: retry; F 2 x H 2 = 4; 2 x C 2 = 4"},
     False, False, False, False),
    ({"priority": "P1", "title": "Low gain stays lived with", "gain": 2, "work": 2, "harm": 1,
      "body": "Gain 2, Work 2, Harm 1\nAdds work: retry; F 1 x H 1 = 1; 2 x C 2 = 4"},
     False, False, False, False),
    ({"priority": "P1", "title": "Security check", "gain": 4, "work": 2, "harm": 4,
      "body": "Gain 4, Work 2, Harm 4\nRaise: Security\nCase: rare - edge\nAdds work: guard; F 1 x H 2 = 2; 2 x C 2 = 4"},
     False, False, True, True),
    ({"priority": "P1", "title": "Data loss check", "gain": 4, "work": 2, "harm": 4,
      "body": "Gain 4, Work 2, Harm 4\nRaise: Data loss\nCase: rare - edge\nAdds work: guard; F 1 x H 2 = 2; 2 x C 2 = 4"},
     False, False, True, True),
    ({"priority": "P1", "title": "Migration check", "gain": 4, "work": 1, "harm": 4, "migration_floor": True,
      "body": "Gain 4, Work 1, Harm 4\nCase: rare - edge\nAdds work: backfill; F 1 x H 2 = 2; 2 x C 2 = 4"},
     False, False, True, True),
    ({"priority": "P1", "title": "Unfloored rare harm 4", "gain": 4, "work": 1, "harm": 4,
      "body": "Gain 4, Work 1, Harm 4\nCase: rare - operator edits file during saving"},
     False, False, False, False),
], ids=[
    "unfloored-below-bar", "unfloored-passes-bar", "gain-2-stays-lived-with",
    "security-rare-holds", "data-loss-rare-holds", "migration-floor-harm-4-rare-holds",
    "unfloored-rare-harm-4-non-blocking",
])
def test_6_below_added_work_value_and_floored_holds(
        finding, migration, expected_below, expected_floored, expected_holds_p0):
    assert below_added_work_value(finding, migration=migration) is expected_below
    assert floored(finding, migration=migration) is expected_floored
    assert holds(finding, "P0") is expected_holds_p0
    if not expected_floored and "Case: rare" in finding["body"]:
        assert holds(finding) is False


@pytest.mark.parametrize(("dismissal", "finding", "expected"), [
    ({"finding": 1, "because": "accepted by the owner: tracked elsewhere", "carried": True},
     {"priority": "P1", "title": "Flush writes", "gain": 4, "work": 2, "harm": 4,
      "body": "Gain 4, Work 2, Harm 4\nRaise: Data loss\nCase: rare - shutdown"},
     False),
    ({"finding": 1, "because": "known: Split into follow-up fix", "carried": True},
     {"priority": "P1", "title": "Flush writes", "gain": 4, "work": 2, "harm": 4,
      "body": "Gain 4, Work 2, Harm 4\nRaise: Data loss\nCase: rare - shutdown"},
     False),
    ({"finding": 1, "because": f"known: {RARE_REASON}", "carried": True},
     {"priority": "P1", "title": "Flush writes", "gain": 4, "work": 2, "harm": 4,
      "body": "Gain 4, Work 2, Harm 4\nRaise: Data loss\nCase: rare - shutdown"},
     True),
    ({"finding": 1, "because": "accepted by the owner: tracked elsewhere", "carried": True},
     {"priority": "P0", "title": "Flush writes", "gain": 5, "work": 2, "harm": 5,
      "body": "Gain 5, Work 2, Harm 5\nRaise: Data loss\nCase: normal use - crash"},
     True),
    ({"finding": 1, "because": "known: Split into follow-up fix", "carried": True},
     {"priority": "P0", "title": "Flush writes", "gain": 5, "work": 2, "harm": 5,
      "body": "Gain 5, Work 2, Harm 5\nRaise: Data loss\nCase: normal use - crash"},
     True),
], ids=[
    "carried-owner-accept-floored-rare-kept", "carried-split-floored-rare-kept",
    "carried-auto-rare-floored-cleared", "carried-owner-accept-literal-p0-cleared",
    "carried-split-literal-p0-cleared",
])
def test_7_clear_dismissal_and_remember_preserve_owner_decisions_and_refresh_rare(dismissal, finding, expected):
    assert clear_dismissal(dismissal, finding) is expected

    # remember refreshes a legacy automatic rare entry when the finding's floor makes it blocking,
    # while leaving an unfloored rare entry untouched.
    floored_entry = [{"title": "Flush writes", "file": "app.py", "line": 1, "gain": 4, "work": 2, "harm": 4,
                      "outcome": "follow-up", "reason": RARE_REASON, "round": 1, "area": "app.py", "security": False}]
    remember(floored_entry, {"findings": [{"priority": "P1", "title": "Flush writes", "file": "app.py", "line": 1,
                                           "gain": 4, "work": 2, "harm": 4,
                                           "body": "Gain 4, Work 2, Harm 4\nRaise: Data loss\nCase: rare - shutdown"}],
                             "dismissals": []}, 2, {})
    assert floored_entry[0]["outcome"] == "open"
    assert floored_entry[0]["reason"] == ""

    unfloored_entry = [{"title": "Rare note", "file": "app.py", "line": 1, "gain": 4, "work": 1, "harm": 4,
                        "outcome": "follow-up", "reason": RARE_REASON, "round": 1, "area": "app.py", "security": False}]
    remember(unfloored_entry, {"findings": [{"priority": "P1", "title": "Rare note", "file": "app.py", "line": 1,
                                             "gain": 4, "work": 1, "harm": 4,
                                             "body": "Gain 4, Work 1, Harm 4\nCase: rare - edge"}],
                               "dismissals": []}, 2, {})
    assert unfloored_entry[0]["outcome"] == "follow-up"
    assert unfloored_entry[0]["reason"] == RARE_REASON
