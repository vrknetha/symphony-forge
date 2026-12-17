"""Client setup and review deliver the calm screen rules."""

import os
from pathlib import Path
import shutil

import pytest

from conftest import ROOT
from test_ci_review_screens import screen_checks
from test_close import CLEAN, env
from test_score_notes import _client_repo
from test_setup import _fresh_client

STORY = "FORGE-CALM-1"
TEMPLATES = ROOT / "src/forge/templates"
BASELINE = "skills/app-baseline/SKILL.md"


def _read(path):
    return path.read_text(encoding="utf-8")


@pytest.mark.platform
def test_1_starter_guidance_adds_controls_only_when_needed(repo, gh, tmp_path):
    client, result = _fresh_client(repo, gh, tmp_path, "--starter")
    assert result.returncode == 0, result.stdout + result.stderr
    for host in (".codex", ".claude"):
        baseline = " ".join(_read(client / host / BASELINE).split())
        assert "3-4 KPI cards" not in baseline
        assert "Home is the dashboard" not in baseline
        assert "data table (TanStack Table) with sorting" not in baseline
        assert "bulk select only when the job needs" in baseline
    for name in ("brief.md", "review.md"):
        prompt = " ".join(_read(TEMPLATES / name).split())
        assert "extended detail screen" not in prompt
        assert "detail screen with tabs only when the job needs" in prompt


def _close_with_standards(env, tmp_path, changes):
    _client_repo(env, tmp_path, False)
    standards = tmp_path / "reviewed-standards.md"
    helper = Path(os.environ["AUTOREVIEW"])
    helper.write_text(
        "from pathlib import Path\n"
        f"Path({standards.as_posix()!r}).write_bytes(Path('forge-standards.md').read_bytes())\n"
        + _read(helper),
        encoding="utf-8",
    )
    item, where = env.start(
        "calm-screen", "fix/calm-screen", ".factory/fixes/calm-screen.json",
        {"kind": "fix", "why": "Make the next step clear", "done_when": "Show the next step"},
        changes,
    )
    screen_checks(env, where)
    env.reviews(CLEAN)
    result = env.close(item)
    return result, standards


@pytest.mark.platform
def test_2_close_accepts_a_folding_shell_without_search_and_delivers_skill_rules(
    env, tmp_path, monkeypatch
):
    assert shutil.which("node"), "Node must run the design checks in this test"
    monkeypatch.setenv("IMPECCABLE_LAUNCHER_PROBE", "1")
    monkeypatch.setenv("IMPECCABLE_HOME", str(tmp_path / "impeccable-home"))
    monkeypatch.delenv("IMPECCABLE_BIN", raising=False)
    result, standards = _close_with_standards(env, tmp_path, {
        "apps/web/src/shell.tsx": (
            'export const Shell = () => <SidebarProvider><Sidebar collapsible="icon" />'
            '<main><h1>Records</h1></main></SidebarProvider>;\n'
        )
    })
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "shell-search" not in output
    assert "The design checker did not run. The other design checks still ran." in output
    reviewed = _read(standards)
    assert "report only an advisory `Shell: search` finding" in reviewed
    frontend = " ".join(reviewed.split("## Frontend", 1)[1].split("\n## ", 1)[0].split())
    assert "do not run impeccable's `bolder`, `delight`, `overdrive` or `colorize`" in frontend
    assert "Before/After/Why review table" in frontend
    assert "Should this animate at all?" in frontend
    baseline = _read(env.repo.path / ".codex" / BASELINE)
    assert "Would a different client" not in baseline
    assert "emil-design-eng's checklist" not in baseline


@pytest.mark.platform
def test_3_guide_explains_three_rules_and_review_gets_the_one_motion_standard(env, tmp_path):
    guide = _read(TEMPLATES / "conventions/frontend.md")
    _, heading, rules = guide.partition("## Calm screens\n")
    assert heading, "The frontend guide needs a Calm screens section"
    rules = rules.split("## Design and accessibility", 1)[0]
    for rule, parts in (
        ("Show the fields the task needs", ("RecordList",)),
        ("Fill in likely values", ("FormSection", "MoreDetails", "likelyDefaults")),
        ("Keep each screen minimal", ("one primary action",)),
    ):
        paragraph = rules.split(rule, 1)[1].split("\n\n", 1)[0]
        assert all(part in paragraph for part in parts)
        assert "Reason:" in paragraph
    brief = _read(TEMPLATES / "brief.md")
    assert "run them after your last commit" in " ".join(brief.split())
    result, standards = _close_with_standards(env, tmp_path, {"app.py": "print('Records')\n"})
    assert result.returncode == 0, result.stdout + result.stderr
    frontend = _read(standards).split("## Frontend", 1)[1].split("\n## ", 1)[0]
    curve = "cubic-bezier(0.23, 1, 0.32, 1)"
    assert curve in frontend
    assert "500 ms" in frontend and "under 300 ms" in frontend
    assert "Check the phone layout at 375 pixels." in frontend
    baseline = _read(env.repo.path / ".codex" / BASELINE)
    assert "Check the screen at 375 px width." in baseline
    assert "390 px" not in baseline
    for guidance in (guide, brief, _read(TEMPLATES / "review.md"), baseline):
        assert curve not in guidance
