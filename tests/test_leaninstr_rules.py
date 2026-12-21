"""Check the instructions delivered to readers, reviewers and coordinators."""

import json
import re

from test_close import env  # noqa: F401 -- pytest discovers the imported fixture by name
from test_fix_plan_reads_capped import _round
from test_proto_signoff import SOL_HIGH, _client, _decision
from test_score_bar import _read_prompt, _says
from test_score_notes import _client_repo
from test_story import DOC, new_story, setup

STORY = "FORGE-LEANINSTR-1"


def test_1_the_late_read_prose_matches_what_holds(repo):
    setup(repo)
    story = new_story(repo, "SHOP")
    (story / "plans/SHOP.md").write_text(DOC, encoding="utf-8")
    notes = story / "plans/SHOP.read.md"
    cases = (
        "1. Blocking: Rare display gap.\n   Case: rare\n   Gain 5, Work 1, Harm 3\n"
        "2. Blocking: Rare recovery gap.\n   Case: rare\n   Gain 3, Work 3, Harm 4\n"
        "3. Blocking: Normal save gap.\n   Case: normal use\n   Gain 3, Work 3, Harm 4\n"
        "4. Advisory: Optional check.\n   Gain 5, Work 1, Harm 5\n"
        "5. Blocking: Extra retry.\n   Adds work: F 1 x H 2\n   Gain 5, Work 1, Harm 3\n"
        "6. Blocking: Missing label.\n   Case: normal use\n   Gain 4, Work 2, Harm 3\n"
        "7. Blocking: Missing search.\n   Case: normal use\n   Gain 5, Work 3, Harm 3\n"
        "8. Blocking: Search hint.\n   Case: normal use\n   Gain 3, Work 1, Harm 3\n"
    )
    first = " ".join(_round(repo, cases).split())
    assert "rare case" in first and "below Harm 4" in first and "follow-up" in first
    assert "Advisory:" in first and "never blocks" in first
    saved = notes.read_text("utf-8")
    assert "passed: no" in saved
    blocks = re.split(r"(?m)^\d+\. ", saved)[1:]
    assert {block.splitlines()[0] for block in blocks if "below the bar (follow-up)" in block} == {
        "Blocking: Rare display gap.", "Blocking: Extra retry.", "Blocking: Search hint.",
    }
    # A second read accepts answers to just the blockers.
    for title in ("Rare recovery gap", "Normal save gap", "Missing label", "Missing search"):
        assert any(block.startswith(f"Blocking: {title}.") and "Disposition:" not in block for block in blocks)
        saved = saved.replace(f"{title}.\n", f"{title}.\n   Disposition: keep - covered in the plan\n")
    notes.write_text(saved, encoding="utf-8")

    # Distinct titles keep settled findings out of the scoring comparison.
    later = cases.replace(".\n", " after repair.\n") + (
        "9. Not fixed 2: Recovery still fails.\n   Gain 2, Work 3, Harm 1\n"
        "10. Disputed keep 3: Save still fails.\n   Gain 2, Work 3, Harm 1\n")
    second = " ".join(_round(repo, later).split())
    assert "Harm 4 or 5, rare or normal use" in second
    assert "A rare case never blocks" not in second
    # At the limit only notes that hold become checks the builders must prove.
    final = notes.read_text("utf-8").split("## Round 2", 1)[1]
    checks = [block.splitlines()[0] for block in re.split(r"(?m)(?=^\d+\. )", final)
              if "must prove all" in block]
    assert {title.split(": ", 1)[1] for title in checks} == {
        "Rare recovery gap after repair.", "Normal save gap after repair.",
        "Recovery still fails.", "Save still fails.",
    }


def test_2_close_and_review_reserve_protected_findings_for_the_owner(env, tmp_path):
    _client_repo(env, tmp_path, False)
    item, where = env.start_fix()
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    guides = where / ".codex/skills/forge"
    for name in ("close-reference.md", "settings-reference.md"):
        guide = " ".join((guides / name).read_text("utf-8").split())
        assert "A coordinator cannot dismiss a P0 or required finding." in guide
        assert "file:line" in guide and "The owner decides" in guide
        assert "Only the human dismisses" not in guide
        assert "Only the human chooses which findings to dismiss" not in guide
    review = " ".join(env.prompt().split())
    assert "coordinator may dismiss" in review and "file:line proof" in review
    assert "owner decides" in review and "P0 or required" in review


def test_3_light_review_includes_the_applicable_checks(env):
    repo = env.repo
    config = (repo.path / "forge.toml").read_text("utf-8")
    repo.write("web/package.json", "{}")
    env.commit(repo.path, "forge.toml", config + 'repo = "client"\nstage = "prototype"\n'
               'added_work_min_gain = 5\nalways_block = ["legal"]\n')
    repo.git("push", "-q", "origin", "main")
    item, _ = env.start_fix(allow_large="Prototype before sign-off")
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    prompt = " ".join(env.prompt().split())
    assert "Check only these three" not in prompt and "beyond those three" not in prompt
    for check in ("Demo breakage", "Security:", "Data loss:", "Icons:", "Screen: <route>",
                  "Approach before code", "minimum Gain of 5", "Must: <kind>", "legal"):
        assert check in prompt
    _check_investigation(prompt)


def test_4_signoff_uses_the_topics_in_the_table(repo, tmp_path, monkeypatch):
    fix, answers, queue = _client(repo, tmp_path, monkeypatch)
    _decision(fix, answers)
    clean = {"say": SOL_HIGH, "report": {"review_status": "scoped-clean", "findings": []}}
    queue.write_text(json.dumps([clean]), "utf-8")
    result = repo.forge("decision", "accept", "client-signoff", "--by", "Ravi", cwd=fix)
    assert result.returncode == 0, result.stderr
    calls = queue.with_suffix(".calls.jsonl").read_text("utf-8").splitlines()
    prompt = "\n".join(json.loads(calls[-1])["prompt_files"].values())
    assert "the topics in the table" in prompt.lower()
    assert "| Phone view |" in prompt and "twelve topics" not in prompt.lower()


def _check_investigation(prompt):
    for instruction in ("test your assumptions", "find the cause", "try another approach", "within scope"):
        assert instruction in prompt.lower()


def test_5_readers_and_reviewers_investigate_within_scope(env, tmp_path):
    _client_repo(env, tmp_path, False)
    repo = env.repo
    story = new_story(repo, "SHOP")
    (story / "plans/SHOP.md").write_text(DOC, encoding="utf-8")
    _says(repo, "No findings.\n")
    read = repo.forge("read", "SHOP")
    assert read.returncode == 0, read.stdout + read.stderr
    _check_investigation(_read_prompt(repo))
    item, _ = env.start_fix()
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    review = " ".join(env.prompt().split())
    _check_investigation(review)
    assert "other paths" in review and "same cause" in review
    assert "rare case" in review and "unless you rate it P0" in review
    assert "A rare case never blocks" not in review
