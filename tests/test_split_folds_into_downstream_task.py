"""Split resolution folds review findings into an eligible unstarted downstream task below
For the builders, falls back to a follow-up row when none is eligible, and ships updated
planner guidance to new and upgraded client repos."""
STORY = "splitting-review-findings-on-a-story-par"

import json
import re
import pytest

from test_close import GREEN, STORY_DOC, blocked, env, finding  # noqa: F401 -- env is a pytest fixture
from test_hotspot_stop import saved, seed
from test_setup import _fresh_client
from test_start_sorts_ideas import _back, _fix, _offer, _signed_off, intake, land  # noqa: F401 -- intake and land are pytest fixtures
from test_upgrade_command import NAME, _repo_adopted_on_the_previous_release, unsynced_up  # noqa: F401 -- unsynced_up is a pytest fixture


def _detail_entries(plan_text):
    builders = plan_text.split("## For the builders", 1)[1]
    body = builders.split("### Done-when details", 1)[1].split("\n## ", 1)[0]
    parts = re.split(r"(?m)^(\d+)\.\s+", body.strip())
    return {int(num): text for num, text in zip(parts[1::2], parts[2::2])}


def _client(env, tmp_path):
    client, initialized = _fresh_client(env.repo, env.gh, tmp_path)
    assert initialized.returncode == 0, initialized.stderr
    env.repo.path = client
    env.repo.git("config", "core.hooksPath", (tmp_path / "setup-hooks").as_posix())
    env.checks(GREEN)


def _hit_review_limit(env, where, item, file_path="app.py"):
    defect = {
        **finding("P0", "Basket save drops items", file_path),
        "body": "Gain 5, Work 1, Harm 5\nEvidence for the open defect.",
    }
    for number in (1, 2):
        env.commit(where, file_path, f"pass  # round {number}\n")
        env.reviews(blocked(defect))
        held = env.close(item)
        assert held.returncode == 1, held.stdout + held.stderr
    assert "One more round, split or accept?" in held.stderr


def test_1_split_folds_into_eligible_downstream_task_without_new_read_or_approval(env, tmp_path):
    _client(env, tmp_path)
    seed(env, "app.py")
    doc = STORY_DOC.replace("`show.py`", "`app.py`").rstrip() + "\n\n## For the builders\n\n### Done-when details\n\n1. Save the basket.\n2. Show the saved basket.\n"
    item, where = env.start_approved_task(doc)
    plan_before = env.repo.git("show", "origin/story/SHOP:plans/SHOP.md")
    _hit_review_limit(env, where, item)

    reason = "Handle basket save edge case in T2"
    reviews_before_split = len(env.review_calls())
    split = env.close(item, "--resolve", "split", "--reason", reason)
    assert split.returncode == 0, split.stdout + split.stderr

    published = env.repo.git("show", "origin/story/SHOP:plans/SHOP.md")
    assert "| T1-FOLLOWUP" not in published, published
    assert published.split("## For the builders", 1)[0] == plan_before.split("## For the builders", 1)[0]
    entries = _detail_entries(published)
    assert "Split findings from T1 folded into T2:" not in entries[1]
    assert "Show the saved basket." in entries[2]
    assert "Split findings from T1 folded into T2:" in entries[2]
    assert "Basket save drops items (app.py:1)" in entries[2]

    state = saved(where, item)
    assert state["stop"].get("follow_up_task") == "SHOP/T2"
    assert not state["stop"].get("fixes"), state["stop"]
    assert "Follow-up task: SHOP/T2 owns the split findings." in split.stdout
    assert "Follow-up fix:" not in split.stdout

    # Neither split resolution nor resuming triggers a new review.
    resumed = env.close(item)
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert "Ready:" in resumed.stdout
    assert len(env.review_calls()) == reviews_before_split


@pytest.mark.parametrize("case", ["no overlap", "downstream started"])
def test_2_split_falls_back_to_followup_row_when_no_downstream_task_eligible(env, tmp_path, case):
    _client(env, tmp_path)
    seed(env, "app.py")
    doc = STORY_DOC if case == "no overlap" else STORY_DOC.replace("`show.py`", "`app.py`")
    item, where = env.start_approved_task(doc)

    if case == "downstream started":
        branch = "task/SHOP-T2"
        worktree = tmp_path / "t2-started"
        env.repo.git("worktree", "add", "-q", "-b", branch, str(worktree), "origin/story/SHOP")
        state_file = worktree / ".factory/stories/SHOP/tasks/T2.json"
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({"branch": branch, "status": "fixing"}), encoding="utf-8")
        env.repo.git("add", ".factory/stories/SHOP/tasks/T2.json", cwd=worktree)
        env.repo.git("commit", "-q", "--no-verify", "-m", "Start T2", cwd=worktree)

    _hit_review_limit(env, where, item)
    reason = "Handle basket save edge case in follow-up"
    split = env.close(item, "--resolve", "split", "--reason", reason)
    assert split.returncode == 0, split.stdout + split.stderr

    published = env.repo.git("show", "origin/story/SHOP:plans/SHOP.md")
    followup_rows = [line for line in published.splitlines() if line.startswith("| T1-FOLLOWUP")]
    assert len(followup_rows) == 1, published
    assert saved(where, item)["stop"].get("follow_up_task") == "SHOP/T1-FOLLOWUP"
    assert "Follow-up task: SHOP/T1-FOLLOWUP owns the split findings." in split.stdout


@pytest.mark.parametrize("adoption", ["new init", "previous release"])
def test_3_planner_guidance_ships_to_new_and_upgraded_client_repos(unsynced_up, adoption):
    up = unsynced_up
    if adoption == "new init":
        client, made = _fresh_client(up.repo, up.env.gh, up.tmp)
        assert made.returncode == 0, made.stdout + made.stderr
        _assert_guidance(client)
    else:
        _repo_adopted_on_the_previous_release(up)
        up.repo.git("merge", "-q", "--ff-only", f"fix/{NAME}")
        synced = up.repo.forge("sync")
        assert synced.returncode == 0, synced.stdout + synced.stderr
        _assert_guidance(up.repo.path)


def _assert_guidance(repo_path):
    for host in (".codex", ".claude"):
        plan_guide = " ".join((repo_path / host / "skills/forge/plan-reference.md").read_text("utf-8").split())
        assert "When edits are small and touch the same files or depend directly on each other" in plan_guide
        assert "keep them in one part instead of splitting into extra pull requests and CI runs." in plan_guide
        assert "When adding or planning a new task (or small fix) for a story, check already-available unstarted tasks" in plan_guide
        assert "club them together below `## For the builders` when the combined size stays within part limits" in plan_guide
        run_guide = " ".join((repo_path / host / "skills/forge/run-reference.md").read_text("utf-8").split())
        assert "folds the findings below `## For the builders` into an eligible unstarted downstream task" in run_guide
        assert "club them together below `## For the builders` when the combined size stays within part limits" in run_guide


@pytest.mark.parametrize("case", ["fits part limit", "exceeds part limit"])
def test_4_small_fix_clubs_into_overlapping_unstarted_story_task(intake, monkeypatch, tmp_path, case):
    repo, top, _, _, _, land_env = intake
    _signed_off(intake)
    if case == "fits part limit":
        t2_scope = "`app.py`, `b.py`, `c.py`, `d.py`, `e.py`"
        fix_files = ["app.py", "f.py", "g.py", "h.py"]
    else:
        t2_scope = "`app.py`, `b.py`, `c.py`, `d.py`, `e.py`, `f.py`"
        fix_files = ["app.py", "g.py", "h.py", "i.py"]
    doc = (STORY_DOC.replace("`show.py`", t2_scope).rstrip()
           + "\n\n## For the builders\n\n### Done-when details\n\n1. Save the basket.\n2. Show the saved basket.\n")
    repo.path = top
    repo.git("config", "core.hooksPath", (tmp_path / "setup-hooks").as_posix(), cwd=top)
    with monkeypatch.context() as planning:
        planning.delenv("CLAUDECODE", raising=False)
        planning.delenv("CLAUDE_SESSION_ID", raising=False)
        planning.setenv("CODEX_THREAD_ID", "fixture-plan-author")
        land_env.start_approved_task(doc)
    plan_before = repo.git("show", "origin/story/SHOP:plans/SHOP.md", cwd=top)
    branches_before = set(repo.git("branch", "--format=%(refname:short)", cwd=top).splitlines())

    reply = _fix("Tighten basket validation") + "".join(f"\nFile: {path}" for path in fix_files)
    result = _back(intake, _offer(intake, "Tighten basket validation"), reply)
    assert result.returncode == 0, result.stdout + result.stderr

    published = repo.git("show", "origin/story/SHOP:plans/SHOP.md", cwd=top)
    branches_after = set(repo.git("branch", "--format=%(refname:short)", cwd=top).splitlines())
    new_fix_branches = [b for b in (branches_after - branches_before) if b.startswith("fix/")]

    if case == "fits part limit":
        assert new_fix_branches == [], f"expected clubbing instead of fix branches: {new_fix_branches}"
        assert "Clubbed this small fix into unstarted task SHOP/T2 below For the builders (8/8 code files combined)." in result.stdout
        assert "Next: forge task start SHOP/T2" in result.stdout
        assert published.split("## For the builders", 1)[0] == plan_before.split("## For the builders", 1)[0]
        entries = _detail_entries(published)
        assert "Clubbed small fix for T2:" not in entries[1]
        assert "Show the saved basket." in entries[2]
        assert "Clubbed small fix for T2: Tighten basket validation" in entries[2]
        assert "files: app.py, f.py, g.py, h.py" in entries[2]
    else:
        assert len(new_fix_branches) == 1, f"expected separate fix branch when combined size exceeds 8: {new_fix_branches}"
        assert published == plan_before


def _start_second_story(repo, top, key, scope_text, *, doc_extra=""):
    from pathlib import Path
    import subprocess

    doc = (STORY_DOC.replace("`show.py`", scope_text).replace("SHOP", key).rstrip()
           + doc_extra
           + "\n\n## For the builders\n\n### Done-when details\n\n1. Save the basket.\n2. Show the saved basket.\n")
    branch = f"story/{key}"
    wt = Path(top).parent / f"{Path(top).name}-story-{key}"
    repo.git("worktree", "add", "-q", "-b", branch, str(wt), "origin/main", cwd=top)
    (wt / "plans").mkdir(parents=True, exist_ok=True)
    (wt / f"plans/{key}.md").write_text(doc, encoding="utf-8")
    state_path = wt / f".factory/stories/{key}/story.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({"status": "approved", "key": key}), encoding="utf-8")
    repo.git("add", f"plans/{key}.md", f".factory/stories/{key}/story.json", cwd=wt)
    repo.git("commit", "-q", "-m", f"Add {key} story plan", cwd=wt)
    subprocess.run(["git", "push", "-q", "-u", "origin", branch], cwd=wt, check=True)
    # Mark T1 started so only T2 is unstarted.
    t1_branch = f"task/{key}-T1"
    t1_wt = Path(top).parent / f"{Path(top).name}-task-{key}-T1"
    repo.git("worktree", "add", "-q", "-b", t1_branch, str(t1_wt), f"origin/{branch}", cwd=top)
    t1_state = t1_wt / f".factory/stories/{key}/tasks/T1.json"
    t1_state.parent.mkdir(parents=True, exist_ok=True)
    t1_state.write_text(json.dumps({"branch": t1_branch, "status": "fixing"}), encoding="utf-8")
    repo.git("add", f".factory/stories/{key}/tasks/T1.json", cwd=t1_wt)
    repo.git("commit", "-q", "-m", f"Start {key}/T1", cwd=t1_wt)


@pytest.mark.parametrize("case", ["named story header", "story key in idea", "ambiguous without story", "other story started"])
def test_5_clubbing_respects_intended_story_across_multiple_active_stories(intake, monkeypatch, tmp_path, case):
    repo, top, _, _, _, land_env = intake
    _signed_off(intake)
    repo.path = top
    repo.git("config", "core.hooksPath", (tmp_path / "setup-hooks").as_posix(), cwd=top)
    shop_t2_scope = "`show.py`" if case == "other story started" else "`app.py`"
    doc = (STORY_DOC.replace("`show.py`", shop_t2_scope).rstrip()
           + "\n\n## For the builders\n\n### Done-when details\n\n1. Save the basket.\n2. Show the saved basket.\n")
    with monkeypatch.context() as planning:
        planning.delenv("CLAUDECODE", raising=False)
        planning.delenv("CLAUDE_SESSION_ID", raising=False)
        planning.setenv("CODEX_THREAD_ID", "fixture-plan-author")
        land_env.start_approved_task(doc)
    _start_second_story(repo, top, "ALPHA", "`app.py`")

    alpha_before = repo.git("show", "origin/story/ALPHA:plans/ALPHA.md", cwd=top)
    shop_before = repo.git("show", "origin/story/SHOP:plans/SHOP.md", cwd=top)
    branches_before = set(repo.git("branch", "--format=%(refname:short)", cwd=top).splitlines())

    idea = "Tighten basket validation for SHOP" if case == "story key in idea" else "Tighten basket validation"
    reply = _fix("Tighten basket validation") + "\nFile: app.py"
    if case == "named story header":
        reply += "\nStory: SHOP"
    result = _back(intake, _offer(intake, idea), reply)
    assert result.returncode == 0, result.stdout + result.stderr

    alpha_after = repo.git("show", "origin/story/ALPHA:plans/ALPHA.md", cwd=top)
    shop_after = repo.git("show", "origin/story/SHOP:plans/SHOP.md", cwd=top)
    branches_after = set(repo.git("branch", "--format=%(refname:short)", cwd=top).splitlines())
    new_fix_branches = [b for b in (branches_after - branches_before) if b.startswith("fix/")]

    assert alpha_after == alpha_before
    if case in ("ambiguous without story", "other story started"):
        assert len(new_fix_branches) == 1, new_fix_branches
        assert shop_after == shop_before
    else:
        assert new_fix_branches == [], new_fix_branches
        assert "Clubbed this small fix into unstarted task SHOP/T2" in result.stdout
        assert "Clubbed small fix for T2: Tighten basket validation" in _detail_entries(shop_after)[2]


def test_6_clubbing_tracks_previously_clubbed_files_across_successive_fixes(intake, monkeypatch, tmp_path):
    repo, top, _, _, _, land_env = intake
    _signed_off(intake)
    repo.path = top
    repo.git("config", "core.hooksPath", (tmp_path / "setup-hooks").as_posix(), cwd=top)
    doc = (STORY_DOC.replace("`show.py`", "`app.py`, `b.py`, `c.py`, `d.py`, `e.py`").rstrip()
           + "\n\n## For the builders\n\n### Done-when details\n\n1. Save the basket.\n2. Show the saved basket.\n")
    with monkeypatch.context() as planning:
        planning.delenv("CLAUDECODE", raising=False)
        planning.delenv("CLAUDE_SESSION_ID", raising=False)
        planning.setenv("CODEX_THREAD_ID", "fixture-plan-author")
        land_env.start_approved_task(doc)

    # First fix includes a route-group path with parentheses and brings T2 from 5 to 8 code files (fits).
    route_file = "app/(shop)/page.tsx"
    first = _back(
        intake, _offer(intake, "First basket fix"),
        _fix("First basket fix") + "".join(f"\nFile: {p}" for p in ("app.py", route_file, "g.py", "h.py")),
    )
    assert first.returncode == 0, first.stdout + first.stderr
    assert "SHOP/T2 below For the builders (8/8 code files combined)." in first.stdout

    # Second fix adds i.py -> effective combined size is 9/8 (> 8), so it must start a separate fix branch.
    branches_before_second = set(repo.git("branch", "--format=%(refname:short)", cwd=top).splitlines())
    second = _back(
        intake, _offer(intake, "Second basket fix"),
        _fix("Second basket fix") + "\nFile: app.py\nFile: i.py",
    )
    assert second.returncode == 0, second.stdout + second.stderr
    branches_after_second = set(repo.git("branch", "--format=%(refname:short)", cwd=top).splitlines())
    new_fix_branches = [b for b in (branches_after_second - branches_before_second) if b.startswith("fix/")]
    assert len(new_fix_branches) == 1, new_fix_branches
    published_after_second = repo.git("show", "origin/story/SHOP:plans/SHOP.md", cwd=top)
    assert "Second basket fix" not in published_after_second

    # Third fix touches only the route-group file (added by the first clubbed fix) -> still 8/8, clubs into T2.
    third = _back(
        intake, _offer(intake, "Third basket fix"),
        _fix("Third basket fix") + f"\nFile: {route_file}",
    )
    assert third.returncode == 0, third.stdout + third.stderr
    assert "SHOP/T2 below For the builders (8/8 code files combined)." in third.stdout
    published_after_third = repo.git("show", "origin/story/SHOP:plans/SHOP.md", cwd=top)
    assert "Third basket fix" in _detail_entries(published_after_third)[2]


@pytest.mark.parametrize("case", ["test file", "doc file", "exact literal file"])
def test_7_clubbing_matches_overlapping_test_and_doc_files(intake, monkeypatch, tmp_path, case):
    repo, top, _, _, _, land_env = intake
    _signed_off(intake)
    repo.path = top
    repo.git("config", "core.hooksPath", (tmp_path / "setup-hooks").as_posix(), cwd=top)
    if case == "exact literal file":
        # Both T1 and T2 are unstarted: config.json must match T2 exactly, not T1's config.js.
        from pathlib import Path
        import subprocess

        doc = (STORY_DOC
               .replace("`app.py`", "`tests/fixtures/config.js`")
               .replace("`show.py`", "`tests/fixtures/config.json`")
               .rstrip()
               + "\n\n## For the builders\n\n### Done-when details\n\n1. Save the basket.\n2. Show the saved basket.\n")
        branch = "story/SHOP"
        story_wt = Path(top).parent / f"{Path(top).name}-story-SHOP"
        repo.git("worktree", "add", "-q", "-b", branch, str(story_wt), "origin/main", cwd=top)
        (story_wt / "plans").mkdir(parents=True, exist_ok=True)
        (story_wt / "plans/SHOP.md").write_text(doc, encoding="utf-8")
        state_path = story_wt / ".factory/stories/SHOP/story.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({"status": "approved", "key": "SHOP"}), encoding="utf-8")
        repo.git("add", "plans/SHOP.md", ".factory/stories/SHOP/story.json", cwd=story_wt)
        repo.git("commit", "-q", "-m", "Add SHOP with literal fixture scopes", cwd=story_wt)
        subprocess.run(["git", "push", "-q", "-u", "origin", branch], cwd=story_wt, check=True)
        target_file = "tests/fixtures/config.json"
        expected_code = 0
    else:
        t2_scope = "`app.py`" if case == "test file" else "`app.py`, `docs/guide.md`"
        target_file = "tests/test_show.py" if case == "test file" else "docs/guide.md"
        doc = (STORY_DOC.replace("`show.py`", t2_scope).rstrip()
               + "\n\n## For the builders\n\n### Done-when details\n\n1. Save the basket.\n2. Show the saved basket.\n")
        with monkeypatch.context() as planning:
            planning.delenv("CLAUDECODE", raising=False)
            planning.delenv("CLAUDE_SESSION_ID", raising=False)
            planning.setenv("CODEX_THREAD_ID", "fixture-plan-author")
            land_env.start_approved_task(doc)
        expected_code = 1

    branches_before = set(repo.git("branch", "--format=%(refname:short)", cwd=top).splitlines())
    result = _back(
        intake, _offer(intake, f"Update {target_file}"),
        _fix(f"Update {target_file}") + f"\nFile: {target_file}",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    branches_after = set(repo.git("branch", "--format=%(refname:short)", cwd=top).splitlines())
    new_fix_branches = [b for b in (branches_after - branches_before) if b.startswith("fix/")]
    assert new_fix_branches == [], new_fix_branches
    assert f"SHOP/T2 below For the builders ({expected_code}/8 code files combined)." in result.stdout
    published = repo.git("show", "origin/story/SHOP:plans/SHOP.md", cwd=top)
    entries = _detail_entries(published)
    assert f"Update {target_file}" not in entries[1]
    assert f"Update {target_file}" in entries[2]
    assert f"files: {target_file}" in entries[2]
