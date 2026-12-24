"""The board's facts carry the dependency order and recorded stage timelines."""
import json
import re
import shutil
import sys
import tomllib

import pytest

from conftest import GH_STUB, ROOT, _install
from test_close import env as env
from test_board import DOC
from test_fix_new_repos_get_claude_as_their_worker_by import _new_repo
from test_story import GRILL, READER, approved_constitution, claude_plan, hook, new_story, ready, worktree

STORY = "FIX-BOARD-VISUALS"


def _land_fixture(repo):
    """The third-party merge supplies default-branch history without a client main push."""
    remote = repo.git("remote", "get-url", "origin")
    repo.git("--git-dir", remote, "fetch", "-q", "--no-tags", repo.path.as_posix(), "main:main")
    repo.git("fetch", "-q", "origin")


def _client(repo, gh, tmp_path, history):
    if history == "new":
        client = _new_repo(repo, gh, tmp_path)
        initialized = repo.forge("init", "--actions", "yes", cwd=client)
        assert initialized.returncode == 0, initialized.stderr
        repo.path = client
        _land_fixture(repo)
    else:
        shutil.copytree(ROOT / "tests/fixtures/adopted-v1.2.2/client", repo.path,
                        dirs_exist_ok=True)
        repo.git("add", "-A")
        repo.git("commit", "-qm", "Adopt earlier Forge")
        _land_fixture(repo)
        repo.git("switch", "-qc", "fix/upgrade-client")
        repo.write(".factory/fixes/upgrade-client.json", json.dumps({
            "kind": "fix", "branch": "fix/upgrade-client", "why": "Upgrade Forge",
            "done_when": "The client uses this release", "status": "started"}))
        config = repo.path / "forge.toml"
        version = repo.forge("--version").stdout.split()[-1]
        config.write_text(config.read_text("utf-8").replace('"v1.2.2"', json.dumps(version)),
                          encoding="utf-8")
        upgraded = repo.forge("sync")
        assert upgraded.returncode == 0, upgraded.stderr
        repo.git("add", "-A")
        repo.git("commit", "-qm", "Upgrade Forge")
        repo.git("switch", "-q", "main")
        repo.git("merge", "-q", "--ff-only", "fix/upgrade-client")
        _land_fixture(repo)
        if tomllib.loads((repo.path / "forge.toml").read_text("utf-8")).get("stage", "live") != "prototype":
            approved_constitution(repo)


def _configured(repo, gh, tmp_path, history, keys):
    """A new or adopted client with the grill models, a stub reader and these roadmap keys."""
    _client(repo, gh, tmp_path, history)
    configured = repo.forge("fix", "start", "Configure the client", "--done", "The client is configured",
                            "--slug", "configure-client", "--kind", "mechanical")
    assert configured.returncode == 0, configured.stderr
    main = repo.path
    repo.path = worktree(repo, "fix/configure-client")
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "client"\n{GRILL}')
    repo.write("plans/roadmap.json", json.dumps({"items": [{"key": key} for key in keys]}))
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Configure the client")
    _install(repo.bin, "claude", READER.format(python=sys.executable))
    repo.path = main
    repo.git("merge", "-q", "--ff-only", "fix/configure-client")
    _land_fixture(repo)
    if not (repo.path / "docs/product/CONSTITUTION.md").exists():
        approved_constitution(repo)


# ponytail: about 25 forge commands; on a loaded Windows runner they need more than the 300 s CI default.
@pytest.mark.timeout(600)
@pytest.mark.parametrize("history", ["new"])
def test_1_dependency_map_and_stage_timelines_use_the_command_data(
        repo, gh, tmp_path, claude_payload, monkeypatch, history):
    # Plain-text run fixtures give deterministic stage durations here.
    _configured(repo, gh, tmp_path, history, ("SHOP", "PACK", "PLAN", "IDEA"))
    monkeypatch.setenv("FORGE_NOW", "2026-10-09T10:00:00+00:00")
    packing = DOC.replace("Shoppers can save a basket", "Baskets can be packed").replace(
        "Save a basket |", "Prepare packaging |")
    ready(repo, "PACK", packing)
    new_story(repo, "PLAN", "Plan the next improvement")
    doc = DOC.replace("`tests/test_share.py` | SAVE | yes |",
                      "`tests/test_share.py` | SHOW, PACK/SAVE | yes |")
    doc = doc.replace("\nNew moving parts:",
                      "\n| EXTRA | Print a basket | Paper copy | 1 | `print.py` | "
                      "`tests/test_print.py` | none | no |\n"
                      "| BUSY | Change the basket page | Page improvement | 2 | `src/page.py` | "
                      "`tests/test_busy.py` | SHOW | no |\n\nNew moving parts:")
    story_tree = ready(repo, "SHOP", doc)
    assert hook(repo, claude_plan(claude_payload, doc, cwd=story_tree)).returncode == 0

    # This approved plan predates the overlap check; keep BUSY independent so the board
    # still proves that an active overlapping Scope blocks a legacy part at runtime.
    approved_legacy_doc = doc.replace("`tests/test_busy.py` | SHOW | no |",
                                     "`tests/test_busy.py` | none | no |")
    (story_tree / "plans/SHOP.md").write_text(approved_legacy_doc, encoding="utf-8")
    repo.git("add", "plans/SHOP.md", cwd=story_tree)
    repo.git("commit", "-qm", "Keep the approved part independent", cwd=story_tree)
    legacy_read = repo.forge("read", "SHOP")
    assert legacy_read.returncode == 0, legacy_read.stdout + legacy_read.stderr

    def task_state(tid, status):
        branch = f"task/SHOP-{tid}"
        folder = tmp_path / f"part-{tid}"
        repo.git("worktree", "add", "-q", "-b", branch, str(folder), "story/SHOP")
        state = folder / f".factory/stories/SHOP/tasks/{tid}.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({"branch": branch, "status": status, "round": 1,
                                    "steps": [{"step": "start", "at": "2026-10-09T09:00:00Z"}]}),
                         encoding="utf-8")
        repo.git("add", "-A", cwd=folder)
        repo.git("commit", "-qm", "Start the part", cwd=folder)
        return branch

    save = task_state("SAVE", "working")
    accepted = repo.forge("fix", "start", "Accept the saved basket", "--done", "The basket is accepted",
                         "--slug", "accept-basket")
    assert accepted.returncode == 0, accepted.stderr
    accept_tree = worktree(repo, "fix/accept-basket")
    repo.git("merge", "-q", "--squash", save, cwd=accept_tree)
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-09-20T10:00:00+00:00")
    repo.git("commit", "-qm", "Accept the saved basket", cwd=accept_tree)
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    repo.git("merge", "-q", "--ff-only", "fix/accept-basket")
    _land_fixture(repo)
    task_state("SHOW", "working")
    fixed = repo.forge("fix", "start", "Readme greets new readers", "--done", "Readers see a greeting",
                       "--slug", "readme-greets")
    assert fixed.returncode == 0, fixed.stderr
    readme_record = worktree(repo, "fix/readme-greets") / ".factory/fixes/readme-greets.json"
    readme_record.write_text(json.dumps({**json.loads(readme_record.read_text("utf-8")), "scope": ["readme-greets.txt"]}), "utf-8")
    records = []
    for item in ("SHOP/SHOW", "readme-greets"):
        for step, seconds, outcome in (("worker round", 120, "completed"),
                                       ("test run", 30, "completed"), ("review", 60, "clean")):
            records.append({"item": item, "round": 1, "step": step, "seconds": seconds,
                            "start": "2026-10-09T09:00:00Z", "outcome": outcome})
    forge = repo.path / ".git/forge"
    forge.mkdir(parents=True, exist_ok=True)
    (forge / "timings.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), "utf-8")
    (forge / "events.jsonl").write_text("".join(json.dumps({
        "event": "run start", "id": item + ":ci", "item": item, "round": 1,
        "kind": "ci", "at": "2026-10-09T09:59:00Z"}) + "\n"
        for item in ("SHOP/SHOW", "readme-greets")), "utf-8")

    machine = repo.forge("board", "--json")
    assert machine.returncode == 0, machine.stderr
    data = json.loads(machine.stdout)
    rows = {r["id"]: r for r in data["items"]}
    children = {r["id"]: r for r in rows["SHOP"]["children"]}
    assert set(children) == {"SHOP/SHOW"}, "Old merged parts stay outside active item rows"
    maps = {r["id"]: r for r in data["dependency_maps"]}
    parts = {r["id"]: r for r in maps["SHOP"]["parts"]}
    assert set(parts) == {"SHOP/SAVE", "SHOP/SHOW", "SHOP/SHARE", "SHOP/EXTRA", "SHOP/BUSY"}
    assert parts["SHOP/SHOW"]["waits_for"] == ["SHOP/SAVE"]
    assert parts["SHOP/SHARE"]["waits_for"] == ["SHOP/SHOW", "PACK/SAVE"]
    assert parts["SHOP/EXTRA"]["waits_for"] == [], "This unstarted part can start now"
    assert {key: part["status"] for key, part in parts.items()} == {
        "SHOP/SAVE": "Merged", "SHOP/SHOW": "Running",
        "SHOP/SHARE": "Waiting", "SHOP/EXTRA": "Can start now", "SHOP/BUSY": "Waiting"}
    assert parts["SHOP/BUSY"]["waits_for"] == ["SHOP/SHOW"], "Active scopes block starting"
    assert maps["PACK"]["parts"][0]["status"] == "Not started", "Unapproved stories cannot start"
    next_steps = repo.forge("next")
    assert next_steps.returncode == 0, next_steps.stderr
    assert "Next: forge task start SHOP/EXTRA" in next_steps.stdout
    assert "Next: forge task start PACK/SAVE" not in next_steps.stdout
    assert "Next: forge task start SHOP/BUSY" not in next_steps.stdout
    # Overlap without an explicit After dependency now uses the file-queue wait wording.
    assert "SHOP/BUSY is waiting for SHOP/SHOW on src/page.py." in next_steps.stdout

    # The merged part folds into the story's done count; the unfinished ones each get a column.
    assert maps["SHOP"]["done"] == 1
    assert parts["SHOP/SAVE"]["column"] is None
    assert all(parts[key]["column"] is not None for key in parts if key != "SHOP/SAVE")
    assert (rows["SHOP"]["stage"], rows["SHOP"]["status"]) == ("building", "In progress: 1 of 5 parts finished")

    for row in (children["SHOP/SHOW"], rows["readme-greets"]):
        stages = {s["name"]: s for s in row["stages"]}
        assert {name: stages[name]["seconds"] for name in stages} == {
            "Build": 120, "Tests": 30, "Review": 60, "CI": None, "Merge": None}
        assert stages["CI"]["status"] == "running"
        assert row["activity"] == {"status": "running", "action": "ci"}
        assert row["took"] == ["Build: 2 minutes", "Tests: 30 seconds", "Review: 1 minute", "Checks: 1 minute"]
    done = 3 if history == "adopted-v1.2.2" else 2
    expected_counts = {
        "stories": {"done": 0, "building": 1, "approved, not started": 0, "waiting for approval": 1,
                    "planning": 1, "no plan yet": 1},
        "parts": {"done": 1, "ready to merge": 0, "in progress": 1, "to do": 3},
        "fixes": {"done": done, "ready to merge": 0, "in progress": 1, "to do": 0},
        "finished_last_7_days": {"parts": 0, "fixes": done}}
    assert data["team"]["counts"] == expected_counts

    # A worker remains live while it runs tests; the narrower current activity wins.
    from test_worker_liveness_controls_next_step import live_identity, record_live_lane

    identity = live_identity()
    with (forge / "events.jsonl").open("a", encoding="utf-8") as events:
        for kind in ("work", "test"):
            events.write(json.dumps({"event": "run start", "id": "show:" + kind,
                                     "item": "SHOP/SHOW", "round": 1, "kind": kind,
                                     **({"process": {key: identity[key] for key in ("pid", "started")}}
                                        if kind == "test" else {}),
                                     "at": "2026-10-09T10:00:00Z"}) + "\n")
    record_live_lane(repo, "SHOP/SHOW", "test", identity, identity, round_number=1,
                     started_at="2026-10-09T10:00:00Z")
    out = tmp_path / "board.json"
    assert repo.forge("board", "--out", str(out)).returncode == 0
    show = next(child for item in json.loads(out.read_text("utf-8"))["items"]
                for child in item["children"] if child["id"] == "SHOP/SHOW")
    assert show["activity"] == {"status": "running", "action": "test"}

    # The count consumes the close producer's recorded reviewed-head receipt;
    # machine-view tests own close/check production on both client histories.
    receipts = forge / "ready"
    receipts.mkdir(exist_ok=True)
    (receipts / "readme-greets.json").write_text(json.dumps({
        "review": "clean", "commit": repo.git("rev-parse", "fix/readme-greets")}), "utf-8")
    with (forge / "events.jsonl").open("a", encoding="utf-8") as events:
        events.write(json.dumps({"event": "run end", "id": "readme-greets:ci:end",
                                 "run_id": "readme-greets:ci", "item": "readme-greets",
                                 "kind": "ci", "at": "2026-10-09T10:00:00Z"}) + "\n")
    ready_counts = {**expected_counts, "fixes": {**expected_counts["fixes"], "in progress": 0, "ready to merge": 1}}
    ready_json = repo.forge("board", "--json")
    assert ready_json.returncode == 0, ready_json.stderr
    assert json.loads(ready_json.stdout)["team"]["counts"] == ready_counts

    # A story counts once as ready only when every remaining part is ready.
    plan_tree = worktree(repo, "story/PLAN")
    plan_doc = "\n".join(line for line in DOC.splitlines()
                         if not line.startswith(("3. ", "| SHARE |")))
    plan_doc = plan_doc.replace("`src/basket.py`", "`src/plan-save.py`").replace(
        "`src/page.py`", "`src/plan-show.py`").replace("| SAVE | yes |", "| none | yes |")
    plan_path = plan_tree / "plans/PLAN.md"
    plan_path.write_text(plan_doc + "\nAn earlier draft.\n", encoding="utf-8")
    monkeypatch.setenv("FORGE_NOW", "2026-10-09T10:00:00+00:00")
    earlier = repo.forge("read", "PLAN")
    assert earlier.returncode == 0, earlier.stderr
    plan_path.write_text(plan_doc, encoding="utf-8")
    monkeypatch.setenv("FORGE_NOW", "2026-10-09T10:01:00+00:00")
    plan_read = repo.forge("read", "PLAN")
    assert plan_read.returncode == 0, plan_read.stderr
    read_notes = (plan_tree / "plans/PLAN.read.md").read_text(encoding="utf-8")
    read_hash = re.search(r"^read_hash: (.+)$", read_notes, re.M)[1]
    read_at = re.search(r"^read_at: (.+)$", read_notes, re.M)[1]
    monkeypatch.setenv("FORGE_NOW", "2026-10-09T10:06:00+00:00")
    assert hook(repo, claude_plan(claude_payload, plan_doc, cwd=plan_tree)).returncode == 0
    approved = json.loads((plan_tree / ".factory/stories/PLAN/story.json").read_text(encoding="utf-8"))
    assert approved["approval"]["plan_hash"] == read_hash
    assert approved["approval"]["read_at"] == read_at
    approval_board = repo.forge("board", "--json")
    assert approval_board.returncode == 0, approval_board.stderr
    plan_row = next(row for row in json.loads(approval_board.stdout)["items"] if row["id"] == "PLAN")
    assert plan_row["item_time"]["seconds"]["waiting_for_approval"] == 300
    for tid in ("SAVE", "SHOW"):
        started = repo.forge("task", "start", f"PLAN/{tid}")
        assert started.returncode == 0, started.stderr
    part_counts = {**ready_counts, "stories": {**ready_counts["stories"], "planning": 0, "building": 2},
                   "parts": {"done": 1, "ready to merge": 1, "in progress": 2, "to do": 3}}
    for tid in ("SAVE", "SHOW"):
        (receipts / "PLAN").mkdir(exist_ok=True)
        (receipts / "PLAN" / f"{tid}.json").write_text(json.dumps({
            "review": "clean", "commit": repo.git("rev-parse", f"task/PLAN-{tid}")}), "utf-8")
        plan_json = repo.forge("board", "--json")
        assert plan_json.returncode == 0, plan_json.stderr
        if tid == "SHOW":
            part_counts = {**part_counts, "parts": {"done": 1, "ready to merge": 2, "in progress": 1, "to do": 3}}
        assert json.loads(plan_json.stdout)["team"]["counts"] == part_counts
    plan_next = repo.forge("next")
    assert plan_next.returncode == 0, plan_next.stderr
    assert all(f"PLAN/{tid} is ready to merge." in plan_next.stdout
               for tid in ("SAVE", "SHOW"))
    # These started records are outside land's close queue despite the board receipts.
    assert "Next: merge its pull request, then forge next" in plan_next.stdout
    assert "Next: forge land " not in plan_next.stdout

    # Task/fix checkouts retain an equally recent inherited story record, but
    # the owning story's live task table is what next and board must both read.
    table_edit = doc.replace("SHOW, PACK/SAVE | yes |", "SAVE, PACK/SAVE | yes |")
    table_edit = table_edit.replace("\nNew moving parts:",
                                    "\n| ADDED | Export a basket | A portable copy | 1 | "
                                    "`src/export.py` | `tests/test_export.py` | none | no |"
                                    "\n\nNew moving parts:")
    table_edit = re.sub(r"^(\| )(SAVE|SHOW|SHARE|EXTRA|BUSY|ADDED)( \|)",
                        r"\1`\2`\3", table_edit, flags=re.M)
    (story_tree / "plans/SHOP.md").write_text(table_edit, encoding="utf-8")
    table_next = repo.forge("next")
    assert table_next.returncode == 0, table_next.stderr
    assert "Next: forge read SHOP" in table_next.stdout
    assert "Next: forge task start SHOP/EXTRA" not in table_next.stdout
    assert "Next: forge task start SHOP/ADDED" not in table_next.stdout
    table_json = repo.forge("board", "--json")
    assert table_json.returncode == 0, table_json.stderr
    edited_map = next(m for m in json.loads(table_json.stdout)["dependency_maps"] if m["id"] == "SHOP")
    edited_parts = {p["id"]: p for p in edited_map["parts"]}
    assert set(edited_parts) == {*parts, "SHOP/ADDED"}
    assert edited_parts["SHOP/SHARE"]["waits_for"] == ["SHOP/SAVE", "PACK/SAVE"]
    assert {key: edited_parts[key]["status"] for key in
            ("SHOP/SAVE", "SHOP/SHOW", "SHOP/EXTRA", "SHOP/ADDED")} == {
        "SHOP/SAVE": "Merged", "SHOP/SHOW": "Running",
        "SHOP/EXTRA": "Not started", "SHOP/ADDED": "Not started"}
    assert edited_parts["SHOP/ADDED"]["title"] == "Export a basket"
    assert edited_map["done"] == 1, "Merged parts fold into the story's done count"

    # An edited approved plan requires another read before an idle part starts.
    changed = doc.replace("Shoppers can save a basket and come back to it later.",
                          "Shoppers can save a basket and return tomorrow.")
    (story_tree / "plans/SHOP.md").write_text(changed, encoding="utf-8")
    reread = repo.forge("next")
    assert reread.returncode == 0, reread.stderr
    assert "Next: forge read SHOP" in reread.stdout
    assert "Next: forge task start SHOP/EXTRA" not in reread.stdout
    after_change = repo.forge("board", "--json")
    assert after_change.returncode == 0, after_change.stderr
    shop_map = next(m for m in json.loads(after_change.stdout)["dependency_maps"] if m["id"] == "SHOP")
    assert next(p for p in shop_map["parts"] if p["id"] == "SHOP/EXTRA")["status"] == "Not started"


@pytest.mark.timeout(600)
@pytest.mark.parametrize("stack_setting", [None, "off"])
def test_2_board_json_tracks_dependency_waits_from_approval_through_merge(
        env, monkeypatch, stack_setting):
    # The stack status test checks a live wait. Only a fresh clone after both
    # merges can expose missing history that local events would hide.
    from test_last_task_records_story_outcome import github_merge
    from test_stack_start import configured, reviewed, start

    repo = configured(env, setting=stack_setting)

    def at(value):
        monkeypatch.setenv("FORGE_NOW", value)
        monkeypatch.setenv("GIT_COMMITTER_DATE", value)

    def dependency_seconds(cwd=None, item="STACK/B"):
        machine = repo.forge("board", "--json", cwd=cwd)
        assert machine.returncode == 0, machine.stdout + machine.stderr
        data = json.loads(machine.stdout)
        part = next(child for parent in data["items"] for child in parent["children"]
                    if child["id"] == item)
        return part["item_time"]["seconds"]["waiting_for_dependency"]

    at("2026-09-25T10:10:00+00:00")
    if stack_setting is None:
        shown = repo.forge("next")
        assert shown.returncode == 0, shown.stdout + shown.stderr
    assert dependency_seconds() == 600, "The unstarted wait begins at the recorded approval"

    at("2026-09-25T10:20:00+00:00")
    # A runner can publish a stackable base even though it cannot stack work itself.
    with monkeypatch.context() as runner:
        runner.setenv("FORGE_RUNNER", "1")
        reviewed(env)
    at("2026-09-25T10:25:00+00:00")
    before_release = dependency_seconds()
    if stack_setting is None:
        assert before_release == 1200, "A reviewed base makes stacking eligible"
        other = env.tmp / "after-review"
        repo.git("clone", "-q", repo.git("remote", "get-url", "origin"), str(other))
        assert dependency_seconds(other) == 1200, "Another clone has only the approved plan and published review"
        shown = repo.forge("next", cwd=other)
        assert shown.returncode == 0, shown.stdout + shown.stderr
        assert "Next: forge task start STACK/B" in shown.stdout
        upper, _ = start(repo, "B")
        at("2026-09-25T10:35:00+00:00")
        env.commit(upper, "use.py", "B_VALUE = 1\n")
        env.open_pr("")
        closed = env.close("STACK/B")
        assert closed.returncode == 0, closed.stdout + closed.stderr

        at("2026-09-25T10:40:00+00:00")
        with monkeypatch.context() as runner:
            runner.setenv("FORGE_RUNNER", "1")
            shown = repo.forge("next")
        assert shown.returncode == 0, shown.stdout + shown.stderr
        assert dependency_seconds() == 1500, "The stacked merge wait is a separate interval"

    else:
        assert before_release == 1500, "With stacking off the wait continues until merge"
        shown = repo.forge("next")
        assert shown.returncode == 0, shown.stdout + shown.stderr

    release_at = "2026-09-25T11:00:00+00:00"
    at(release_at)
    github_merge(env, "task/STACK-A", merged_at=release_at)
    merged = repo.forge("merge", "STACK/A")
    assert merged.returncode == 0, merged.stdout + merged.stderr
    assert dependency_seconds() == (2700 if stack_setting is None else 3600)
    if stack_setting is None:
        assert dependency_seconds(item="STACK/C") == 1200, "A later merge cannot extend an unstarted sibling's wait"

    _install(repo.bin, "gh", GH_STUB.format(python=sys.executable))
    if stack_setting == "off":
        at("2026-09-25T11:15:00+00:00")
        upper, _ = start(repo, "B")
        at("2026-09-25T11:20:00+00:00")
        env.commit(upper, "use.py", "B_VALUE = 1\n")
    else:
        at("2026-09-25T11:05:00+00:00")
    env.open_pr("")
    closed = env.close("STACK/B")
    assert closed.returncode == 0, closed.stdout + closed.stderr

    at("2026-09-25T11:30:00+00:00")
    (repo.bin / "github-merged").unlink()
    (repo.bin / "github-merge").rename(repo.bin / "github-merge-A")
    github_merge(env, "task/STACK-B", merged_at="2026-09-25T11:30:00+00:00")
    merged = repo.forge("merge", "STACK/B")
    assert merged.returncode == 0, merged.stdout + merged.stderr
    at("2026-09-25T11:35:00+00:00")
    remote = env.tmp / "after-both-merges"
    repo.git("clone", "-q", repo.git("remote", "get-url", "origin"), str(remote))
    repo.path = remote
    assert dependency_seconds() == (2700 if stack_setting is None else 3600), (
        "Completed parts keep their proven dependency waits")


def test_3_live_board_keeps_cross_story_wait_after_external_merge(env, monkeypatch):
    # Audit: cross-story work cannot stack; an earlier clean review must not hide its approval wait,
    # and a remote merge must end that wait in the cached live row.
    # Existing test_2 proves same-story command snapshots, not cross-story cache refresh.
    from test_board_server import clone, live, pushed, snapshot
    from test_stack_start import configured, reviewed
    from test_task import story

    repo = configured(env)
    other = DOC.replace("| none | no |", "| STACK/A | no |")
    story(repo, other, other, "DEPEND")
    repo.git("push", "-q", "origin", "story/DEPEND")

    def seconds(url):
        dependent = next(child for item in snapshot(url)["items"] for child in item["children"]
                         if child["id"] == "DEPEND/SAVE")
        return dependent["item_time"]["seconds"]["waiting_for_dependency"]

    monkeypatch.setenv("FORGE_NOW", "2026-09-25T10:10:00+00:00")
    reviewed(env)
    shown = repo.forge("next")
    assert shown.returncode == 0, shown.stdout + shown.stderr
    teammate = clone(repo, env.tmp)

    with live(repo, FORGE_NOW="2026-09-25T10:20:00+00:00") as url:
        assert seconds(url) == 1200, "A clean review cannot release work in another story"
        monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-09-25T10:15:00+00:00")
        teammate.git("merge", "-q", "--squash", "origin/task/STACK-A")
        pushed(teammate, "Merge the reviewed work", {})
        repo.git("fetch", "-q", "origin")
        assert seconds(url) == 900, "The live row keeps the wait up to the external merge"
