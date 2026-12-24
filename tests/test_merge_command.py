"""src/forge/merge.py merges ready pull requests, preserves local work and archives chats."""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import GH_STUB, _install
from test_close import GREEN, body, env, run
from test_codex_reader import GRILL
from test_codex_worker import ROOT, _toml
from test_codex_worker import sdk_data  # noqa: F401
from test_doctor_fix import _pr_page, _prs
from test_story import DOC, new_story, setup

pytestmark = pytest.mark.platform

STORY = "FORGE-MERGE-1"


def _ready(env):
    env.commit(env.repo.path, "forge.toml", (env.repo.path / "forge.toml").read_text("utf-8")
               + 'merge = "agent"\n')
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_fix()
    env.open_pr("")
    env.checks(GREEN)
    closed = env.close(item)
    assert closed.returncode == 0, closed.stderr
    return item, where


def _merge_at_github(env, local_commit=None, item="tidy-readme", branch=None):
    """The gh edge performs a squash in the fixture's bare remote, as GitHub would."""
    stub = GH_STUB.format(python=sys.executable)
    branch = branch or f"fix/{item}"
    head = env.repo.git("rev-parse", branch)
    code = '''import json, pathlib, subprocess, sys
here = pathlib.Path(__file__).resolve().parent
if sys.argv[1:3] == ["pr", "view"] and (here / "github-merged").exists():
    with (here / "gh-calls.jsonl").open("a", encoding="utf-8") as calls:
        calls.write(json.dumps(sys.argv[1:]) + "\\n")
    if "--jq" in sys.argv:
        print("MERGED")
    else:
        print(json.dumps({"number": 7, "state": "MERGED", "baseRefName": "main",
                          "headRefOid": MERGED_OID, "headRefName": "fix/tidy-readme",
                          "title": "Tidy readme", "isDraft": False}))
    sys.exit(0)
if sys.argv[1:3] == ["pr", "merge"]:
    args = sys.argv[1:]
    with (here / "gh-calls.jsonl").open("a", encoding="utf-8") as calls:
        calls.write(json.dumps(args) + "\\n")
    if "--squash" not in args or "--delete-branch" in args:
        sys.exit(1)
    if LOCAL_COMMIT:
        subprocess.run(["git", "-C", LOCAL_COMMIT, "commit", "-q", "--allow-empty",
                        "-m", "Keep this local work"], check=True)
    remote = pathlib.Path(REMOTE)
    checkout = here / "github-merge"
    subprocess.run(["git", "clone", "-q", str(remote), str(checkout)], check=True)
    subprocess.run(["git", "fetch", "-q", "origin", "fix/tidy-readme"], cwd=checkout, check=True)
    actual = subprocess.run(["git", "rev-parse", "FETCH_HEAD"], cwd=checkout, check=True,
                            capture_output=True, text=True).stdout.strip()
    if actual != args[args.index("--match-head-commit") + 1]:
        sys.exit(1)
    subprocess.run(["git", "merge", "--squash", "FETCH_HEAD"], cwd=checkout, check=True,
                   capture_output=True)
    subprocess.run(["git", "commit", "--allow-empty", "-q", "-m", args[args.index("--subject") + 1]],
                   cwd=checkout, check=True)
    subprocess.run(["git", "push", "-q", "origin", "main"], cwd=checkout, check=True)
    (here / "github-merged").write_text("merged", encoding="utf-8")
    sys.exit(0)
'''.replace("REMOTE", repr(env.repo.git("remote", "get-url", "origin"))).replace("MERGED_OID", repr(head)).replace(
    "LOCAL_COMMIT", repr(str(local_commit)) if local_commit else "None").replace(
    "fix/tidy-readme", branch)
    if item != "tidy-readme":
        code = code.replace("fix/tidy-readme", f"fix/{item}").replace("github-merge", f"github-{item}-merge")
    _install(env.repo.bin, "gh", "#!" + sys.executable + "\n" + code + stub.split("\n", 1)[1])


def _archiving_codex(repo, sdk_data, tmp_path, monkeypatch):
    stub = (ROOT / "tests" / "stubs" / "codex-app-server").read_text(encoding="utf-8")
    stub = stub.replace('THREAD, TURN = "thr-stub-1", "turn-stub-1"',
                        'THREAD, TURN = os.environ.get("STUB_THREAD", "thr-stub-1"), "turn-stub-1"')
    stub = stub.replace('        elif method == "turn/start":',
                        '        elif method == "turn/start":\n'
                        '            if os.environ.get("STUB_NO_TURN"):\n'
                        '                return')
    stub = stub.replace('        elif method == "thread/name/set":',
                        '        elif method == "thread/archive":\n'
                        '            if os.environ.get("STUB_NOTES"):\n'
                        '                log(notes_exist=pathlib.Path(os.environ["STUB_NOTES"]).is_file())\n'
                        '            if (os.environ.get("STUB_ARCHIVE_FAIL") or\n'
                        '                    os.environ.get("STUB_ARCHIVE_FAIL_THREAD") == message["params"]["threadId"]):\n'
                        '                send(id=message["id"], error={"code": -32603, "message": "archive failed"})\n'
                        '            else:\n'
                        '                reply(message, {})\n'
                        '        elif method == "thread/name/set":')
    _install(repo.bin, "codex-app-server", stub)
    program = repo.bin / ("codex-app-server.cmd" if os.name == "nt" else "codex-app-server")
    monkeypatch.setenv("CODEX_BIN", str(program))
    monkeypatch.setenv("XDG_DATA_HOME", str(sdk_data))
    home = tmp_path / "codex-home"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    # Codex runs project hooks, Forge's guard among them, only in a project it trusts.
    (home / "config.toml").write_text(
        f'[projects.{json.dumps(str(repo.path))}]\ntrust_level = "trusted"\n', encoding="utf-8")
    return repo.bin / "codex-app-server.jsonl"


def test_4_merge_refuses_a_changed_head_and_checks_the_recorded_head(env):
    item, where = _ready(env)
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    published_body = body(env.gh_calls("pr", "edit")[-1])
    env.gh.respond("pr", "view", stdout=json.dumps({
        "number": 7, "state": "OPEN", "baseRefName": "main", "headRefOid": head,
        "headRefName": "fix/tidy-readme", "title": "Tidy readme", "isDraft": False, "body": ""}))
    ready = env.repo.path / ".git" / "forge" / "ready" / f"{item}.json"
    saved = ready.read_text("utf-8")
    ready.unlink()
    missing = env.repo.forge("merge", item)
    assert missing.stderr == (f"Forge has no clean ready record for {item}.\n"
                              f"Next: forge close {item}\n")
    ready.write_text(saved.replace('"clean"', '"blocked"'), encoding="utf-8")
    unclean = env.repo.forge("merge", item)
    assert unclean.stderr == (f"Forge has no clean ready record for {item}.\n"
                              f"Next: forge close {item}\n")
    assert not env.gh_calls("pr", "merge")
    ready.write_text(saved, encoding="utf-8")
    env.gh.respond("pr", "view", stdout=json.dumps({
        "number": 7, "state": "OPEN", "baseRefName": "main", "headRefOid": "wrong",
        "headRefName": "fix/tidy-readme", "title": "Tidy readme", "isDraft": False,
        "body": published_body}))
    changed = env.repo.forge("merge", item)
    assert changed.returncode != 0
    assert changed.stderr == (f"The pull request's head changed since Forge recorded {item} ready.\n"
                              f"Next: forge close {item}\n")
    assert not env.gh_calls("pr", "merge")

    env.gh.respond("pr", "view", stdout=json.dumps({
        "number": 7, "state": "CLOSED", "baseRefName": "main", "headRefOid": head,
        "headRefName": "fix/tidy-readme", "title": "Tidy readme", "isDraft": False,
        "body": published_body}))
    closed_pr = env.repo.forge("merge", item)
    assert closed_pr.stderr == (f"Forge needs an open pull request for {item} targeting main "
                                f"from fix/tidy-readme.\nNext: open or correct its pull request, "
                                f"then forge close {item}\n")
    assert not env.gh_calls("pr", "merge")

    env.gh.respond("pr", "view", stdout=json.dumps({
        "number": 7, "state": "OPEN", "baseRefName": "other", "headRefOid": head,
        "headRefName": "fix/tidy-readme", "title": "Tidy readme", "isDraft": False,
        "body": published_body}))
    wrong_target = env.repo.forge("merge", item)
    assert wrong_target.stderr == (f"Forge needs an open pull request for {item} targeting main "
                                   f"from fix/tidy-readme.\nNext: open or correct its pull request, "
                                   f"then forge close {item}\n")
    assert not env.gh_calls("pr", "merge")

    env.gh.respond("pr", "view", stdout=json.dumps({
        "number": 7, "state": "OPEN", "baseRefName": "main", "headRefOid": head,
        "headRefName": "fix/tidy-readme", "title": "Tidy readme", "isDraft": False,
        "body": published_body}))
    env.checks([run("tests", "failure"), run("forge-pr-check")])
    endpoint = f"repos/{{owner}}/{{repo}}/commits/{head}"
    check_runs_path = f"{endpoint}/check-runs?per_page=100"
    statuses_path = f"{endpoint}/status?per_page=100"
    before_check_runs = len(env.gh_calls("api", path=check_runs_path))
    before_statuses = len(env.gh_calls("api", path=statuses_path))
    red = env.repo.forge("merge", item)
    assert red.stderr == (f"Checks failed on the pull request: tests.\n"
                          f"Next: forge work {item}\n")
    check_runs = env.gh_calls("api", path=check_runs_path)
    statuses = env.gh_calls("api", path=statuses_path)
    assert len(check_runs) == before_check_runs + 1
    assert len(statuses) == before_statuses + 1
    # The fresh reads must cover all pages on the recorded head. The watcher
    # can also request HTTP headers for its next conditional read.
    assert "--paginate" in check_runs[-1] and ".check_runs[]" in check_runs[-1]
    assert "--paginate" in statuses[-1] and ".statuses[]" in statuses[-1]
    assert not env.gh_calls("pr", "merge")
    env.checks(GREEN)
    env.gh.respond("pr", "merge", stderr="merge queue refused the request\n", exit=1)
    refused = env.repo.forge("merge", item)
    assert refused.stderr == (f"GitHub did not merge the pull request for {item}: merge queue "
                              f"refused the request.\nNext: check the pull request, then forge merge {item}\n")
    env.gh.respond("pr", "merge")
    pending = env.repo.forge("merge", item)
    assert pending.stderr == (f"GitHub has not finished merging the pull request for {item}.\n"
                              f"Next: check the pull request, then forge merge {item}\n")
    _merge_at_github(env)
    merged = env.repo.forge("merge", item)
    assert merged.returncode == 0, merged.stderr
    assert any("--match-head-commit" in call and head in call for call in env.gh_calls("pr", "merge"))
    assert (env.repo.path / "app.py").is_file() is False
    assert env.repo.git("show", "origin/main:app.py") == "print('hello')"
    assert env.repo.git("log", "-1", "--format=%s", "origin/main") == "Tidy readme"
    assert env.repo.git("ls-remote", "--heads", "origin", "fix/tidy-readme") == ""
    assert not where.exists()
    assert "fix/tidy-readme" not in env.repo.git("branch", "--list", "fix/tidy-readme")


def _check_dirty_merge(
        env, sdk_data, tmp_path, monkeypatch):
    item, where = _ready(env)
    stub = _archiving_codex(env.repo, sdk_data, tmp_path, monkeypatch)
    folder = env.repo.path / ".git" / "forge"
    body_log = env.repo.bin / "gh-bodies.jsonl"
    bodies_before = len(body_log.read_text("utf-8").splitlines()) if body_log.exists() else 0
    record = folder / "threads" / "fix" / f"{item}.log"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(''.join(json.dumps({"conversation": thread, "turn": "turn-1"}) + "\n"
                              for thread in ("thr-one", "thr-two")), encoding="utf-8")
    timing = {"item": item, "round": 1, "step": "worker round",
              "start": env.repo.git("show", "-s", "--format=%cI", f"fix/{item}", cwd=where),
              "seconds": 15, "outcome": "passed"}
    timings = folder / "timings.jsonl"
    with timings.open("a", encoding="utf-8") as history:
        history.write(json.dumps(timing) + "\n")
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    env.gh.respond("pr", "view", stdout=json.dumps({
        "number": 7, "state": "OPEN", "baseRefName": "main", "headRefOid": head,
        "headRefName": "fix/tidy-readme", "title": "Tidy readme", "isDraft": False}))
    env.gh.respond("pr", "merge")
    queued = env.repo.forge("merge", item)
    assert "GitHub has not finished merging" in queued.stderr
    assert where.exists()
    _merge_at_github(env)
    subprocess.run([sys.executable, str(env.repo.bin / "gh"), "pr", "merge", "7", "--squash", "--subject", "Tidy readme",
                    "--match-head-commit", head], cwd=env.repo.path, check=True)
    env.gh.respond("pr", "list", "--state", "merged", stdout=json.dumps(
        [{"headRefName": "fix/tidy-readme"}]))
    env.gh.respond("pr", "list", "--head", "fix/tidy-readme", stdout=json.dumps([{
        "state": "MERGED", "number": 7, "body": "<!-- forge:begin -->\n<!-- forge:end -->", "headRefOid": head,
        "mergedAt": env.repo.git("show", "-s", "--format=%cI", "main", cwd=env.tmp / "remote.git")}]))
    page = _pr_page(("fix/tidy-readme", head, "MERGED"))
    _prs(env.gh, stdout=page.replace('""', json.dumps("<!-- forge:begin -->\n<!-- forge:end -->")))
    assert f"Next: forge merge {item}" in env.repo.forge("next").stdout
    merge_calls = len(env.gh_calls("pr", "merge"))
    (where / "unsaved.txt").write_text("keep me\n", encoding="utf-8")
    remote = env.tmp / "remote.git"
    subprocess.run(["git", "-C", str(remote), "config", "receive.denyDeletes", "true"], check=True)
    monkeypatch.setenv("STUB_ARCHIVE_FAIL_THREAD", "thr-one")
    blocked = env.repo.forge("merge", item)
    assert blocked.returncode != 0
    assert blocked.stderr == (f"Forge could not delete the remote branch for {item}.\n"
                              f"Next: check the branch on GitHub, then forge merge {item}\n")
    assert env.repo.git("ls-remote", "--heads", "origin", "fix/tidy-readme")
    ready = folder / "ready" / f"{item}.json"
    assert ready.is_file()
    assert json.loads(ready.read_text("utf-8"))["pending_archives"] == ["thr-one"]
    assert record.is_file() and "thr-one" in record.read_text("utf-8")
    draft = folder / f"pr-body-{item.replace('/', '-')}.md"
    worktree_guard = folder / f"worktree-{item.replace('/', '-').casefold()}.guard"
    draft.write_text("old pull request draft\n", encoding="utf-8")
    worktree_guard.write_text("idle guard\n", encoding="utf-8")
    assert f"Next: forge merge {item}" in env.repo.forge("next").stdout
    assert ready.is_file() and json.loads(ready.read_text("utf-8"))["pending_archives"] == ["thr-one"]
    assert record.is_file() and "thr-one" in record.read_text("utf-8")
    assert not draft.exists()
    assert not worktree_guard.exists()
    subprocess.run(["git", "-C", str(remote), "config", "receive.denyDeletes", "false"], check=True)
    monkeypatch.delenv("STUB_ARCHIVE_FAIL_THREAD")
    merged = env.repo.forge("merge", item)
    assert merged.returncode == 0, merged.stderr
    assert len(env.gh_calls("pr", "merge")) == merge_calls
    # Confirmed merges save verified local files under .git/forge/recovery/ before removing the worktree.
    assert not where.exists(), merged.stdout
    copies = list((folder / "recovery" / item).glob("saved-*"))
    assert len(copies) == 1 and str(copies[0]) in merged.stdout, merged.stdout
    env.repo.git("fetch", "-q", str(copies[0] / "snapshot.bundle"), "refs/recovery/worktree")
    assert env.repo.git("show", "FETCH_HEAD:unsaved.txt") == "keep me"
    assert all("--delete-branch" not in call for call in env.gh_calls("pr", "merge"))
    assert env.repo.git("ls-remote", "--heads", "origin", "fix/tidy-readme") == ""
    calls = [json.loads(line) for line in stub.read_text("utf-8").splitlines()]
    archived = [call["params"]["threadId"] for call in calls
                if call.get("method") == "thread/archive"]
    assert set(archived) == {"thr-one", "thr-two"}
    assert archived.count("thr-one") == 2 and archived.count("thr-two") == 1
    assert not ready.exists()
    assert not record.exists() and not draft.exists() and not worktree_guard.exists()
    events = [json.loads(line) for line in (folder / "events.jsonl").read_text("utf-8").splitlines()]
    assert any(event.get("item") == item and event.get("event") == "item finished"
               for event in events)
    saved_timings = [json.loads(line) for line in timings.read_text("utf-8").splitlines()]
    assert timing in saved_timings
    published_bodies = [json.loads(line) for line in body_log.read_text("utf-8").splitlines()[bodies_before:]]
    published = next((text for text in reversed(published_bodies)
                      if "<!-- forge:time-record " in text), None)
    assert published is not None
    marker = re.search(r"<!-- forge:time-record (\{.*?\}) -->", published, re.S)
    assert marker is not None
    assert timing in json.loads(marker.group(1))["timings"]
    assert "Start to merge:" in published
    assert "start to merge; biggest wait:" in merged.stdout
    next_step = env.repo.forge("next")
    assert next_step.returncode == 0, next_step.stderr
    assert item not in next_step.stdout, next_step.stdout


def _check_later_local_commit(env):
    item, where = _ready(env)
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    env.gh.respond("pr", "view", stdout=json.dumps({
        "number": 7, "state": "OPEN", "baseRefName": "main", "headRefOid": head,
        "headRefName": "fix/tidy-readme", "title": "Tidy readme", "isDraft": False}))
    _merge_at_github(env, local_commit=where)
    merged = env.repo.forge("merge", item)
    assert merged.returncode == 0, merged.stderr
    # Locally advanced commits past the merged head are saved to a verified bundle before removal.
    assert not where.exists(), merged.stdout
    copies = list((env.repo.path / ".git" / "forge" / "recovery" / item).glob("saved-*"))
    assert len(copies) == 1 and str(copies[0]) in merged.stdout, merged.stdout
    env.repo.git("fetch", "-q", str(copies[0] / "snapshot.bundle"), "refs/recovery/head")
    assert env.repo.git("log", "-1", "--format=%s", "FETCH_HEAD") == "Keep this local work"
    assert env.repo.git("show", "origin/main:app.py") == "print('hello')"


def _check_record_without_turn(env, sdk_data, tmp_path, monkeypatch):
    config = (env.repo.path / "forge.toml").read_text("utf-8")
    env.commit(env.repo.path, "forge.toml", config.replace('workers = "claude"', 'workers = "codex"')
               + 'merge = "agent"\n'
               + 'models.fix = { model = "gpt-6-sol", effort = "low" }\n')
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_fix()
    stub = _archiving_codex(env.repo, sdk_data, tmp_path, monkeypatch)
    (Path(os.environ["CODEX_HOME"]) / "config.toml").write_text(
        f'[projects.{json.dumps(str(where))}]\ntrust_level = "trusted"\n', encoding="utf-8")
    monkeypatch.setenv("STUB_NO_TURN", "1")
    interrupted = env.repo.forge("work", item, cwd=where)
    assert interrupted.returncode != 0
    assert 'Codex conversation "Fix' in interrupted.stdout
    monkeypatch.delenv("STUB_NO_TURN")
    env.open_pr("")
    env.checks(GREEN)
    closed = env.close(item)
    assert closed.returncode == 0, closed.stderr
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    env.gh.respond("pr", "view", stdout=json.dumps({
        "number": 7, "state": "OPEN", "baseRefName": "main", "headRefOid": head,
        "headRefName": "fix/tidy-readme", "title": "Tidy readme", "isDraft": False}))
    _merge_at_github(env)
    merged = env.repo.forge("merge", item)
    assert merged.returncode == 0, merged.stderr
    calls = [json.loads(line) for line in stub.read_text("utf-8").splitlines()]
    assert [call["params"]["threadId"] for call in calls
            if call.get("method") == "thread/archive"] == ["thr-stub-1"]


def _check_locked_worktree(env):
    item, where = _ready(env)
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    env.gh.respond("pr", "view", stdout=json.dumps({
        "number": 7, "state": "OPEN", "baseRefName": "main", "headRefOid": head,
        "headRefName": "fix/tidy-readme", "title": "Tidy readme", "isDraft": False}))
    _merge_at_github(env)
    # A lock makes git worktree remove fail, as a program holding the folder open does on Windows.
    env.repo.git("worktree", "lock", str(where))
    merged = env.repo.forge("merge", item)
    assert merged.returncode == 0, merged.stdout + merged.stderr
    assert f"Merged {item}. Forge couldn't remove " in merged.stdout
    assert "Next: unlock it or close programs using it, then forge doctor --fix" in merged.stdout
    assert where.is_dir()
    assert env.repo.git("rev-parse", "--verify", "fix/tidy-readme")
    assert f"forge merge {item}" not in env.repo.forge("next").stdout


@pytest.mark.parametrize("scenario", ("dirty", "local_commit", "locked_worktree",
                                     "record_without_turn"))
def test_5_merge_cleans_up_and_preserves_local_work(
        env, sdk_data, tmp_path, monkeypatch, scenario, request):
    if scenario == "dirty":
        _check_dirty_merge(env, sdk_data, tmp_path, monkeypatch)
    elif scenario == "local_commit":
        _check_later_local_commit(env)
    elif scenario == "record_without_turn":
        request.getfixturevalue("claude_session")
        _check_record_without_turn(env, sdk_data, tmp_path, monkeypatch)
    else:
        _check_locked_worktree(env)


def test_7_cold_read_keeps_chats_after_writing_notes_even_when_archive_would_fail(
        repo, gh, tmp_path, monkeypatch, sdk_data):
    setup(repo, keys=("SHOP", "PASS", "WISH"))
    stub = _archiving_codex(repo, sdk_data, tmp_path, monkeypatch)
    monkeypatch.delenv("CODEX_THREAD_ID")
    monkeypatch.setenv("CLAUDECODE", "1")
    shop = new_story(repo, "SHOP")
    (shop / "plans" / "SHOP.md").write_text(DOC, encoding="utf-8")
    (shop / "forge.toml").write_text(_toml(repo.forge("--version").stdout.split()[-1],
                                           "claude", GRILL), encoding="utf-8")
    notes = shop / "plans" / "SHOP.read.md"
    monkeypatch.setenv("STUB_NOTES", str(notes))
    monkeypatch.setenv("STUB_THREAD", "thr-shop-read")
    # Reads once archived passing chats. Both findings and passing rounds now keep their chat.
    read = repo.forge("read", "SHOP")
    assert read.returncode == 0, read.stderr
    calls = [json.loads(line) for line in stub.read_text("utf-8").splitlines()]
    assert any(call.get("method") == "thread/start" for call in calls)
    assert notes.is_file() and not [call for call in calls if call.get("method") == "thread/archive"]
    shop_calls = len(calls)

    monkeypatch.setenv("STUB_CODEX_TEXT", "No findings.")
    monkeypatch.setenv("STUB_THREAD", "thr-pass-read")
    passing = new_story(repo, "PASS")
    (passing / "plans" / "PASS.md").write_text(DOC, encoding="utf-8")
    (passing / "forge.toml").write_text((shop / "forge.toml").read_text("utf-8"), encoding="utf-8")
    monkeypatch.setenv("STUB_NOTES", str(passing / "plans" / "PASS.read.md"))
    read = repo.forge("read", "PASS")
    assert read.returncode == 0, read.stderr
    calls = [json.loads(line) for line in stub.read_text("utf-8").splitlines()]
    assert not [call for call in calls[shop_calls:] if call.get("method") == "thread/archive"]
    assert (passing / "plans" / "PASS.read.md").is_file()
    assert "passed: yes" in (passing / "plans" / "PASS.read.md").read_text("utf-8")

    wish = new_story(repo, "WISH")
    (wish / "plans" / "WISH.md").write_text(DOC, encoding="utf-8")
    (wish / "forge.toml").write_text((shop / "forge.toml").read_text("utf-8"), encoding="utf-8")
    monkeypatch.setenv("STUB_NOTES", str(wish / "plans" / "WISH.read.md"))
    monkeypatch.setenv("STUB_THREAD", "thr-wish-read")
    monkeypatch.setenv("STUB_ARCHIVE_FAIL", "1")
    failed_archive = repo.forge("read", "WISH")
    assert failed_archive.returncode == 0, failed_archive.stderr
    assert (wish / "plans" / "WISH.read.md").is_file()
    wish_calls = [json.loads(line) for line in stub.read_text("utf-8").splitlines()][len(calls):]
    assert not [call for call in wish_calls if call.get("method") == "thread/archive"]
    assert "could not archive" not in failed_archive.stdout
    assert "passed: yes" in (wish / "plans" / "WISH.read.md").read_text("utf-8")


@pytest.mark.parametrize("path", ["check-clash", "behind-merge"])
def test_8_merge_stops_when_retry_close_returns_failure(env, path):
    item, where = _ready(env)
    branch = f"fix/{item}"
    # Generate invalid input from plain source; no binary fixture is stored here.
    binary = where / "tests" / "invalid.dat"
    binary.parent.mkdir(exist_ok=True)
    binary.write_bytes(bytes([0]))
    env.repo.git("add", "tests/invalid.dat", cwd=where)
    env.repo.git("commit", "-q", "-m", "Add an invalid test input", cwd=where)
    env.repo.git("push", "-q", "origin", branch, cwd=where)
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    ready = env.repo.path / ".git" / "forge" / "ready" / f"{item}.json"
    receipt = json.loads(ready.read_text("utf-8"))
    receipt["commit"] = head
    ready.write_text(json.dumps(receipt), encoding="utf-8")
    env.gh.respond("pr", "view", branch, stdout=json.dumps({
        "number": 7, "state": "OPEN", "baseRefName": "main", "headRefOid": head,
        "headRefName": branch, "title": "Tidy readme", "isDraft": False, "body": ""}))
    if path == "check-clash":
        env.checks([run("tests", "in_progress"), run("forge-pr-check")])
        env.gh.respond("pr", "view", branch, "--json", "mergeable,headRefOid,number,headRefName",
                       stdout=json.dumps({"mergeable": "CONFLICTING", "headRefOid": head,
                                          "number": 7, "headRefName": branch}))
    else:
        env.checks(GREEN)
        remote = env.repo.git("remote", "get-url", "origin")
        stub = GH_STUB.format(python=sys.executable)
        code = (
            "import json, pathlib, subprocess, sys\n"
            "here = pathlib.Path(__file__).resolve().parent\n"
            "if sys.argv[1:3] == ['pr', 'merge']:\n"
            "    with (here / 'gh-calls.jsonl').open('a', encoding='utf-8') as calls:\n"
            "        calls.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "    checkout = here / 'other-merge'\n"
            "    if not checkout.exists():\n"
            f"        subprocess.run(['git', 'clone', '-q', {remote!r}, str(checkout)], check=True)\n"
            "        subprocess.run(['git', 'commit', '--allow-empty', '-q', '-m', 'Main moved'], cwd=checkout, check=True)\n"
            "        subprocess.run(['git', 'push', '-q', 'origin', 'main'], cwd=checkout, check=True)\n"
            "    sys.stderr.write('Pull request branch is not up to date with the base branch.\\n')\n"
            "    sys.exit(1)\n"
        )
        _install(env.repo.bin, "gh", "#!" + sys.executable + "\n" + code + stub.split("\n", 1)[1])
        env.gh.respond("pr", "view", branch, "--json", "mergeable,headRefOid,number,headRefName",
                       stdout=json.dumps({"mergeable": "MERGEABLE", "headRefOid": head,
                                          "number": 7, "headRefName": branch}))
        env.gh.respond("pr", "view", "7", "--json", "state", "--jq", ".state", stdout="OPEN\n")
        env.gh.respond("pr", "view", "7", "--json", "mergeStateStatus,headRefOid",
                       stdout=json.dumps({"mergeStateStatus": "BEHIND", "headRefOid": head}))

    result = env.repo.forge("merge", item)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "is binary; replace it with plain text files" in result.stderr
    if path == "check-clash":
        assert result.stdout.count("GitHub reports a clash. Forge will run close again, then retry the merge.") == 1
        assert "conflicts with the default branch" not in result.stderr
    else:
        assert len(env.gh_calls("pr", "merge")) == 1
        assert "Forge will merge it into this branch" not in result.stdout
