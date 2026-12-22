"""Active machine rows keep seven days of finished work; maps and counts keep history.

Real dated git commits model landed work. Git Trace2 counts command starts,
without replacing git or making a wall-clock timing assertion.
"""
import json
import shutil

import pytest

from conftest import ROOT
from test_story import DOC

STORY = "fast-views"
NOW = "2026-11-16T12:00:00+00:00"
OLD = "2026-11-08T12:00:00+00:00"
BOUNDARY = "2026-11-09T12:00:00+00:00"


def client(repo, gh, history):
    version = repo.forge("--version").stdout.split()[-1]
    if history == "new":
        folder = repo.path.parent / "new-client"
        remote = repo.path.parent / "new-client.git"
        repo.git("init", "-q", "--bare", "-b", "main", str(remote))
        repo.git("init", "-q", "-b", "main", str(folder))
        repo.git("remote", "add", "origin", str(remote), cwd=folder)
        gh.respond("api", stdout="{}")
        initialized = repo.forge("init", "--actions", "yes", cwd=folder)
        assert initialized.returncode == 0, initialized.stderr
    else:
        folder = repo.path
        shutil.copytree(ROOT / "tests/fixtures/adopted-v1.2.2/client", folder,
                        dirs_exist_ok=True)
        repo.git("add", "-A")
        repo.git("commit", "-qm", "Adopt the earlier Forge release")
        repo.git("switch", "-qc", "fix/upgrade-client")
        repo.write(".factory/fixes/upgrade-client.json", json.dumps({
            "kind": "fix", "branch": "fix/upgrade-client", "why": "Upgrade Forge",
            "done_when": "The client uses this release", "status": "started"}))
        repo.git("add", "-A")
        repo.git("commit", "-qm", "Start the client upgrade")
        config = folder / "forge.toml"
        config.write_text(config.read_text("utf-8").replace('"v1.2.2"', json.dumps(version)),
                          encoding="utf-8")
        synced = repo.forge("sync")
        assert synced.returncode == 0, synced.stderr
        repo.git("add", "-A")
        repo.git("commit", "-qm", "Upgrade and sync Forge")
    # Fresh clones contain the shipped client files without builder-local hooks.
    checkout = repo.path.parent / "client-checkout"
    branch = "main" if history == "new" else "fix/upgrade-client"
    repo.git("clone", "-q", "--branch", branch, str(folder), str(checkout))
    remote = repo.git("remote", "get-url", "origin", cwd=folder)
    repo.path = checkout
    repo.git("remote", "set-url", "origin", remote)
    if history != "new":
        repo.git("switch", "-qc", "main")
    repo.git("push", "-q", "origin", "main")
    repo.git("fetch", "-q", "origin")
    repo.git("remote", "set-head", "origin", "main")
    gh.respond("pr", "list", stdout="[]")
    gh.respond("api", "graphql", stdout=json.dumps(
        {"data": {"repository": {"pullRequests": {"nodes": []}}}}))


def landed(repo, monkeypatch, at, files, message="Land finished work"):
    for rel, data in files.items():
        repo.write(rel, data if isinstance(data, str) else json.dumps(data))
    repo.git("add", "-A")
    with monkeypatch.context() as dated:
        dated.setenv("GIT_COMMITTER_DATE", at)
        dated.setenv("GIT_AUTHOR_DATE", at)
        repo.git("commit", "-qm", message)
    repo.git("push", "-q", "origin", "main")


def finished_story(key, at):
    return {"status": "done", "branch": f"story/{key}", "title": f"Finished story {key}",
            "finished": at, "outcome": "The work is finished.", "touches": 0}


def finished_fix(name):
    return {"kind": "fix", "branch": f"fix/{name}", "status": "waiting for checks",
            "why": f"Finished fix {name}", "done_when": "The work is finished.", "touches": 0}


def measured_spec(key):
    return (f"---\nstatus: confirmed\ntitle: Measured work {key}\n---\n"
            f"# Measured work {key}\n\n## Success measure\n\n"
            "- Metric: completed jobs per week.\n- Baseline: 1.\n- Target: 2.\n"
            "- Check date: 2026-11-01\n- Result: 2 completed jobs per week (2026-11-02)\n")


def traced(repo, monkeypatch, command, trace):
    trace.unlink(missing_ok=True)
    with monkeypatch.context() as tracing:
        tracing.setenv("GIT_TRACE2_EVENT", trace.as_posix())
        result = repo.forge(command, "--json")
    assert result.returncode == 0, result.stderr
    calls = [json.loads(line) for line in trace.read_text("utf-8").splitlines()]
    return json.loads(result.stdout), sum(call.get("event") == "start" for call in calls)


@pytest.mark.parametrize("history", ["new"])
def test_1_machine_views_omit_old_finished_items_without_more_git_calls(
        repo, gh, monkeypatch, tmp_path, history):
    # Old contract retained all landed work. JSON now drops only work older than
    # seven days; exact-boundary, ongoing, and human-history contracts stay intact.
    client(repo, gh, history)
    monkeypatch.setenv("FORGE_NOW", NOW)
    live_doc = DOC.replace("New moving parts: none", "| PENDING | Finish the remaining work | "
                           "More work remains | 1 | `src/pending.py` | `tests/test_pending.py` | SAVE | no |"
                           "\n\nNew moving parts: none")
    roadmap = [{"key": "OLD", "spec": "docs/specs/measured-old.md"}]
    landed(repo, monkeypatch, OLD, {
        ".factory/stories/OLD/story.json": finished_story("OLD", OLD),
        "plans/OLD.md": DOC,
        ".factory/stories/LIVE/story.json": {"status": "approved", "title": "Live story"},
        "plans/LIVE.md": live_doc,
        ".factory/stories/LIVE/tasks/SAVE.json": {"status": "waiting for checks", "touches": 0},
        ".factory/fixes/old-fix.json": finished_fix("old-fix"),
        ".factory/stories/UNKNOWN/story.json": {
            "status": "done", "title": "Finished story without a date"},
        "plans/roadmap.json": {"items": roadmap},
        "docs/specs/measured-old.md": measured_spec("OLD"),
    })
    trailer_doc = "\n".join(line for line in DOC.splitlines() if not line.startswith("| SHOW |"))
    landed(repo, monkeypatch, OLD, {
        ".factory/stories/TRAILER/story.json": {"status": "approved", "title": "Trailer outcome story"},
        "plans/TRAILER.md": trailer_doc,
        ".factory/stories/TRAILER/tasks/SAVE.json": {"status": "waiting for checks", "touches": 0},
    }, message='Finish the last part\n\nForge-story-done: '
               + json.dumps({"key": "TRAILER", "outcome": "The work is finished."}))
    landed(repo, monkeypatch, BOUNDARY, {
        ".factory/stories/RECENT/story.json": finished_story("RECENT", BOUNDARY),
        "plans/RECENT.md": DOC,
        ".factory/stories/LIVE/tasks/SHOW.json": {"status": "waiting for checks", "touches": 0},
        ".factory/fixes/recent-fix.json": finished_fix("recent-fix"),
    })
    repo.git("worktree", "add", "-qb", "fix/old-fix", str(tmp_path / "old-fix-worktree"))
    repo.git("worktree", "add", "-qb", "task/LIVE-SAVE", str(tmp_path / "old-task-worktree"))
    # An ongoing item outside the default branch survives regardless of its age.
    # Give it a disjoint scope so it does not hold LIVE/PENDING as an unknown-scope fix.
    repo.git("switch", "-qc", "fix/ongoing")
    repo.write(".factory/fixes/ongoing.json", json.dumps(
        {**finished_fix("ongoing"), "status": "working", "scope": ["src/ongoing.py"]}))
    repo.git("add", "-A")
    with monkeypatch.context() as dated:
        dated.setenv("GIT_COMMITTER_DATE", OLD)
        repo.git("commit", "-qm", "Keep working on the fix")
    first, count = traced(repo, monkeypatch, "board", tmp_path / "trace.jsonl")
    rows = {row["id"]: row for row in first["items"]}
    assert not {"OLD", "old-fix", "TRAILER"} & rows.keys()
    assert {"LIVE", "RECENT", "recent-fix", "ongoing", "UNKNOWN"} <= rows.keys()
    assert [child["id"] for child in rows["LIVE"]["children"]] == ["LIVE/SHOW"]
    assert "LIVE/SAVE" not in rows["LIVE"]["next"]["line"]
    assert rows["LIVE"]["next"]["line"] == "1 part of Live story can start now."
    assert rows["LIVE"]["next"]["command"] == "forge task start LIVE/PENDING"
    # The merged task remains in its old worktree's queue until cleanup, while
    # the existing story advice continues to point at the remaining part.
    old_task = tmp_path / "old-task-worktree"
    queued = repo.forge("next", "--queue", cwd=old_task)
    assert queued.returncode == 0, queued.stderr
    assert "LIVE/SAVE" in queued.stdout
    plain = repo.forge("next")
    assert plain.returncode == 0, plain.stderr
    preview_start = plain.stdout.index(queued.stdout.splitlines()[0])
    assert "LIVE/SAVE" not in plain.stdout[:preview_start]
    repo.git("switch", "-q", "main")
    added = {}
    task_lines = []
    retained_refs = []
    for n in range(12):
        key, name = f"PAST-{n}", f"past-{n}"
        added[f".factory/stories/{key}/story.json"] = finished_story(key, OLD)
        added[f"plans/{key}.md"] = DOC
        added[f".factory/stories/{key}/tasks/SAVE.json"] = {"status": "waiting for checks", "touches": 0}
        added[f".factory/fixes/{name}.json"] = finished_fix(name)
        spec = f"docs/specs/measured-{name}.md"
        roadmap.append({"key": key, "spec": spec})
        added[spec] = measured_spec(key)
        added[f".factory/stories/LIVE/tasks/{key}.json"] = {"status": "waiting for checks", "touches": 0}
        task_lines.append(f"| {key} | Archived task {n} | Finished work | 1 | `src/past-{n}.py` | "
                          f"`tests/test_past_{n}.py` | {key}/SAVE | no |")
        retained_refs += [f"HEAD:refs/heads/story/{key}", f"HEAD:refs/heads/task/{key}-SAVE",
                          f"HEAD:refs/heads/fix/{name}"]
    expanded_plan = live_doc.replace("New moving parts: none", "\n".join(task_lines) + "\n\nNew moving parts: none")
    added["plans/LIVE.md"] = expanded_plan
    # Recorded results add no advice, and must add no per-spec git subprocesses.
    added["plans/roadmap.json"] = {"items": roadmap}
    landed(repo, monkeypatch, OLD, added)
    repo.git("push", "-q", "origin", *retained_refs)
    repo.git("fetch", "-q", "origin")
    repo.git("switch", "-q", "fix/ongoing")
    # Retained worktrees also see the current active plan. Its archived task rows
    # must not cause per-task git calls while deriving the story's next action.
    repo.write("plans/LIVE.md", expanded_plan)
    (tmp_path / "old-fix-worktree/plans/LIVE.md").write_text(expanded_plan, encoding="utf-8")
    (tmp_path / "old-task-worktree/plans/LIVE.md").write_text(expanded_plan, encoding="utf-8")
    second, more_count = traced(repo, monkeypatch, "board", tmp_path / "trace.jsonl")
    # Active rows and advice still ignore archived inventory. Maps and counts now
    # retain that history; verify their additions separately from the live OS load.
    changing = {"machine", "dependency_maps", "team", "escapes"}
    assert second["queue"] == first["queue"]
    assert second["escapes"] == {**first["escapes"], "merged_changes": first["escapes"]["merged_changes"] + 1}
    assert rows["LIVE"]["status"] == "In progress: 2 of 3 parts finished"
    # The progress and part position both count all parts in the current plan.
    expected = {**first, "items": [
        {**row, "status": "In progress: 14 of 15 parts finished", "children": [
            {**rows["LIVE"]["children"][0], "part_position": "Part 2 of 15"}
        ]} if row["id"] == "LIVE" else row
        for row in first["items"]]}
    assert {key: value for key, value in second.items() if key not in changing} == {
        key: value for key, value in expected.items() if key not in changing}
    first_maps = {entry["id"]: entry for entry in first["dependency_maps"]}
    # Assignment adds an explicit unknown owner to stories and parts in both views.
    expected_maps = {**first_maps, "LIVE": {
        **first_maps["LIVE"], "done": first_maps["LIVE"]["done"] + 12, "parts": first_maps["LIVE"]["parts"] + [
            {"id": f"LIVE/PAST-{n}", "title": f"Archived task {n}", "status": "Merged",
             "owner": None, "waits_for": [f"PAST-{n}/SAVE"], "column": None} for n in range(12)]}}
    expected_maps.update({f"PAST-{n}": {
        "id": f"PAST-{n}", "title": f"Finished story PAST-{n}", "owner": None,
        "stage": "done", "planned": True, "done": 2,
        "parts": [
            {"id": f"PAST-{n}/SAVE", "title": "Save baskets", "owner": None,
             "status": "Merged", "waits_for": [], "column": None},
            {"id": f"PAST-{n}/SHOW", "title": "Show the saved time", "status": "Merged",
             "owner": None, "waits_for": [f"PAST-{n}/SAVE"], "column": None}]} for n in range(12)})
    assert {entry["id"]: entry for entry in second["dependency_maps"]} == expected_maps
    assert len(second["dependency_maps"]) == len(first["dependency_maps"]) + 12
    before, after = first["team"]["counts"], second["team"]["counts"]
    assert {kind: after[kind]["done"] - before[kind]["done"] for kind in ("stories", "parts", "fixes")} == {
        "stories": 12, "parts": 36, "fixes": 12}
    assert more_count == count, f"Old finished inventory added {more_count - count} git commands"
    # Bulk dependency lookup keeps the real validator and local plan precedence.
    live_plans = [repo.path / "plans/LIVE.md", tmp_path / "old-fix-worktree/plans/LIVE.md",
                  tmp_path / "old-task-worktree/plans/LIVE.md"]
    for plan in live_plans:
        plan.write_text(expanded_plan.replace("PAST-0/SAVE", "PAST-0/MISSING"), encoding="utf-8")
    invalid, _ = traced(repo, monkeypatch, "board", tmp_path / "trace.jsonl")
    invalid_live = next(row for row in invalid["items"] if row["id"] == "LIVE")
    assert "After PAST-0/MISSING is not a task in the plan of PAST-0" in invalid_live["next"]["line"]
    for plan in live_plans:
        plan.write_text(expanded_plan, encoding="utf-8")
    local_plan = tmp_path / "empty-plan-worktree"
    repo.git("worktree", "add", "-qb", "story/PAST-0", str(local_plan), "main")
    (local_plan / "plans/PAST-0.md").write_text("", encoding="utf-8")
    invalid, _ = traced(repo, monkeypatch, "board", tmp_path / "trace.jsonl")
    invalid_live = next(row for row in invalid["items"] if row["id"] == "LIVE")
    assert "After PAST-0/SAVE is not a task in the plan of PAST-0" in invalid_live["next"]["line"]
    repo.git("worktree", "remove", "--force", str(local_plan))
    # A genuinely unmerged task still blocks another task touching its scope.
    busy = tmp_path / "busy-task-worktree"
    repo.git("worktree", "add", "-qb", "task/BUSY-HOLD", str(busy), "main")
    busy_doc = trailer_doc.replace("| SAVE |", "| HOLD |").replace("`src/basket.py`", "`src/pending.py`")
    (busy / "plans/BUSY.md").write_text(busy_doc, encoding="utf-8")
    state = busy / ".factory/stories/BUSY/tasks/HOLD.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"branch": "task/BUSY-HOLD", "status": "working"}), encoding="utf-8")
    repo.git("add", "-A", cwd=busy)
    repo.git("commit", "-qm", "Start the overlapping task", cwd=busy)
    blocked, _ = traced(repo, monkeypatch, "board", tmp_path / "trace.jsonl")
    blocked_live = next(row for row in blocked["items"] if row["id"] == "LIVE")
    # The other story must merge, even after its task publishes a clean review.
    assert blocked_live["next"]["line"] == (
        "LIVE/PENDING is waiting for BUSY/HOLD on src/pending.py.")
    assert blocked_live["next"]["command"] != "forge task start LIVE/PENDING"
    repo.git("worktree", "remove", "--force", str(busy))
    repo.git("branch", "-D", "task/BUSY-HOLD")
    # Completion changes appear on the next invocation; no machine-view cache.
    repo.git("restore", "plans/LIVE.md")
    repo.git("switch", "-q", "main")
    landed(repo, monkeypatch, NOW, {".factory/stories/OLD/story.json": finished_story("OLD", NOW)})
    refreshed, _ = traced(repo, monkeypatch, "board", tmp_path / "trace.jsonl")
    assert "OLD" in {row["id"] for row in refreshed["items"]}
    # The written board keeps finished work the trimmed view leaves out.
    out = tmp_path / "history.json"
    board = repo.forge("board", "--out", str(out))
    assert board.returncode == 0, board.stderr
    written = {row["id"]: row for row in json.loads(out.read_text("utf-8"))["items"]}
    assert written["PAST-0"]["title"] == "Finished story PAST-0"
    assert written["old-fix"]["title"] == "Finished fix old-fix"


@pytest.mark.platform
@pytest.mark.parametrize("history", ["new"])
def test_2_machine_next_preserves_due_spec_guidance_with_crlf(
        repo, gh, monkeypatch, tmp_path, history):
    # Git retains CRLF bytes even on POSIX, reproducing the Windows checkout
    # boundary. A due, unmeasured spec must give the same guidance as LF input.
    client(repo, gh, history)
    monkeypatch.setenv("FORGE_NOW", NOW)
    repo.git("config", "core.autocrlf", "false")
    spec = repo.path / "docs/specs/crlf-result.md"
    spec.parent.mkdir(parents=True, exist_ok=True)
    unmeasured = measured_spec("DUE").replace(
        "- Result: 2 completed jobs per week (2026-11-02)\n", "")
    spec.write_bytes(unmeasured.replace("\n", "\r\n").encode("utf-8"))
    landed(repo, monkeypatch, OLD, {
        ".factory/stories/DUE/story.json": finished_story("DUE", OLD),
        "plans/roadmap.json": {"items": [{"key": "DUE", "spec": "docs/specs/crlf-result.md"}]},
    })
    shown = repo.forge("next")
    assert shown.returncode == 0, shown.stderr
    assert ("Every story from the Measured work DUE spec is done and its check date has passed; "
            "measure completed jobs per week.") in shown.stdout.splitlines()
    assert ('Next: forge fix start "Record the crlf-result success result" '
            '--done "The crlf-result spec records its result" --kind mechanical') in shown.stdout
