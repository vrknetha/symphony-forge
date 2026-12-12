"""One authorized merge can finish after six clean default branch advances."""

from test_close import env  # noqa: F401
from test_merge_rechecks_new_default_commits import check_merge_during_default_updates

STORY = "when-several-parts-finish-together-five"


def test_1_merge_finishes_after_six_clean_default_updates(env, tmp_path):
    check_merge_during_default_updates(env, tmp_path, "overlap", 6)
