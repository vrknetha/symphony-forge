"""The release script refreshes the README with measured results."""
import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

STORY = "forge-s-readme-describes-how-forge-works"
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("complete", [True, False], ids=["median", "empty-sample"])
def test_1_release_script_refreshes_the_readme_from_merged_work(tmp_path, monkeypatch, complete):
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

    def plan(key, parts, **record):
        path = tmp_path / "plans" / f"{key}.md"
        path.parent.mkdir(exist_ok=True)
        rows = "".join(f"| {part} | Part | Change | 1 | README.md | Check | none | yes |\n" for part in parts)
        path.write_text(
            "# Story\n\n## What changes for you\n\nA change.\n\n"
            "## Done when\n\n1. It works.\n\n## Tasks\n\n"
            "| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |\n"
            "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
            + rows + "\nNew moving parts: none\n\n## Risks\n\nNone.\n",
            encoding="utf-8",
        )
        state = tmp_path / ".factory" / "stories" / key / "story.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"approval": {"at": "2026-11-20T00:00:00Z"}, **record}), encoding="utf-8")

    def part(branch, touches, merged="2026-12-03T12:00:00Z", *, summary_merge=None):
        pull = pr(f"task/{branch}", None, "", merged)
        pull["body"] = (
            "<!-- forge:begin -->\n## How it went\n\n"
            f"Human touches: {touches}\n\nMerged: {summary_merge or merged}\n"
            "<!-- forge:end -->"
        )
        return pull

    plan("SHOP-TOOLS-1", ["FIRST-PART", "LAST"], human_touches=2 if complete else -1)
    plan("ZERO-1", ["ONLY"], human_touches=0 if complete else None)
    plan("MISSING-1", ["ONLY"], touches=5)
    plan("UNKNOWN-1", ["ONLY"], human_touches=1)
    plan("STALE-1", ["ONLY"], human_touches=3)
    plan("OPEN-1", ["FIRST", "LAST"], human_touches=1)
    plan("FORK-1", ["ONLY"], human_touches=1)
    plan("LATER-1", ["FIRST", "LAST"], human_touches=1)
    plan("AMBIGUOUS-1", ["ONLY"], human_touches=1)
    story_pulls = [
        part("SHOP-TOOLS-1-FIRST-PART", 3, "2026-11-24T12:00:00Z"),
        part("SHOP-TOOLS-1-LAST", 2, summary_merge="2026-12-03T12:00:00+00:00"),
        part("ZERO-1-ONLY", 0),
        part("MISSING-1-ONLY", 5),
        part("UNKNOWN-1-ONLY", "unknown"),
        part("STALE-1-ONLY", 99, summary_merge="2026-12-03T11:59:59Z"),
        part("OPEN-1-FIRST", 9),
        {**part("FORK-1-ONLY", 9), "isCrossRepository": True},
        part("LATER-1-FIRST", 9),
        part("LATER-1-LAST", 9, "2026-12-04T12:00:00Z"),
        part("AMBIGUOUS-1-ONLY", 8),
        part("AMBIGUOUS-1-ONLY", 9, "2026-11-24T12:00:00Z"),
    ]
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    git = ["git", "-C", str(tmp_path)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "plans", ".factory"], check=True)
    subprocess.run(
        [*git, "-c", "user.name=Forge Test", "-c", "user.email=forge@example.com", "commit", "-qm", "Landed plans"],
        check=True,
    )
    subprocess.run([*git, "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
    (tmp_path / "plans" / "SHOP-TOOLS-1.md").write_text("Unapproved edits.", encoding="utf-8")

    run = subprocess.run

    def github(command, **kwargs):
        if command[0] != "gh":
            return run(command, **kwargs)
        if "--head" in command:
            branch = command[command.index("--head") + 1]
            found = [pull for pull in story_pulls if pull["headRefName"] == branch]
        else:
            assert "merged:2026-11-25..2026-12-03" in command
            found = pulls + [pull for pull in story_pulls if pull["mergedAt"].startswith("2026-12-03")]
        return subprocess.CompletedProcess(command, 0, json.dumps(found))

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
    assert "| Story parts | 10 | 60 min (1 of 10) | 0% (0 of 1) | 0% (0 of 1) |" in result
    assert "| Total | 12 | — | 33% (1 of 3) | 67% (2 of 3) |" in result
    expected = "3.5 (2 of 6 stories)" if complete else "— (0 of 6 stories)"
    assert f"Median human touches per story: {expected}." in result
