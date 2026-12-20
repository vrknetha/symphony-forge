"""A worker stops at the five-file limit and reports the refusal to the coordinator."""
import pytest

from test_board_status_and_times import _fix, client  # noqa: F401

STORY = "FIX-WORKER-ALLOWANCE"
REFUSAL = "A worker cannot record this allowance. Stop and report this refusal to the coordinator."


@pytest.mark.parametrize("who", ["marker", "coordinator"])
def test_1_worker_cannot_record_its_own_fix_allowance(client, who, monkeypatch):
    tree = _fix(client)
    if who == "marker":
        monkeypatch.setenv("FORGE_WORKER", "1")
    result = client.forge("fix", "allow-large", "Rename one label everywhere", cwd=tree)
    if who == "coordinator":
        assert result.returncode == 0, result.stderr
        assert "may now go over the fix limit." in result.stdout
    else:
        assert result.returncode != 0
        assert REFUSAL in result.stderr
