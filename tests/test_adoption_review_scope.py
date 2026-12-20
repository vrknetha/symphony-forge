"""The first pull request reviews the team's choices and edits."""
import json

import pytest

from test_live_adopt import ANSWERS, ITEM, _live_app, _review_and_checks

STORY = "FIX-THE-FIRST-ADOPTION-REVIEW-SPENT-57-MINUT"


@pytest.mark.platform
def test_1_adoption_review_omits_exact_forge_output_and_keeps_team_changes(
        repo, gh, tmp_path, monkeypatch):
    _live_app(repo)
    adopted = repo.forge("init", *ANSWERS)
    assert adopted.returncode == 0, adopted.stdout + adopted.stderr
    tree = repo.path.parent / f"{repo.path.name}-fix-adopt-forge"
    edited = ".codex/skills/emil-design-eng/SKILL.md"
    note = "The shop uses reduced motion by default."
    with (tree / edited).open("a", encoding="utf-8") as skill:
        skill.write(f"\n{note}\n")
    repo.git("add", "--", edited, cwd=tree)
    repo.git("commit", "-qm", "Keep the shop motion rule", cwd=tree)
    _review_and_checks(repo, gh, tmp_path, monkeypatch)

    closed = repo.forge("close", ITEM, cwd=tree)

    assert closed.returncode == 0, closed.stdout + closed.stderr
    [call] = (tmp_path / "reviews.calls.jsonl").read_text("utf-8").splitlines()
    diff = json.loads(call)["diff"]
    assert '+test = "npm ci && npm test"' in diff
    assert "+- Approves stories: Priya" in diff
    assert "+    \"allow\"" in diff and "Bash(npm test)" in diff
    assert f"+{note}" in diff
    for path in (".github/workflows/forge.yml", ".claude/skills/emil-design-eng/SKILL.md"):
        assert f"diff --git a/{path} b/{path}" not in diff
        assert repo.git("show", f"HEAD:{path}", cwd=tree)
