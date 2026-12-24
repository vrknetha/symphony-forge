STORY = "FORGE-LAND-1"
# forge land: one command builds a started task or fix, closes it, runs fix rounds, and merges it
# or hands it to a human. It runs the real forge command against the stub gh, Autoreview and claude.

import json
import re
import sys
from pathlib import Path

import pytest

from conftest import GH_STUB, _install
from test_close import CLEAN, GREEN, STORY_DOC, blocked, env, finding, run  # noqa: F401
from test_codex_worker import _codex_repo, _sent, sdk_data  # noqa: F401
from test_worker import calls

ITEM, BRANCH = "tidy-readme", "fix/tidy-readme"
URL = "https://github.com/acme/shop/pull/7"
RUNS = ["api", "--paginate", "--jq", ".check_runs[]"]
# forge work's own "Building <item> with <worker> ..." line is not one of land's steps.
STEPS = re.compile(r"(Building(?! \S+ with )|Closing|Fix round|Re-running"
                   r"|Merging|Stopped"
                   r"|\S+ is ready; a human)")

# In front of the stub gh: a pull request whose head is the remote branch's, a squash merge done
# in the bare remote as GitHub would, and queued answers (the last repeats) for calls that change.
GH = '''#!{python}
import json, pathlib, subprocess, sys
from json_log import write_snapshot

here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
remote = {remote!r}


def answer(out, code=0):
    with open(here / "gh-calls.jsonl", "a", encoding="utf-8") as log:
        log.write(json.dumps(args) + "\\n")
    sys.stdout.write(out)
    sys.exit(code)


def heads():
    listed = subprocess.run(["git", "ls-remote", "--heads", remote], capture_output=True,
                            text=True, stdin=subprocess.DEVNULL, timeout=60).stdout.split()
    return dict(zip(listed[1::2], listed[0::2]))


merged = here / "github-merged"
if args[:2] == ["pr", "list"] and "--head" in args and merged.exists():
    answer(json.dumps([{{"number": 7, "state": "MERGED", "body": "", "isDraft": False}}]))
if args[:2] == ["pr", "create"] and "--head" in args:
    (here / "pr-head").write_text(args[args.index("--head") + 1], "utf-8")
if args[:2] == ["pr", "view"]:
    all_heads = heads()
    branch = args[2]
    saved = here / "pr-head"
    if branch.isdigit():
        if saved.exists():
            branch = saved.read_text("utf-8").strip()
        else:
            branch = next((ref.removeprefix("refs/heads/") for ref in all_heads
                           if ref.startswith("refs/heads/") and ref != "refs/heads/main"), branch)
    elif "refs/heads/" + branch in all_heads and not saved.exists():
        saved.write_text(branch, "utf-8")
    state = "MERGED" if merged.exists() else "OPEN"
    oid = (merged.read_text() if merged.exists() else "0" * 40 if (here / "head-moved").exists()
           else all_heads.get("refs/heads/" + branch, ""))
    if "--jq" in args:
        answer(state + "\\n")
    answer(json.dumps({{"number": 7, "state": state, "baseRefName": "main", "headRefName": branch,
                       "headRefOid": oid, "title": "Tidy readme", "isDraft": False, "url": {url!r}}}))
if args[:2] == ["pr", "merge"]:
    head = args[args.index("--match-head-commit") + 1]
    branch = next((ref for ref, oid in heads().items() if oid == head), None)
    if branch is None:
        answer("", 1)
    checkout = here / "github-merge"
    subprocess.run(["git", "clone", "-q", remote, str(checkout)], check=True,
                   stdin=subprocess.DEVNULL, timeout=60)
    for step in (["fetch", "-q", "origin", branch], ["merge", "-q", "--squash", "FETCH_HEAD"],
                 ["commit", "-q", "-m", args[args.index("--subject") + 1]],
                 ["push", "-q", "origin", "main"]):
        subprocess.run(["git", *step], cwd=checkout, check=True, capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=60)
    merged.write_text(head)
    answer("")
queues = here / "gh-queues.json"
rules = json.loads(queues.read_text("utf-8")) if queues.exists() else []
for rule in rules:
    if args[:len(rule["args"])] == rule["args"]:
        if len(rule["outs"]) > 1:
            out = rule["outs"].pop(0)
            write_snapshot(queues, json.dumps(rules))
        else:
            out = rule["outs"][0]
        answer(out)
'''

# The SDK stub commits a file as a worker does when its round succeeds.
COMMITS = '''if options.permission_mode != "plan" and not int(os.environ.get("STUB_CLAUDE_EXIT", "0")):
    import subprocess
    done = len(list(Path.cwd().glob("work-*.txt")))
    Path(f"work-{done + 1}.txt").write_text("worked\\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], check=True, stdin=subprocess.DEVNULL, timeout=60)
    subprocess.run(["git", "commit", "-q", "-m", "Worker round"], check=True,
                   stdin=subprocess.DEVNULL, timeout=60)
'''


@pytest.fixture
def land(env, tmp_path):
    env.repo.enable_claude_sdk()
    root = Path(__file__).resolve().parent
    stub = (root / "stubs" / "claude_agent_sdk.py").read_text("utf-8")
    module = env.repo.bin / "claude_agent_sdk" / "__init__.py"
    commits = "".join("    " + line + "\n" for line in COMMITS.splitlines())
    module.write_text(stub.replace('    yield ResultMessage(session_id=session',
                                  commits + '    yield ResultMessage(session_id=session'), "utf-8")
    _install(env.repo.bin, "gh", GH.format(python=sys.executable, remote=str(tmp_path / "remote.git"),
                                           url=URL) + GH_STUB.format(python=sys.executable).split("\n", 1)[1])
    toml = env.repo.path / "forge.toml"
    env.commit(env.repo.path, "forge.toml", toml.read_text("utf-8")
               + 'models.lite = { model = "opus", effort = "high" }\n')
    env.repo.git("push", "-q", "origin", "main")
    return env


def _agent(env, extra: str = 'merge = "agent"\n') -> None:
    env.commit(env.repo.path, "forge.toml", (env.repo.path / "forge.toml").read_text("utf-8") + extra)
    env.repo.git("push", "-q", "origin", "main")


def _fix(env, status: str = "started", worked: bool = False, changes: dict | None = None,
         **state: str) -> Path:
    """A fix as forge fix start leaves it; worked: as a finished forge work leaves it."""
    env.approve_working_build()
    where = env.tmp / "repo-fix-tidy-readme"
    env.repo.git("worktree", "add", "-q", "-b", BRANCH, str(where))
    lines = {"branch": BRANCH, "status": status, "kind": "fix", "why": "Readme greets new readers",
             "done_when": "The readme opens with a greeting", **state}
    env.commit(where, f".factory/fixes/{ITEM}.json", json.dumps(lines),
               f"{ITEM} is working" if worked else f"Start the fix: {lines['why']}")
    for path, text in (changes or ({"app.py": "print('hello')\n"} if worked else {})).items():
        env.commit(where, path, text, "Worker round\n\nProof list:\n"
                   f"- Done when: check: {lines['done_when']}")
    return where


def _queue(env, args: list[str], *outs: str) -> None:
    path = env.repo.bin / "gh-queues.json"
    rules = json.loads(path.read_text("utf-8")) if path.exists() else []
    path.write_text(json.dumps(rules + [{"args": args, "outs": list(outs)}]), "utf-8")


def _runs(*looks: list[dict]) -> list[str]:
    return ["".join(json.dumps(row) + "\n" for row in look) for look in looks]


def _land(env, item: str = ITEM):
    return env.repo.forge("land", item)


def _steps(done) -> list[str]:
    return [line for line in done.stdout.splitlines() if STEPS.match(line)]


def _workers(env) -> list[dict]:
    return calls(env.repo.bin / "claude-sdk-calls.jsonl")


def _refusal(done) -> list[str]:
    return done.stderr.splitlines()[-2:]


def _unbuilt_fix_built_once_then_merged(env):
    _agent(env)
    _fix(env)
    done = _land(env)
    assert done.returncode == 0, done.stdout + done.stderr
    assert _steps(done) == [f"Building {ITEM}.", f"Closing {ITEM}.", f"Merging {ITEM}."]
    assert len(_workers(env)) == 1
    assert len(env.gh_calls("pr", "merge")) == 1


def _working_fix_closes_without_a_worker(env):
    _fix(env, "working", worked=True)
    done = _land(env)
    assert done.returncode == 0, done.stderr
    assert _steps(done) == [f"Closing {ITEM}.", f"{ITEM} is ready; a human merges its pull request: {URL}"]
    assert not _workers(env)


def _made_by_forge_closes_without_a_worker(env, kind):
    _fix(env, changes={"notes.md": "Done\n"}, kind=kind)
    done = _land(env)
    assert done.returncode == 0, done.stderr
    assert _steps(done)[0] == f"Closing {ITEM}."
    assert not _workers(env)


def _failed_worker_stops_then_builds_again(env, monkeypatch):
    # A failed attempt's durable chat commit must not make land skip the worker retry.
    _fix(env)
    monkeypatch.setenv("STUB_CLAUDE_EXIT", "3")
    failed = _land(env)
    assert failed.returncode == 1
    assert _steps(failed) == [f"Building {ITEM}.", f"Stopped: {ITEM} needs you."]
    problem, next_step = _refusal(failed)
    assert problem.startswith("The worker stopped with exit code 3; its log is ")
    assert next_step == f"Next: forge work {ITEM}"
    monkeypatch.delenv("STUB_CLAUDE_EXIT")
    again = _land(env)
    assert again.returncode == 0, again.stderr
    assert _steps(again)[:2] == [f"Building {ITEM}.", f"Closing {ITEM}."]
    assert len(_workers(env)) == 2


def _merged_while_close_looks(env):
    _agent(env)
    _fix(env, "working", worked=True)
    opened = json.dumps([{"number": 7, "state": "OPEN", "body": "", "isDraft": False}])
    _queue(env, ["pr", "list", "--head"], opened, opened.replace("OPEN", "MERGED"))
    done = _land(env)
    assert done.returncode == 0, done.stderr
    assert f"The pull request for {ITEM} is merged." in done.stdout
    assert "is ready;" not in done.stdout
    assert not env.gh_calls("pr", "merge")


def _merged_after_close_returned(env):
    # Open when land and close look, merged by the time close returns Ready: land closes again,
    # so close's own merged path reports it, and with a human merging there is nothing to hand off.
    _fix(env, "working", worked=True)
    opened = json.dumps([{"number": 7, "state": "OPEN", "body": "", "isDraft": False}])
    _queue(env, ["pr", "list", "--head"], opened, opened, opened.replace("OPEN", "MERGED"))
    done = _land(env)
    assert done.returncode == 0, done.stderr
    assert _steps(done) == [f"Closing {ITEM}."] * 2
    assert f"Ready: {ITEM} has a clean review" in done.stdout
    assert done.stdout.rstrip().endswith(f"The pull request for {ITEM} is merged.")
    assert not env.gh_calls("pr", "merge")


def _no_checks_named(env):
    where = _fix(env, "working", worked=True)
    env.commit(where, "forge.toml", (where / "forge.toml").read_text("utf-8").replace(
        'checks = ["tests", "forge-pr-check"]', 'test_place = "ci"\nchecks = []'))
    done = _land(env)
    assert done.returncode == 1
    assert _steps(done) == [f"Closing {ITEM}.", f"Stopped: {ITEM} needs you."]
    assert _refusal(done) == ["forge.toml runs change tests in CI but names no checks.",
                              'Next: name the checks in forge.toml or set test_place = "local"']


def _unsynced_upgrade(env):
    where = _fix(env, "working", worked=True)
    env.commit(where, "forge.toml", re.sub(r'version = "[^"]*"', 'version = "v9.9.9"',
                                           (where / "forge.toml").read_text("utf-8")))
    done = _land(env)
    assert done.returncode == 1
    assert _steps(done) == [f"Closing {ITEM}.", f"Stopped: {ITEM} needs you."]
    problem, next_step = _refusal(done)
    assert problem.startswith("This fix pins Forge v9.9.9, but Forge v")
    assert next_step == f"Next: uv tool install symphony-forge==9.9.9, then forge close {ITEM}"


def _already_merged(env):
    _agent(env)
    _fix(env)
    _queue(env, ["pr", "list", "--head"], json.dumps([{"number": 7, "state": "MERGED", "body": ""}]))
    done = _land(env)
    assert done.returncode == 0, done.stderr
    assert f"The pull request for {ITEM} is merged." in done.stdout
    assert not _workers(env)
    assert not env.gh_calls("pr", "merge")


def _story_key_and_malformed_item_refused(env):
    head = env.repo.git("rev-parse", "HEAD")
    expected = {
        "SHOP": ["There is no story SHOP here.", 'Next: forge story new SHOP "<title>"'],
        "Not an item!": ["'Not an item!' is not a story key, a KEY/TASK task or a fix name.",
                         "Next: forge next"],
    }
    for item, lines in expected.items():
        done = _land(env, item)
        assert done.returncode == 1
        assert _refusal(done) == lines
        assert not done.stdout
    assert env.repo.git("rev-parse", "HEAD") == head and not env.repo.git("status", "--porcelain")


def _merge_switch_refused(env):
    done = _land(env, "let-the-agent-merge")
    assert done.returncode == 1
    assert _refusal(done) == [
        "let-the-agent-merge changes the merge setting in forge.toml, so only the repo owner merges "
        "its pull request.", "Next: the repo owner merges its pull request, then forge next"]
    assert not env.gh.calls()


def _binary_fixture_stops_land(env):
    where = _fix(env, "working", worked=True)
    # Generate invalid input from plain source; no binary fixture is stored here.
    binary = where / "tests" / "invalid.dat"
    binary.parent.mkdir(exist_ok=True)
    binary.write_bytes(bytes([0]))
    env.repo.git("add", "tests/invalid.dat", cwd=where)
    env.repo.git("commit", "-q", "-m", "Add an invalid test input", cwd=where)
    done = _land(env)
    assert done.returncode == 1, done.stdout + done.stderr
    assert _steps(done) == [f"Closing {ITEM}."]
    assert "is binary; replace it with plain text files" in done.stderr
    assert "is ready;" not in done.stdout
    assert not env.gh_calls("pr", "merge")


ONE = [_unbuilt_fix_built_once_then_merged, _working_fix_closes_without_a_worker,
       _failed_worker_stops_then_builds_again, _merged_while_close_looks,
       _merged_after_close_returned, _no_checks_named,
       _unsynced_upgrade, _binary_fixture_stops_land, _already_merged,
       _story_key_and_malformed_item_refused, _merge_switch_refused, "story-done", "adopt"]


@pytest.mark.parametrize("case", ONE, ids=lambda case: case if isinstance(case, str) else case.__name__.strip("_"))
def test_1_one_command_builds_closes_and_waits(land, monkeypatch, case):
    if isinstance(case, str):
        _made_by_forge_closes_without_a_worker(land, case)
    elif case is _failed_worker_stops_then_builds_again:
        case(land, monkeypatch)
    else:
        case(land)


# --- 2: fix rounds ------------------------------------------------------------------------

# Retained stop and repair-budget cases need P0s; P1s become round-two follow-ups.
BLOCKER = finding("P0", "Saving drops the greeting")
FINDINGS_ROUND = "the review's serious findings"
FAILING = [{"name": "tests", "bucket": "fail",
            "link": "https://github.com/acme/shop/actions/runs/5/job/9"}]


def _red_checks(env, bucket: str = "fail") -> None:
    env.gh.respond("pr", "checks", stdout=json.dumps([{**FAILING[0], "bucket": bucket}]), exit=1)
    env.gh.respond("run", "view", "--job", "9", stdout="AssertionError: no greeting in README\n")


def _blocked_once_then_clean(env):
    _agent(env)
    ITEM, _ = env.start_approved_task(STORY_DOC)
    env.reviews(blocked(BLOCKER), CLEAN)
    done = _land(env, ITEM)
    assert done.returncode == 0, done.stderr
    assert _steps(done) == [f"Closing {ITEM}.", f"Fix round 1 of 1: the worker fixes {FINDINGS_ROUND}.",
                            f"Closing {ITEM}.", f"Merging {ITEM}."]
    [worker] = _workers(env)
    assert "Saving drops the greeting" in worker["brief"]


def _red_check_gives_a_fix_round(env):
    _agent(env)
    _fix(env, "working", worked=True)
    _queue(env, RUNS, *_runs([run("tests", "failure"), run("forge-pr-check")], GREEN))
    _red_checks(env)
    done = _land(env)
    assert done.returncode == 0, done.stderr
    assert _steps(done) == [f"Closing {ITEM}.", "Fix round 1 of 1: the worker fixes the failing checks.",
                            f"Closing {ITEM}.", f"Merging {ITEM}."]
    [worker] = _workers(env)
    assert "### tests" in worker["brief"] and "no greeting in README" in worker["brief"]


def _red_without_a_failing_check_stops(env, conclusion, bucket):
    _fix(env, "working", worked=True)
    env.checks([run("tests", conclusion), run("forge-pr-check")])
    _red_checks(env, bucket)
    done = _land(env)
    assert done.returncode == 1
    assert _steps(done) == [f"Closing {ITEM}.", f"Stopped: {ITEM} needs you."]
    assert _refusal(done) == ["Checks failed on the pull request: tests.", f"Next: forge work {ITEM}"]
    assert not _workers(env) and not env.gh_calls("run", "rerun")


def _blocked_red_blocked_red(env):
    ITEM, _ = env.start_approved_task(STORY_DOC)
    # A clean second review leaves checks red; land spends no second fix round.
    env.reviews(blocked(BLOCKER), CLEAN)
    env.checks([run("tests", "failure"), run("forge-pr-check")])
    _red_checks(env)
    done = _land(env, ITEM)
    assert done.returncode == 1
    assert _steps(done) == [f"Closing {ITEM}.",
                            f"Fix round 1 of 1: the worker fixes {FINDINGS_ROUND}.",
                            f"Closing {ITEM}.",
                            f"Stopped after one fix round: {ITEM} still has the failing checks."]
    assert _refusal(done) == ["Checks failed on the pull request: tests.", f"Next: forge work {ITEM}"]
    assert len(_workers(env)) == 1


def _dismissed_before_land(env):
    _agent(env)
    ITEM, where = env.start_approved_task(STORY_DOC)
    dismissible = finding("P1", "Saving drops the greeting")
    env.reviews(blocked(dismissible))
    assert env.close(ITEM).returncode == 1
    dismissed = env.close(ITEM, "--dismiss", "1", "--because", "app.py:1 it greets here")
    assert dismissed.returncode == 0, dismissed.stderr
    env.commit(where, "notes.md", "More\n", "Worker round")
    done = _land(env, ITEM)
    assert done.returncode == 0, done.stderr
    assert _steps(done) == [f"Closing {ITEM}.", f"Merging {ITEM}."]
    assert not _workers(env)
    record = json.loads(env.repo.git("show", "origin/main:.factory/stories/SHOP/tasks/T1.json"))
    assert [d["because"] for d in record["review"]["dismissals"]] == ["app.py:1 it greets here"]


def _codex_question_stops(repo, monkeypatch, sdk_data, gh):
    _, log = _codex_repo(repo, monkeypatch, sdk_data)
    question = "Question: May I use the existing parser?"
    monkeypatch.setenv("STUB_SAY", "\n\n" + question)
    gh.respond("pr", "list", stdout="[]")
    done = repo.forge("land", "BOARD/PAGE")
    assert done.returncode == 1, done.stdout + done.stderr
    assert [line for line in done.stdout.splitlines() if STEPS.match(line)] == [
        "Building BOARD/PAGE.", "Closing BOARD/PAGE.", "Stopped: BOARD/PAGE needs you."], done.stdout + done.stderr
    assert done.stderr.endswith(f"The worker is waiting for an answer:\n{question}\n"
                                'Next: forge work BOARD/PAGE --note "<answer>"\n')
    assert len(_sent(log, "turn/start")) == 1


TWO = [_blocked_once_then_clean, _red_check_gives_a_fix_round,
       ("cancelled", "cancel"), ("skipped", "skipping"), _blocked_red_blocked_red,
       _dismissed_before_land, _codex_question_stops]


@pytest.mark.parametrize("case", TWO, ids=lambda case: "-".join(case) if isinstance(case, tuple)
                         else case.__name__.strip("_"))
def test_2_fix_rounds_stop_after_one(request, monkeypatch, case):
    if case is _codex_question_stops:
        request.getfixturevalue("claude_session")
        case(request.getfixturevalue("repo"), monkeypatch, request.getfixturevalue("sdk_data"),
             request.getfixturevalue("gh"))
    elif isinstance(case, tuple):
        _red_without_a_failing_check_stops(request.getfixturevalue("land"), *case)
    else:
        case(request.getfixturevalue("land"))


# --- 3: merge or hand off -----------------------------------------------------------------

def _agent_merges_once(env):
    _agent(env)
    _fix(env, "working", worked=True)
    done = _land(env)
    assert done.returncode == 0, done.stderr
    # The stub gh merges only when --match-head-commit is the remote branch's head, as GitHub does.
    [merged] = env.gh_calls("pr", "merge")
    assert "--match-head-commit" in merged
    assert env.repo.git("show", "origin/main:app.py") == "print('hello')"
    assert env.repo.git("ls-remote", "--heads", "origin", BRANCH) == ""


def _human_merges(env):
    _fix(env, "working", worked=True)
    done = _land(env)
    assert done.returncode == 0, done.stderr
    assert _steps(done)[-1] == f"{ITEM} is ready; a human merges its pull request: {URL}"
    assert not env.gh_calls("pr", "merge")


def _prototype_before_signoff_merges(env):
    _agent(env, 'repo = "client"\nstage = "prototype"\n')
    _fix(env, "working", worked=True)
    done = _land(env)
    assert done.returncode == 0, done.stderr
    assert _steps(done)[-1] == f"Merging {ITEM}."
    assert len(env.gh_calls("pr", "merge")) == 1


def _adoption_hands_off(env):
    _agent(env)
    _fix(env, "working", worked=True, kind="adopt")
    done = _land(env)
    assert done.returncode == 0, done.stderr
    assert _steps(done)[-1] == f"{ITEM} is ready; a human merges its pull request: {URL}"
    assert not env.gh_calls("pr", "merge")


def _head_moved_after_ready(env):
    _agent(env)
    _fix(env, "working", worked=True)
    (env.repo.bin / "head-moved").write_text("")
    done = _land(env)
    assert done.returncode == 1
    assert _steps(done)[-2:] == [f"Merging {ITEM}.", f"Stopped: {ITEM} needs you."]
    assert _refusal(done) == [f"The pull request's head changed since Forge recorded {ITEM} ready.",
                              f"Next: forge close {ITEM}"]
    assert not env.gh_calls("pr", "merge")


def _remote_branch_kept_then_tidied(env):
    _agent(env)
    where = _fix(env, "working", worked=True)
    hook = env.tmp / "remote.git" / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nwhile read old new ref; do\n"
                    '  [ "$new" = 0000000000000000000000000000000000000000 ] && exit 1\ndone\nexit 0\n')
    hook.chmod(0o755)
    kept = _land(env)
    assert kept.returncode == 1
    assert _refusal(kept) == [f"Forge could not delete the remote branch for {ITEM}.",
                              f"Next: check the branch on GitHub, then forge merge {ITEM}"]
    assert len(env.gh_calls("pr", "merge")) == 1
    hook.unlink()
    tidied = _land(env)
    assert tidied.returncode == 0, tidied.stderr
    assert len(env.gh_calls("pr", "merge")) == 1
    assert not where.exists()


def _worktree_not_removed_still_finishes(env):
    _agent(env)
    where = _fix(env, "working", worked=True)
    # A lock makes git worktree remove fail, as a program holding the folder open does on Windows.
    env.repo.git("worktree", "lock", str(where))
    done = _land(env)
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"Merged {ITEM}. Forge couldn't remove " in done.stdout
    assert "Next: unlock it or close programs using it, then forge doctor --fix" in done.stdout
    assert env.repo.git("rev-parse", "--verify", BRANCH)


THREE = [_agent_merges_once, _human_merges, _prototype_before_signoff_merges, _adoption_hands_off,
         _head_moved_after_ready, _remote_branch_kept_then_tidied, _worktree_not_removed_still_finishes]


@pytest.mark.parametrize("case", THREE, ids=lambda case: case.__name__.strip("_"))
def test_3_merges_only_where_the_agent_may(land, case):
    case(land)
