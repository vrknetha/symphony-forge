"""A coordinator note starts work if land is killed while the note is routed."""

from test_close import env  # noqa: F401
from test_land import ITEM, _fix, _workers, land  # noqa: F401
from test_round_notes import _finish_refusal_process, _pause_refusal

STORY = "FIX-AN-INTERRUPTED-LAND-RUN-CAN-LEAVE-FORGE"


def test_1_work_starts_with_the_note_after_land_is_killed(land):
    _fix(land, "working", worked=True)
    note = "Keep the greeting in the readme."
    with _pause_refusal(land, "land-checks", "checks", "_wait", "True", "land", ITEM) as (owner, _):
        # The second queue check follows the first attempt to take land's lock.
        second_check = "hasattr(original, 'checked_once') or setattr(original, 'checked_once', True)"
        with _pause_refusal(land, "work-note", "round_notes", "queue", second_check,
                            "work", ITEM, "--note", note) as (work, resume):
            owner.kill()
            owner.communicate(timeout=30)
            assert owner.returncode != 0
            result = _finish_refusal_process(work, resume)

    assert result.returncode == 0, result.stdout + result.stderr
    [build] = _workers(land)
    assert f"## From the coordinator\n\n{note}" in build["brief"]
