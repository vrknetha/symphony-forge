"""A progress update cannot finish a native build round."""

import re
from pathlib import Path

from test_handback_writes_proof_list import _round
from test_workers_leave_settings_to_coordinator import client  # noqa: F401

STORY = "forge-treats-any-nonempty-builder-messag"


def test_1_waiting_update_leaves_round_open_until_report(client, monkeypatch, tmp_path):
    host, folder, offered = _round(client, monkeypatch, tmp_path)
    try:
        number = re.search(r"--round (\d+)", offered)[1]
        brief = Path(re.search(r"Read (.+\.fresh\.md) and follow it", offered)[1]).read_text("utf-8")
        (folder / "notes.txt").write_text("Correct spelling.\n", "utf-8")
        client.git("add", "notes.txt", cwd=folder)
        client.git("commit", "-qm", "Correct spelling", cwd=folder)
        args = ("handback", "correct-spelling", "--round", number, "--subagent", "worker")
        waiting = host.forge(*args, input="The change is committed. I am waiting for a background check.")
        assert waiting.returncode == 1
        assert "The build round stays open" in waiting.stderr
        assert "Report:" in waiting.stderr
        assert f"Next: forge handback correct-spelling --round {number}" in client.forge("next").stdout

        accepted = host.forge(*args, input="Report: Corrected the spelling and completed the check.")
        assert accepted.returncode == 0, accepted.stdout + accepted.stderr
        assert accepted.stdout.splitlines() == [
            f"Accepted the report for correct-spelling, round {number}. Next: forge close correct-spelling"
        ]
        assert "Next: forge close correct-spelling" in client.forge("next").stdout
        assert "Wait for all background commands from this round to finish." in brief
        assert "End your turn with the final report." in brief
    finally:
        host.close()
