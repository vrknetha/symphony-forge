"""Keep room for guide edits without cutting the rules delivered to agents."""
import re

from conftest import ROOT
from test_close import env  # noqa: F401 -- shared command fixture
from test_leaninstr_build import _work

STORY = "FORGE-LEANINSTR-1"


def test_19_the_coordinator_and_builder_guides_keep_room():
    for name, limit in (("skill.md", 63_000), ("brief.md", 48_000)):
        remaining = limit - (ROOT / "src/forge/templates" / name).stat().st_size
        assert remaining >= 1_500, f"{name} has {remaining} bytes left"


def test_21_builders_and_reviewers_still_receive_the_safety_rules(env):
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    env.commit(env.repo.path, "AGENTS.md", agents)
    env.repo.git("push", "-q", "origin", "main")
    item, _ = env.start_fix()
    brief = _work(env, item)
    assert "Do not read the coordinator guide" in brief and "`SKILL.md`" in brief
    assert "Workers never edit `forge.toml`" in brief
    assert "never skip the git hooks" in brief and "never push and never merge" in brief
    assert "Never run `forge stop`" in brief and "Never run `forge fix allow-large`" in brief
    bans = brief.split("A subagent never runs")[1].split(".")[0]
    for command in ("forge handback", "forge work", "forge stop"):
        assert command in bans
    assert "Never poll `forge lanes --json` or `forge board --json`" in brief
    assert "never tail test logs" in brief
    assert "Use the test-audit skill" in brief and "a missing answer means do not add" in brief
    checklist = brief.split("## Before you hand over")[1]
    for obligation in ("end-to-end test", "no test was weakened", "Proof list:", "No new dependency",
                       "security", "accessibility", "Review rules", "outside Scope", "Everything is committed"):
        assert obligation in checklist

    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    principles = env.prompt().split("### Forge's 13 principles")[1].split("\n### ")[0]
    assert re.findall(r"^(\d+)\. \S", principles, re.M) == [str(n) for n in range(1, 14)]
