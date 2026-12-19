STORY = "FORGE-QUEUE-1"
# forge land --all: one run closes and merges every change in close, oldest first, several at
# once, on a repo made by forge init. Only gh, Autoreview, the worker and nothing else are stubs;
# changes are real fixes.

import json
import os
import re
import subprocess
import sys
import time
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import GH_STUB, ROOT, _install, idle_land_children, machine_cores
from test_close import CLEAN, GREEN, blocked, env, finding, run  # noqa: F401
from test_conflicting_pull_requests_stop_check_waits import _publish_default
from test_setup import _fresh_client
from test_story import worktree

# In front of the stub gh: one pull request per branch, a squash merge done in the bare remote as
# GitHub would, and every other call answered by the stub's queued responses.
GH = '''#!PYTHON
import json, pathlib, subprocess, sys, tempfile, time, zlib
from json_log import append_json, write_snapshot
here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
remote = REMOTE


def answer(out, code=0):
    append_json(here / "gh-calls.jsonl", args)
    append_json(here / "gh-timed.jsonl", {"args": args, "at": time.time()})
    sys.stdout.write(out)
    sys.exit(code)


if args[:2] == ["api", "rate_limit"]:
    answer(json.dumps({"resources": {name: {"remaining": 100000, "limit": 100000,
                                            "reset": int(time.time()) + 3600}
                                     for name in ("core", "graphql")}}))


def heads():
    listed = subprocess.run(["git", "ls-remote", "--heads", remote], capture_output=True,
                            text=True).stdout.split()
    return dict(zip(listed[1::2], listed[0::2]))


def pr(key):
    for path in here.glob("pr-*.json"):
        found = json.loads(path.read_text("utf-8"))
        if key in (found["headRefName"], str(found["number"])):
            merged = here / ("merged-%d" % found["number"])
            if merged.exists():
                return {**found, "state": "MERGED", "headRefOid": merged.read_text()}
            refs = heads()
            head = refs.get("refs/heads/" + found["headRefName"], "")
            clean = not subprocess.run(["git", "merge-tree", "--write-tree", refs["refs/heads/main"], head],
                                       cwd=remote, capture_output=True).returncode
            return {**found, "state": "OPEN", "headRefOid": head,
                    "mergeable": "MERGEABLE" if clean else "CONFLICTING",
                    "mergeStateStatus": "CLEAN" if clean else "DIRTY"}
    return None


def save(found, **change):
    found = {**found, **change}
    write_snapshot(here / ("pr-%d.json" % found["number"]), json.dumps(found))


def checks_file(key):
    return here / ("checks-" + key.replace("/", "-") + ".txt")


def field(name):
    for index, value in enumerate(args[:-1]):
        if value in ("-f", "-F") and args[index + 1].startswith(name + "="):
            return args[index + 1].split("=", 1)[1]
    return None


if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:  # a commit's own checks, if set
    if any(here.glob("checks-*.txt")):
        sha = args[-1].split("/commits/")[1].split("/")[0]
        own = checks_file(sha)
        if own.exists():
            answer(own.read_text())
        for ref, head in heads().items():
            own = checks_file(ref.removeprefix("refs/heads/"))
            if head == sha and own.exists():
                answer(own.read_text())
if args[:2] == ["api", "graphql"]:
    query = field("query") or ""
    if "enqueuePullRequest" in query:
        number = (field("id") or "").removeprefix("PR_")
        head = field("head")
        found = pr(number)
        if (not (here / "merge-queue-enabled").exists() or not found
                or found["state"] != "OPEN" or found["headRefOid"] != head):
            answer(json.dumps({"errors": [{"message": "The queued pull request head changed."}]}), 1)
        entry = {"id": "QUEUE_ENTRY_%s" % number, "head": head}
        (here / ("queue-%s.json" % number)).write_text(json.dumps(entry))
        append_json(here / "queue-admissions.jsonl", {"number": number, "head": head})
        answer(json.dumps({"data": {"enqueuePullRequest": {"mergeQueueEntry": {"id": entry["id"]}}}}))
    if "mergeQueue" in query and "pullRequest(number:" in query:
        number = field("number")
        found = pr(number)
        if not found:
            answer(json.dumps({"errors": [{"message": "Pull request not found."}]}), 1)
        queue_path = here / ("queue-%s.json" % number)
        entry = json.loads(queue_path.read_text()) if queue_path.exists() and found["state"] == "OPEN" else None
        if entry and entry["head"] != found["headRefOid"]:
            entry = None
        removed_path = here / ("queue-removal-%s.json" % number)
        removed = json.loads(removed_path.read_text()) if removed_path.exists() else []
        answer(json.dumps({"data": {"repository": {
            "mergeQueue": {"id": "QUEUE"} if (here / "merge-queue-enabled").exists() else None,
            "pullRequest": {"id": "PR_%s" % number, "state": found["state"],
                            "headRefOid": found["headRefOid"], "url": found["url"],
                            "body": found.get("body", ""),
                            "mergeQueueEntry": entry,
                            "timelineItems": {"nodes": removed}}}}}))
    # The board's open pull requests.
    nodes = []
    for path in sorted(here.glob("pr-*.json")):
        found = pr(json.loads(path.read_text("utf-8"))["headRefName"])
        if found["state"] != "OPEN":
            continue
        own = checks_file(found["headRefOid"])
        if not own.exists():
            own = checks_file(found["headRefName"])
        rows = ([json.loads(line) for line in own.read_text().splitlines()] if own.exists() else
                [{"name": name, "status": "completed", "conclusion": "success"} for name in ("tests", "forge-pr-check")])
        contexts = [{"__typename": "CheckRun", "name": row["name"], "status": row["status"].upper(),
                     "conclusion": (row["conclusion"] or "").upper() or None} for row in rows]
        nodes.append({**found, "commits": {"nodes": [{"commit": {"oid": found["headRefOid"], "statusCheckRollup": {
            "contexts": {"pageInfo": {"hasNextPage": False}, "nodes": contexts}}}}]}})
    answer(json.dumps({"data": {"repository": {"pullRequests": {"nodes": nodes}}}}))
if args[:2] == ["run", "rerun"]:  # the re-run's second attempt; a healed run's checks turn green
    (here / ("rerun-" + args[2])).touch()
    heal = here / ("heal-" + args[2])
    if heal.exists():
        (here / heal.read_text()).unlink()
    answer("")
if args[:2] == ["run", "view"] and "attempt" in args:
    answer(json.dumps({"attempt": 2 if (here / ("rerun-" + args[2])).exists() else 1}))
if args[:2] == ["pr", "create"]:
    branch = args[args.index("--head") + 1]
    named = branch  # a test can make a train's raw number the one of another branch: the file names it
    if branch.startswith("forge-merge-train/") and (here / "train-crc-of").exists():
        named = (here / "train-crc-of").read_text()
    number = zlib.crc32(named.encode()) % 9000 + 100 + 10000 * branch.startswith("forge-merge-train/")
    url = "https://github.com/acme/shop/pull/%d" % number
    save({"number": number, "headRefName": branch, "baseRefName": "main", "title": "Change " + branch,
          "isDraft": "--draft" in args, "body": "", "url": url})
    answer(url + "\\n")
if args[:2] == ["pr", "edit"]:
    found = pr(args[2])
    if found is None:
        answer("no pull requests found", 1)
    body = pathlib.Path(args[args.index("--body-file") + 1]).read_text("utf-8")
    save({key: found[key] for key in ("number", "headRefName", "baseRefName", "title", "url")},
         body=body, isDraft=found.get("isDraft", False))
    answer("")
if args[:2] == ["pr", "ready"]:
    found = pr(args[2])
    save({key: found[key] for key in ("number", "headRefName", "baseRefName", "title", "body", "url")},
         isDraft="--undo" in args)
    answer("")
if args[:2] == ["pr", "list"] and "--head" in args:
    found = pr(args[args.index("--head") + 1])
    answer(json.dumps([found] if found else []))
if args[:2] == ["pr", "view"]:
    found = pr(args[2])
    if found is None:
        answer("no pull requests found", 1)
    answer(found["state"] + "\\n" if "--jq" in args else json.dumps(found))
if args[:2] == ["pr", "merge"]:
    head = args[args.index("--match-head-commit") + 1]
    found = pr(args[2])
    if found is None or found["state"] == "MERGED" or found["headRefOid"] != head:
        answer("", 1)
    body = sys.stdin.read()
    for attempt in range(5):  # two merges at once: the later push retries on the newer main
        checkout = tempfile.mkdtemp(dir=here)
        subprocess.run(["git", "clone", "-q", remote, checkout], check=True)
        commit = ["commit", "-q", "-m", args[args.index("--subject") + 1]]
        if body:
            commit.extend(("-m", body))
        for step in (["fetch", "-q", "origin", found["headRefName"]],
                     ["merge", "-q", "--squash", "FETCH_HEAD"], commit):
            if subprocess.run(["git", *step], cwd=checkout, capture_output=True).returncode:
                answer("Pull request is not mergeable: the merge commit cannot be cleanly created.", 1)
        if not subprocess.run(["git", "push", "-q", "origin", "main"], cwd=checkout,
                              capture_output=True).returncode:
            break
    (here / ("merged-%d" % found["number"])).write_text(head)
    answer("")
'''

# Each fix's review answers come from its own queue, picked by the fix's name in the prompt, so
# concurrent closes don't share one.
OWN_REVIEWS = '''args = sys.argv[1:]
_said = " ".join(args) + " ".join(Path(path).read_text("utf-8")
                                  for flag, path in zip(args, args[1:]) if flag == "--prompt-file")
for _own in Path(os.environ["AUTOREVIEW_STUB"]).parent.glob("reviews-fix-*.json"):
    if "Why: Change " + _own.stem[len("reviews-fix-"):] + "\\n" in _said:
        os.environ["AUTOREVIEW_STUB"] = str(_own)
        with open(_own.with_name("review-starts.jsonl"), "a") as _log:  # when this fix's close got here
            import time
            _log.write(json.dumps({"fix": _own.stem[len("reviews-fix-"):], "at": time.time()}) + "\\n")
        _wait = _own.with_name("wait-" + _own.stem[len("reviews-fix-"):])  # until the file it names exists
        for _ in range(600 if _wait.exists() else 0):
            if Path(_wait.read_text()).exists():
                break
            time.sleep(0.1)
'''
SHARED = "".join(f"line {n}\n" for n in range(1, 8))


@pytest.fixture(params=["new"])
def client(env):
    repo = env.repo
    idle_land_children(repo)
    config = (repo.path / "forge.toml").read_text("utf-8") + 'merge = "agent"\n'
    path, made = _fresh_client(repo, env.gh, env.tmp)
    assert made.returncode == 0, made.stderr
    repo.path = path
    repo.git("switch", "-qc", "fix/upgrade-client")
    repo.write(".factory/fixes/upgrade-client.json", json.dumps({
        "kind": "fix", "branch": "fix/upgrade-client", "status": "working",
        "why": "Refresh client guidance", "done_when": "Guidance uses this release"}))
    repo.write("shared.py", SHARED)
    env.commit(repo.path, "forge.toml", config)
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stderr
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Refresh client guidance", "--allow-empty")
    remote = Path(repo.git("remote", "get-url", "origin")).as_posix()
    _publish_default(repo, remote)
    repo.git("switch", "main")
    repo.git("merge", "--ff-only", "fix/upgrade-client")
    _install(repo.bin, "gh", GH.replace("PYTHON", sys.executable).replace("REMOTE", repr(remote))
             + GH_STUB.format(python=sys.executable).split("\n", 1)[1])
    _install(repo.bin, "claude", (ROOT / "tests/stubs/claude").read_text("utf-8"))
    stub = Path(os.environ["AUTOREVIEW"])
    stub.write_text(stub.read_text("utf-8").replace("args = sys.argv[1:]\n", OWN_REVIEWS, 1), "utf-8")
    env.checks(GREEN)
    return env


def _fix(env, monkeypatch, slug: str, day: int, files: dict[str, str], status: str = "reviewing",
         message: str = "Worker round", answer: dict = CLEAN, parent: str | None = None, **state) -> Path:
    """forge fix start on a given day (its start commit dates the change), then the worker's
    commit, with the status a close part-way through leaves."""
    with monkeypatch.context() as dated:
        dated.setenv("GIT_COMMITTER_DATE", f"2026-01-{day:02d}T12:00:00")
        args = ["fix", "start", f"Change {slug}", "--done", f"{slug} is changed", "--slug", slug]
        if parent:
            args.extend(("--parent", parent))
        started = env.repo.forge(*args)
    assert started.returncode == 0, started.stdout + started.stderr
    where = worktree(env.repo, f"fix/{slug}")
    (env.tmp / f"reviews-fix-{slug}.json").write_text(json.dumps([answer]), "utf-8")
    for path, text in files.items():
        (where / path).write_text(text, encoding="utf-8")
    if state.get("review"):
        # Saved reviews name their real reviewed commit, as close's history reader requires.
        state["review"].setdefault("commit", env.repo.git("rev-parse", "HEAD", cwd=where))
    record = where / ".factory" / "fixes" / f"{slug}.json"
    record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "status": status, **state}),
                      encoding="utf-8")
    env.repo.git("add", "-A", cwd=where)
    env.repo.git("commit", "-q", "-m", message, cwd=where)
    return where


def _settings(env, **values: str | int) -> None:
    """The default branch's forge.toml with these settings, published as the fixture publishes it."""
    repo = env.repo
    repo.git("switch", "fix/upgrade-client")
    kept = [line for line in (repo.path / "forge.toml").read_text("utf-8").splitlines()
            if line.partition("=")[0].strip() not in values]
    env.commit(repo.path, "forge.toml", "\n".join(kept + [f"{key} = {json.dumps(value)}"
                                                         for key, value in values.items()]) + "\n")
    _publish_default(repo, Path(repo.git("remote", "get-url", "origin")).as_posix())
    repo.git("switch", "main")
    repo.git("merge", "--ff-only", "fix/upgrade-client")


def _edit(line: int, text: str) -> str:
    lines = SHARED.splitlines(keepends=True)
    lines[line - 1] = text + "\n"
    return "".join(lines)


def _all(env, cwd: Path | None = None):
    return env.repo.forge("land", "--all", cwd=cwd)


def _places(env) -> int:
    return json.loads(env.repo.forge("lanes", "--json").stdout)["agents"]["size"]


def _in_close(env, *slugs: str) -> dict[str, tuple[float, float]]:
    """When each fix was in close: from its review's start, which only its own close reaches, to
    GitHub's merge of it, from the times the stub Autoreview and stub gh recorded."""
    started = {row["fix"]: row["at"] for row in map(json.loads, (env.tmp / "review-starts.jsonl")
                                                    .read_text("utf-8").splitlines())}
    timed = [json.loads(line) for line in (env.repo.bin / "gh-timed.jsonl").read_text("utf-8").splitlines()]
    return {slug: (started[slug], next(call["at"] for call in timed
                                       if call["args"][:3] == ["pr", "merge", _number(f"fix/{slug}")]))
            for slug in slugs}


def _red(env, slug: str, status: str = "completed", conclusion: str | None = "failure",
         *, head: str | None = None) -> None:
    """This fix's own checks on GitHub, optionally limited to one pushed commit."""
    key = head or f"fix-{slug}"
    (env.repo.bin / f"checks-{key}.txt").write_text("".join(json.dumps(row) + "\n" for row in (
        run("tests", conclusion, status), run("forge-pr-check"))), "utf-8")


def _reviews(env, slug: str) -> int:
    log = env.tmp / f"reviews-fix-{slug}.calls.jsonl"
    return len(log.read_text("utf-8").splitlines()) if log.exists() else 0


def _number(branch: str) -> str:
    """The stub's pull request number. A merge train's number is never one of a fix's: two files of one
    number would take a change's pull request away when the train closes its own."""
    return str(zlib.crc32(branch.encode()) % 9000 + 100 + 10000 * branch.startswith("forge-merge-train/"))


def _first(env, *prefix: str, contains: str = "") -> int:
    calls = env.gh.calls()
    return next(n for n, call in enumerate(calls) if call[:len(prefix)] == list(prefix)
                and (not contains or contains in call))


def _queue_admissions(env) -> list[dict]:
    path = env.repo.bin / "queue-admissions.jsonl"
    return list(map(json.loads, path.read_text("utf-8").splitlines())) if path.exists() else []


def _confirm_queue_removal(env, number: str, head: str) -> None:
    (env.repo.bin / f"queue-{number}.json").unlink(missing_ok=True)
    (env.repo.bin / f"queue-removal-{number}.json").write_text(json.dumps([{
        "id": f"REMOVED_{number}_{head[:8]}", "reason": "failed_checks"}]), "utf-8")


def _confirm_github_merge(env, number: str, head: str) -> None:
    """Let GitHub merge before Forge handles its result."""
    body = json.loads((env.repo.bin / f"pr-{number}.json").read_text("utf-8"))["body"]
    command = [sys.executable, str(env.repo.bin / "gh"), "pr", "merge", number, "--squash", "--subject",
               "Merged on GitHub", "--body-file", "-", "--match-head-commit", head]
    done = subprocess.run(command, cwd=env.repo.path, input=body, text=True, capture_output=True,
                          env={**os.environ, "PATH": str(env.repo.bin) + os.pathsep + os.environ["PATH"]})
    assert done.returncode == 0, done.stdout + done.stderr


def test_1_one_run_starts_changes_oldest_first_and_merges_each(client, monkeypatch):
    env = client
    machine_cores(env.repo, 4)  # two agent places for three changes
    for args in ((), ("cherry", "--all")):
        neither = env.repo.forge("land", *args)
        assert neither.returncode == 1
        assert neither.stderr.endswith("Give one change or --all, not both and not neither.\n"
                                       "Next: forge land <item>, or forge land --all\n")
    # Named against their age, so only the start date can order them.
    cherry = _fix(env, monkeypatch, "cherry", 1, {"cherry.py": "print('cherry')\n"})
    _fix(env, monkeypatch, "banana", 2, {"banana.py": "print('banana')\n"})
    _fix(env, monkeypatch, "apple", 3, {"apple.py": "print('apple')\n"})
    started = _fix(env, monkeypatch, "draft", 4, {"draft.py": "x = 1\n"}, status="started")
    untouched = env.repo.git("rev-parse", "HEAD", cwd=started)
    gone = _fix(env, monkeypatch, "gone", 6, {"gone.py": "x = 1\n"})  # its pull request merged already
    number = int(_number("fix/gone"))
    (env.repo.bin / f"pr-{number}.json").write_text(json.dumps({
        "number": number, "headRefName": "fix/gone", "baseRefName": "main", "title": "Gone", "isDraft": False,
        "body": "", "url": f"https://github.com/acme/shop/pull/{number}"}), "utf-8")
    (env.repo.bin / f"merged-{number}").write_text(env.repo.git("rev-parse", "HEAD", cwd=gone), "utf-8")
    # A real close of a fifth fix, waiting for its still-running CI while the run starts.
    busy = _fix(env, monkeypatch, "busy", 5, {"busy.py": "x = 1\n"})
    _red(env, "busy", "in_progress", None)
    forge = [sys.executable, str(env.repo.bin / "forge")]
    waiting = subprocess.Popen([*forge, "close", "busy"], cwd=busy, env={**os.environ, "FORGE_CHECKS_WAIT": "600"},
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(600):
            if ["pr", "view", "fix/busy", "--json", "mergeable,headRefOid,number,headRefName"] in env.gh.calls():
                break
            time.sleep(0.2)
        # The draft stays in place: a Windows process can hold its starting folder open.
        # Two runs started at the same moment: one works, the other refuses.
        runs = [subprocess.Popen([*forge, "land", "--all"], cwd=where, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, encoding="utf-8") for where in (started, env.repo.path)]
        (out, err), (other, refused) = (run.communicate(timeout=600) for run in runs)
    finally:
        waiting.kill()
        waiting.wait()
    if runs[0].returncode == 1:
        (out, err), (other, refused) = (other, refused), (out, err)
        runs.reverse()
    assert runs[0].returncode == 0, out + err
    assert runs[1].returncode == 1, out + err + refused
    assert refused.endswith("A land run already works in this repo.\n"
                            "Next: wait for it to end, then forge land --all\n")
    assert not other, out + err + refused
    lines = out.splitlines()
    assert [line for line in lines if line.startswith("Starting ")] == [
        "Starting cherry.", "Starting banana.", "Starting apple."], out + err + refused
    # Each change enters close, by its own Closing line, before the next one starts.
    entries = [lines.index(f"{slug}: Closing {slug}.") for slug in ("cherry", "banana", "apple")]
    starts = [lines.index(f"Starting {slug}.") for slug in ("cherry", "banana", "apple")]
    assert starts[0] < entries[0] < starts[1] < entries[1] < starts[2] < entries[2], out
    places = _places(env)
    assert places == 2
    spans = _in_close(env, "cherry", "banana", "apple")
    # The two oldest start together, so both are in close before either merges; the newest enters
    # only once one of them has merged and freed its place.
    first_merge = min(spans["cherry"][1], spans["banana"][1])
    assert max(spans["cherry"][0], spans["banana"][0]) < first_merge < spans["apple"][0], spans
    assert sorted(spans, key=lambda slug: spans[slug][0])[-1] == "apple", spans
    assert "Left out gone: its pull request already merged." in lines, out + err + refused
    assert "Left out draft: its builder is not done yet." in lines, out + err + refused
    assert "Left out busy: another command works on it." in lines, out + err + refused
    assert "Starting busy." not in lines and "Starting draft." not in lines, out + err + refused
    assert env.repo.git("rev-parse", "HEAD", cwd=started) == untouched, out + err + refused
    assert len(env.gh_calls("pr", "merge")) == 3, out + err + refused
    assert not cherry.exists(), out + err + refused
    assert re.fullmatch(r"Merged \(3\): .+ · Ready to merge \(0\): none · Needs you \(0\): none"
                        r" · Left out \(3\): busy, draft, gone", lines[-1]), out + err + refused
    # The close waiting for CI was killed: the next run takes its change again.
    (env.repo.bin / "checks-fix-busy.txt").unlink()
    again = _all(env)
    assert again.returncode == 0, again.stdout + again.stderr
    assert "Starting busy." in again.stdout.splitlines() and "busy merged." in again.stdout.splitlines(), again.stdout


@pytest.mark.parametrize("older", ["merges", "stops"])
def test_2_a_change_sharing_a_file_waits_for_the_older_one(client, monkeypatch, older):
    env = client
    machine_cores(env.repo, 4)  # two agent places, as on CI: fewer places than changes
    answer = CLEAN if older == "merges" else blocked(finding("P0", "Saving drops line one", "shared.py"))
    aa = _fix(env, monkeypatch, "aa", 1, {"shared.py": _edit(1, "first")}, answer=answer,
              message="Worker round\n\nSpotted: bug shared.py:4 line four repeats itself")
    if older == "stops":
        first = env.close("aa")
        assert "The review left serious findings open" in first.stderr, first.stdout + first.stderr
        env.commit(aa, "shared.py", _edit(1, "first repair"))
        (env.tmp / "reviews-fix-aa.json").write_text(json.dumps([answer]), encoding="utf-8")
    _fix(env, monkeypatch, "bb", 2, {"shared.py": _edit(7, "last")})
    _fix(env, monkeypatch, "cc", 3, {"other.py": "x = 1\n"},
         message="Worker round\n\nSpotted: simplify shared.py:2 line two could go")
    if older == "merges":
        _fix(env, monkeypatch, "dd", 4, {"shared.py": _edit(4, "middle")}, status="working")
        closed = env.repo.forge("close", "dd")
        assert closed.returncode == 0, closed.stdout + closed.stderr
    else:  # closed ready earlier, then its check failed: no longer ready, so it waits too
        _fix(env, monkeypatch, "ee", 4, {"shared.py": _edit(4, "middle")}, status="working")
        closed = env.repo.forge("close", "ee")
        assert closed.returncode == 0, closed.stdout + closed.stderr
        _red(env, "ee")
    done = _all(env)
    lines = done.stdout.splitlines()
    assert "bb waits for aa: both change shared.py." in lines, done.stdout
    assert not any(line.startswith(("cc waits", "dd waits")) for line in lines), done.stdout
    assert _reviews(env, "bb") == 1, done.stdout
    end = "aa merged." if older == "merges" else next(
        line for line in lines if line.startswith("aa stopped: Review round 2 of aa reached the round limit with open findings, so Forge stopped."))
    assert end in lines and lines.index(end) < lines.index("Starting bb."), done.stdout
    if older == "merges":
        assert done.returncode == 0, done.stdout + done.stderr
        assert _first(env, "pr", "merge", _number("fix/aa")) < _first(env, "pr", "create", contains="fix/bb")
        if _places(env) >= 2:
            assert lines.index("Starting cc.") < lines.index("aa merged.")
        assert re.fullmatch(r"Merged \(4\): .+ · Ready to merge \(0\): none · Needs you \(0\): none", lines[-1])
    else:
        assert done.returncode == 1, done.stdout
        assert "bb merged." in lines, done.stdout
        assert "ee waits for aa: both change shared.py." in lines, done.stdout
        summary = next(n for n, line in enumerate(lines) if line.startswith("Merged ("))
        assert re.fullmatch(r"Merged \(2\): .+ · Ready to merge \(0\): none · Needs you \(2\): aa, ee",
                            lines[summary]), done.stdout
        tail = "\n".join(lines[summary + 1:])
        assert tail.startswith("- aa: Review round 2 of aa reached the round limit with open findings, so Forge stopped.")
        assert "Saving drops line one" in tail and "One more round, split or accept?" in tail
        assert ('  Next: forge close aa --resolve <more|split|accept> --reason '
                '"<human\'s choice>", then forge land aa') in tail


@pytest.mark.platform
@pytest.mark.timeout(600 if sys.platform == "win32" else 150)
def test_3_a_failed_check_naming_none_of_the_files_runs_again_once(client, monkeypatch):
    env = client
    # CI runs the configured test command; an infrastructure-only failure can be retried there.
    _settings(env, test_place="ci", test=f"{sys.executable} -c \"print(1)\"",
              fast_test=f"{sys.executable} -c pass")
    for day, (slug, run_id) in enumerate((("flaky", "5"), ("broken", "6")), 1):
        _fix(env, monkeypatch, slug, day, {f"{slug}.py": "x = 1\n"})
        _red(env, slug)
        env.gh.respond("pr", "checks", f"fix/{slug}", exit=1, stdout=json.dumps([{
            "name": "tests", "bucket": "fail", "link": f"https://github.com/acme/shop/actions/runs/{run_id}/job/9{run_id}"}]))
        env.gh.respond("run", "view", "--job", f"9{run_id}", stdout="ConnectionResetError: the runner lost its network\n")
    (env.repo.bin / "heal-5").write_text("checks-fix-flaky.txt", "utf-8")  # only flaky's re-run passes
    # The GitHub fixture reports both outcomes immediately, so the queue need not wait for fresh checks.
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0")
    done = _all(env)
    assert done.returncode == 1, done.stdout + done.stderr
    lines = done.stdout.splitlines()
    for slug in ("flaky", "broken"):
        assert (f"{slug}: Re-running tests once: its failure names none of this change's files and "
                "CI runs this repo's tests.") in lines, done.stdout
    assert sorted(env.gh_calls("run", "rerun")) == [["run", "rerun", "5", "--failed"], ["run", "rerun", "6", "--failed"]]
    assert "flaky merged." in lines, done.stdout
    assert not env.gh_calls("pr", "merge", _number("fix/broken"))
    summary = next(n for n, line in enumerate(lines) if line.startswith("Merged ("))
    # A second runner interruption leaves the item waiting for fresh checks.
    assert "Fix round " not in done.stdout
    assert lines[summary:] == ["Merged (1): flaky · Ready to merge (0): none · Needs you (0): none · Waiting (1): broken",
                               "- broken: Evidence is pending: fresh GitHub checks for this revision are missing.",
                               "  Next: forge land broken"], done.stdout


def test_4_a_change_that_needs_you_stops_alone(client, monkeypatch):
    env = client
    answer = blocked(finding("P0", "Saving drops the basket", "stuck.py"))
    stuck = _fix(env, monkeypatch, "stuck", 1, {"stuck.py": "x = 1\n"}, answer=answer)
    first = env.close("stuck")
    assert "The review left serious findings open" in first.stderr, first.stdout + first.stderr
    env.commit(stuck, "stuck.py", "x = 2\n")
    (env.tmp / "reviews-fix-stuck.json").write_text(json.dumps([answer]), encoding="utf-8")
    _fix(env, monkeypatch, "clean", 2, {"clean.py": "x = 1\n"})
    held = _fix(env, monkeypatch, "loop", 3, {"loop.py": "x = 1\n"}, status="hotspot",
                stop={"file": "loop.py", "round": 4, "at": datetime.now(timezone.utc).isoformat()},
                review={"findings": [{**finding("P1", "Saving loses the name", "loop.py"), "body": "Gain 4, Work 1, Harm 2\nSaving loses the name."}], "dismissals": []})
    # Both a stuck worker and an older release's overdue stop still need an owner choice.
    _fix(env, monkeypatch, "worn", 4, {"worn.py": "x = 1\n"}, status="hotspot",
         stop={"question": "Worn keeps failing the same test. Switch, same, narrow or split?", "tool": "claude"})
    late = _fix(env, monkeypatch, "late", 5, {"late.py": "x = 1\n"}, status="hotspot",
                stop={"file": "late.py", "round": 4,
                      "at": (datetime.now(timezone.utc) - timedelta(minutes=31)).isoformat()},
                review={"findings": [{"title": "Saving drops the date", "priority": "P1", "file": "late.py",
                                      "line": 1, "body": "Gain 3, Work 2, Harm 1\nThe date is lost."}],
                        "dismissals": []})
    # A required check GitHub skipped fails close's check gate: forge land is its repair step.
    _fix(env, monkeypatch, "skip", 6, {"skip.py": "x = 1\n"})
    _red(env, "skip", conclusion="skipped")
    record = held / ".factory" / "fixes" / "loop.json"
    before = record.read_bytes(), env.repo.git("rev-parse", "HEAD", cwd=held)
    done = _all(env)
    assert done.returncode == 1, done.stdout + done.stderr
    lines = done.stdout.splitlines()
    assert "clean merged." in lines, done.stdout
    assert "Starting loop." not in lines
    # The obsolete timeout setting never answers even an older low-Harm stop.
    assert "default choice" not in done.stdout
    assert "late merged." not in lines and late.exists(), done.stdout
    summary = next(n for n, line in enumerate(lines) if line.startswith("Merged ("))
    assert lines[summary] == ("Merged (1): clean · Ready to merge (0): none · "
                              "Needs you (5): stuck, loop, worn, late, skip"), done.stdout
    tail = "\n".join(lines[summary + 1:])
    assert tail.startswith("- stuck: Review round 2 of stuck reached the round limit with open findings, so Forge stopped.")
    assert "Saving drops the basket" in tail
    assert ('  Next: forge close stuck --resolve <more|split|accept> --reason '
            '"<human\'s choice>", then forge land stuck\n- loop: Review round ') in tail
    assert "Saving loses the name" in tail and "One more round, split or accept?" in tail
    assert '  Next: forge close loop --resolve <more|split|accept> --reason "<human\'s choice>"\n- worn: ' in tail
    assert ("Ask the human:\nWorn keeps failing the same test. Switch, same, narrow or split?\n"
            "In Codex Default chat, ask the owner to reply with `resolve worn <switch|same|narrow|split>` "
            "(or `resolve worn switch <claude|codex|antigravity>` for another builder); "
            'in Codex Plan Mode, use request_user_input (id "resolve_worn", '
            'prompt "How should Forge handle this stuck item?", '
            'options: "Switch to Codex", "Keep Claude for one more round", "Narrow", "Split").\n'
            '  Next: forge close worn --resolve <switch|same|narrow|split> --reason "<human\'s choice>"\n'
            "- late: ") in tail, done.stdout
    assert 'forge close late --resolve <more|split|accept>' in tail
    assert tail.endswith("- skip: Checks failed on the pull request: tests.\n"
                         "  Next: forge land skip"), done.stdout
    assert not (env.repo.bin / "claude-calls.jsonl").exists()
    assert not env.gh_calls("pr", "merge", _number("fix/stuck"))
    assert (record.read_bytes(), env.repo.git("rev-parse", "HEAD", cwd=held)) == before


def test_5_a_human_merge_run_closes_all_and_lists_them_oldest_first(client, monkeypatch):
    env = client
    machine_cores(env.repo, 4)  # two agent places
    _settings(env, merge="human")
    _fix(env, monkeypatch, "aa", 1, {"shared.py": _edit(1, "first")})
    _fix(env, monkeypatch, "bb", 2, {"shared.py": _edit(7, "last")})
    # The older review goes on only once the newer change is ready: both are in close at once,
    # and the newer one ends first.
    common = Path(env.repo.git("rev-parse", "--path-format=absolute", "--git-common-dir"))
    (env.tmp / "wait-aa").write_text(str(common / "forge" / "ready" / "bb.json"), "utf-8")
    done = _all(env)
    assert done.returncode == 0, done.stdout + done.stderr
    lines = done.stdout.splitlines()
    assert not any(" waits for " in line for line in lines), done.stdout
    ready = [line.split(": ", 1)[0] for line in lines if " is ready; a human merges its pull request: " in line]
    assert ready == ["bb", "aa"], done.stdout  # the newer one ends first, so the list is sorted
    assert not env.gh_calls("pr", "merge")
    url = "https://github.com/acme/shop/pull/{}".format
    assert lines[-1] == (f"Merged (0): none · Ready to merge (2): aa {url(_number('fix/aa'))}, "
                         f"bb {url(_number('fix/bb'))} · Needs you (0): none"), done.stdout


@pytest.mark.parametrize(("command", "target"), [
    pytest.param("merge", "queued", id="merge"),
    pytest.param("land", "queued", id="land_named"),
    pytest.param("land", "--all", id="land_all"),
])
def test_6_github_queue_lifecycle(client, monkeypatch, command, target):
    """GitHub owns queued checks; retries leave active or rejected heads open until a merge confirms."""
    env = client
    where = _fix(env, monkeypatch, "queued", 1, {"queued.py": "value = 'first'\n"})
    closed = env.close("queued")
    assert closed.returncode == 0, closed.stdout + closed.stderr
    number = _number("fix/queued")
    first_head = env.repo.git("rev-parse", "HEAD", cwd=where)
    (env.repo.bin / "merge-queue-enabled").touch()
    (env.repo.bin / "checks-fix-queued.txt").write_text(
        "".join(json.dumps(row) + "\n" for row in GREEN), "utf-8")

    admitted = env.repo.forge(command, target)
    queued_line = f"queued is queued on GitHub: https://github.com/acme/shop/pull/{number}"
    assert admitted.returncode == 0, admitted.stdout + admitted.stderr
    assert queued_line in admitted.stdout, admitted.stdout + admitted.stderr
    assert _queue_admissions(env) == [{"number": number, "head": first_head}]
    assert where.exists(), admitted.stdout + admitted.stderr
    assert not env.gh_calls("pr", "merge")

    pending = env.repo.forge(command, target)
    assert pending.returncode == 0, pending.stdout + pending.stderr
    assert queued_line in pending.stdout, pending.stdout + pending.stderr
    assert _queue_admissions(env) == [{"number": number, "head": first_head}]
    assert where.exists(), pending.stdout + pending.stderr
    assert not env.gh_calls("pr", "merge")

    _confirm_queue_removal(env, number, first_head)
    stopped = env.repo.forge(command, target)
    stopped_output = stopped.stdout + stopped.stderr
    assert stopped.returncode == 1, stopped.stdout + stopped.stderr
    assert f"GitHub removed the pull request after its queue checks failed: https://github.com/acme/shop/pull/{number}." in stopped_output
    assert "open the pull request timeline, fix the failure, then run forge close queued" in stopped_output
    assert _queue_admissions(env) == [{"number": number, "head": first_head}]
    assert where.exists(), stopped.stdout + stopped.stderr
    assert not env.gh_calls("pr", "merge")

    env.commit(where, "queued.py", "value = 'fixed'\n", "Fix the queued check")
    (env.repo.bin / "checks-fix-queued.txt").write_text(
        "".join(json.dumps(row) + "\n" for row in GREEN), "utf-8")
    corrected = env.close("queued")
    assert corrected.returncode == 0, corrected.stdout + corrected.stderr
    second_head = env.repo.git("rev-parse", "HEAD", cwd=where)
    requeued = env.repo.forge(command, target)
    assert requeued.returncode == 0, requeued.stdout + requeued.stderr
    assert queued_line in requeued.stdout, requeued.stdout + requeued.stderr
    assert _queue_admissions(env) == [{"number": number, "head": first_head},
                                      {"number": number, "head": second_head}]
    assert where.exists(), requeued.stdout + requeued.stderr
    assert not env.gh_calls("pr", "merge")

    _confirm_github_merge(env, number, second_head)
    merged = env.repo.forge(command, target)
    assert merged.returncode == 0, merged.stdout + merged.stderr
    assert not where.exists(), merged.stdout + merged.stderr
    assert env.repo.git("show", "origin/main:queued.py", cwd=env.repo.path) == "value = 'fixed'"
    assert "Forge-merged: queued" in env.repo.git("show", "-s", "--format=%B", "origin/main",
                                                 cwd=env.repo.path)
    assert len(env.gh_calls("pr", "merge")) == 1
    assert len(_queue_admissions(env)) == 2


@pytest.mark.platform
@pytest.mark.parametrize("merger", ["agent", "human"])
def test_7_batches_leave_merged_worktrees_with_local_files_alone(client, monkeypatch, merger):
    """A batch skips a retained worktree after its pull request has been dealt with."""
    env = client
    if merger == "human":
        _settings(env, merge="human")
    where = _fix(env, monkeypatch, "kept", 1, {"kept.py": "value = 1\n"})
    _fix(env, monkeypatch, "draft", 2, {"draft.py": "value = 2\n"}, status="started")
    closed = env.close("kept")
    assert closed.returncode == 0, closed.stdout + closed.stderr
    note = where / "local.txt"
    note.write_text("Keep my work\n", encoding="utf-8")
    # Lock the worktree so it stays on disk after merge (which now saves verified local work).
    env.repo.git("worktree", "lock", str(where))
    if merger == "agent":
        merged = env.repo.forge("merge", "kept")
        assert merged.returncode == 0, merged.stdout + merged.stderr
        assert "Saved local work to " in merged.stdout
    else:
        head = env.repo.git("rev-parse", "HEAD", cwd=where)
        _confirm_github_merge(env, _number("fix/kept"), head)

    for selection in (("--all",), ("kept", "draft")):
        done = env.repo.forge("land", *selection)
        assert done.returncode == 0, done.stdout + done.stderr
        assert "Left out kept: its pull request already merged." in done.stdout.splitlines(), done.stdout
        assert "Starting kept." not in done.stdout.splitlines(), done.stdout
        assert "Merged (0): none" in done.stdout, done.stdout
    assert note.read_text(encoding="utf-8") == "Keep my work\n"


@pytest.mark.parametrize("merger", ["agent", "human"])
def test_8_ready_changes_keep_their_place_in_land_all(client, monkeypatch, merger):
    env = client
    machine_cores(env.repo, 2)
    if merger == "human":
        _settings(env, merge="human")
    _fix(env, monkeypatch, "older", 1, {"older.py": "value = 1\n"})
    for day, slug in enumerate(("first", "second"), 2):
        _fix(env, monkeypatch, slug, day, {f"{slug}.py": "value = 1\n"})
        closed = env.close(slug)
        assert closed.returncode == 0 and f"Ready: {slug} " in closed.stdout, closed.stdout + closed.stderr

    done = _all(env)
    assert done.returncode == 0, done.stdout + done.stderr
    lines = done.stdout.splitlines()
    if merger == "agent":
        assert (lines.index("first merged.") < lines.index("second merged.")
                < lines.index("Starting older.") < lines.index("older merged.")), done.stdout
    else:
        assert [line for line in lines if line.startswith("Starting ")] == [
            "Starting older.", "Starting first.", "Starting second."], done.stdout
        assert "Ready to merge (3)" in done.stdout, done.stdout


def test_9_ready_stacked_fix_does_not_hold_its_unready_base(client, monkeypatch):
    env = client
    base = _fix(env, monkeypatch, "base", 1, {"base.py": "value = 1\n"})
    main = env.repo.path
    try:
        env.repo.path = base
        _fix(env, monkeypatch, "child", 2, {"child.py": "value = 2\n"}, parent="fix/base")
    finally:
        env.repo.path = main
    closed = env.close("child")
    assert closed.returncode == 0 and "Ready: child " in closed.stdout, closed.stdout + closed.stderr

    done = env.repo.forge("land", "--all", timeout=90)
    assert done.returncode == 0, done.stdout + done.stderr
    lines = done.stdout.splitlines()
    assert (lines.index("Starting base.") < lines.index("base merged.")
            < lines.index("Starting child.") < lines.index("child merged.")), done.stdout
