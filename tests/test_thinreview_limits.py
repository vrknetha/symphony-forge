"""Close converts ordinary findings to follow-ups at the review limit."""
import pytest

from test_close import blocked, env  # noqa: F401
from test_two_round_limit import client, note, published


STORY = "FORGE-THINREVIEW-1"


@pytest.mark.parametrize("repair", [False, True], ids=["full-review", "repair-review"])
def test_3_a_fix_names_follow_ups_after_its_only_full_review(env, repair):
    client(env, adopted=False)
    critical = note("P0", "Saving deletes the basket")
    minor = note("P1", "Saving loses punctuation")
    env.reviews(blocked(critical if repair else minor))
    item, where = env.start_fix()
    if repair:
        first = env.close(item)
        assert first.returncode == 1 and critical["title"] in first.stderr
        assert "One more round, split or accept?" not in first.stderr
        env.commit(where, "app.py", "print('basket saved')\n", "Fix basket saving")
        env.reviews(blocked(minor))

    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "Ready:" in closed.stdout
    if not repair:
        assert "Named follow-up at the round limit" in closed.stdout
    assert minor["title"] in published(env).split("Follow-ups:", 1)[1]
    assert len(env.review_calls()) == 1 + repair
