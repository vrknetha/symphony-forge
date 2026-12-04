"""The release script refreshes the README with measured results."""
import json
import runpy
import subprocess
import sys
from pathlib import Path

STORY = "forge-s-readme-describes-how-forge-works"
ROOT = Path(__file__).resolve().parents[1]


def test_1_release_script_refreshes_the_readme_from_merged_work(tmp_path, monkeypatch):
    readme = tmp_path / "README.md"
    readme.write_text("# Forge\n\n## Results so far\n\nOld results.\n\n## Next\n\nKeep this.\n")

    def pr(branch, minute, rounds, merged="2026-12-03T12:00:00Z"):
        start = f"2026-12-03T11:{minute}:00Z" if minute else "unknown"
        return {
            "headRefName": branch, "mergedAt": merged, "isCrossRepository": False,
            "body": f"## How it went\n\n{rounds}\nStarted: {start}\n\n## Later\nRound 99: unrelated",
        }

    pulls = [
        pr("fix/a", "50", "Round 1: clean"),
        pr("fix/b", "30", "Round 1: retry\nRound 2: clean"),
        pr("task/A-1", "00", "Rounds 1–3: earlier rounds"),
        pr("task/A-2", None, "Round unknown: clean"),
        pr("story/A", "59", "Round 1: clean"),
        pr("fix/old", "59", "Round 1: clean", "2026-11-24T12:00:00Z"),
        {**pr("fix/fork", "59", "Round 1: clean"), "isCrossRepository": True},
    ]

    def github(command, **kwargs):
        assert command[0] == "gh"
        assert "merged:2026-11-25..2026-12-03" in command
        assert kwargs["check"]
        return subprocess.CompletedProcess(command, 0, json.dumps(pulls))

    script = ROOT / "scripts" / "refresh_readme_results.py"
    with monkeypatch.context() as patch:
        patch.chdir(tmp_path)
        patch.setattr(subprocess, "run", github)
        patch.setattr(sys, "argv", [str(script), "2026-12-03"])
        runpy.run_path(str(script), run_name="__main__")

    result = readme.read_text(encoding="utf-8")
    assert result.startswith("# Forge\n\n## Results so far\n")
    assert result.endswith("\n## Next\n\nKeep this.\n")
    assert "Old results" not in result
    assert "Forge's own repository" in result
    assert "2026-11-25 to 2026-12-03 (UTC)" in result
    assert "| Fixes | 2 | 20 min (2 of 2) | 50% (1 of 2) | 100% (2 of 2) |" in result
    assert "| Story parts | 2 | 60 min (1 of 2) | 0% (0 of 1) | 0% (0 of 1) |" in result
    assert "| Total | 4 | — | 33% (1 of 3) | 67% (2 of 3) |" in result
    assert "human touches" not in result.lower()
