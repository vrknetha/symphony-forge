"""Close reviews only the screenshots from the required pull request tests."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from conftest import GH_STUB, _install
from test_app_constitution import _fixture_git
from test_close import CLEAN, GREEN, blocked, env, finding, run
from test_land import ITEM, _fix, _land, _red_checks, _steps, _workers, land
from test_sample_setup import _settings
from test_setup import _fresh_client

STORY = "FORGE-CIONLY-1-SCREENS-REVIEW"
BASE = "b" * 40
PNG = b"\x89PNG\r\n\x1a\n"

# Test audit:
# 1. The close test protects the observable review contract: a CI screen review gets only PNGs
#    uploaded for the passing Forge tests run for this PR head and base, and close still waits for
#    all required checks before Ready. The land test protects that red tests from a screen change
#    reaches the existing repair round.
# 2. Regressions include choosing a similarly named job from another workflow, an earlier attempt,
#    a prior head/base or a laptop screenshot; skipping review when an upload is absent; allowing a
#    red final check through; or losing land's test failure recovery.
# 3. New; closest close coverage is test_calm_screenshots.py::test_6_close_shows_only_current_screenshots_to_each_review_engine
#    and test_close_overlaps_review_and_ci.py::test_1_close_publishes_after_review_and_ready_needs_both.
#    Those prove laptop screenshot pickup and the final gate separately, but not delivery from the
#    selected CI run. Closest land coverage is test_land.py::_red_check_gives_a_fix_round; it does
#    not exercise a screen change or the early CI test wait.
# 4. No production seam is needed. Both tests run the real close or land command and fake only
#    GitHub and the reviewer at their existing edges.


def _zip(images: dict[str, bytes]) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, image in images.items():
            archive.writestr(name, image)
    return data.getvalue()


def _check(name: str, suite: int, head: str, conclusion: str = "success") -> dict:
    check_id = {"tests": 11, "test group 1 of 2": 12, "test group 2 of 2": 13,
                "forge-pr-check": 14}.get(name, 15 + suite)
    return {**run(name, conclusion), "id": check_id, "head_sha": head,
            "url": f"https://api.github.com/repos/acme/shop/check-runs/{check_id}",
            "check_suite": {"id": suite}}


def _job(name: str, check_id: int, suite: int, conclusion: str = "success") -> dict:
    return {"id": check_id, "name": name, "status": "completed", "conclusion": conclusion,
            "check_run_url": f"https://api.github.com/repos/acme/shop/check-runs/{check_id}",
            "check_suite": {"id": suite}, "steps": []}


def _workflow(run_id: int, suite: int, head: str, number: int, *, path: str,
              attempt: int = 2, base: str = BASE) -> dict:
    return {"id": run_id, "path": path, "event": "pull_request", "head_sha": head,
            "check_suite_id": suite, "run_attempt": attempt, "status": "completed",
            "conclusion": "success",
            "pull_requests": [{"number": number, "head": {"sha": head}, "base": {"sha": base}}]}


def _client(env, tmp_path):
    client, initialized = _fresh_client(env.repo, env.gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    env.repo.path = client
    env.repo.git("checkout", "-qb", "fix/setup")
    command = "npx playwright test --shard={group}/{groups}"
    _settings(client / "forge.toml", test_place="ci", groups=2, test=command, fast_test=command,
              checks=["tests", "forge-pr-check"], reviews="codex")
    env.repo.write("web/package.json", "{}\n")
    synced = env.repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    env.repo.git("add", "-A")
    _fixture_git(env.repo, tmp_path, "commit", "-q", "-m", "Set up two CI test groups")
    _fixture_git(env.repo, tmp_path, "checkout", "-q", "main")
    _fixture_git(env.repo, tmp_path, "merge", "--ff-only", "fix/setup")
    _fixture_git(env.repo, tmp_path, "push", "-q", "origin", "main")
    workflow = (client / ".github/workflows/forge.yml").read_text("utf-8")
    assert "[1, 2]" in workflow and "path: .forge/screens/*.png" in workflow


def screen_checks(env, where, conclusion="success"):
    """Supply the pull request test run for this screen commit and the final checks."""
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    env.checks(GREEN)  # The review commit has its own final checks.
    env.gh.respond("api", "--paginate", "--jq", ".check_runs[]", "--include",
                   f"repos/{{owner}}/{{repo}}/commits/{head}/check-runs?per_page=100",
                   stdout=json.dumps(_check("tests", 111, head, conclusion)))
    workflow = _workflow(123, 111, head, 7, path=".github/workflows/forge.yml")
    workflow.update(conclusion=conclusion)
    env.gh.respond("api", "--paginate", "--jq", ".workflow_runs[]", stdout=json.dumps(workflow))
    env.gh.respond("api", "--paginate", "--jq", ".jobs[]", stdout=json.dumps(_job("tests", 11, 111, conclusion)))


def _ci_run(env, head, artifacts):
    checks = [_check("tests", 111, head), _check("test group 1 of 2", 111, head),
              _check("test group 2 of 2", 111, head), _check("forge-pr-check", 300, head, "failure"),
              _check("test group 1 of 2", 222, head, "failure"), _check("tests", 222, head, "failure")]
    jobs = [_job("tests", 11, 111), _job("test group 1 of 2", 12, 111), _job("test group 2 of 2", 13, 111)]
    workflows = [_workflow(222, 222, head, 7, path=".github/workflows/other.yml"),
                 _workflow(123, 111, head, 7, path=".github/workflows/forge.yml")]
    for field, endpoint, rows in (
        ("check_runs", f"commits/{head}/check-runs?per_page=100", checks),
        ("jobs", "actions/runs/123/attempts/2/jobs?per_page=100", jobs),
        ("artifacts", "actions/runs/123/artifacts?per_page=100", artifacts),
    ):
        headers = [] if field == "artifacts" else ["--include"]
        env.gh.respond("api", "--paginate", "--jq", f".{field}[]", *headers, "repos/{owner}/{repo}/" + endpoint,
                       stdout=json.dumps(rows))
    env.gh.respond("api", "--paginate", "--jq", ".workflow_runs[]", stdout=json.dumps(workflows))
    env.gh.respond("pr", "view", "7", stdout=json.dumps({"number": 7, "headRefOid": head, "baseRefOid": BASE}))


@pytest.mark.platform
@pytest.mark.parametrize("case", ["matching", "missing", "repair"])
def test_1_close_reviews_screens_from_required_ci(env, tmp_path, case):
    _client(env, tmp_path)
    env.checks(GREEN)
    page = "web/src/pages/orders.tsx"
    item, where = env.start_fix({page: "export default () => <h1>Orders</h1>;\n"}, fix_kind="ui")
    # Observe the real pushed branch and all files visible at model invocation.
    reviewer = Path(os.environ["AUTOREVIEW"])
    reviewer.write_text(reviewer.read_text("utf-8").replace('calls.write(json.dumps({', '''
    pushed = subprocess.check_output(["git", "ls-remote", "origin", "refs/heads/fix/tidy-readme"],
                                     cwd=''' + json.dumps(where.as_posix()) + ''', text=True).split()
    images = {p.name: p.read_bytes().hex() for p in Path("forge-screens").glob("*")}
    calls.write(json.dumps({"pushed": pushed, "images": images,'''), encoding="utf-8")
    binary = """
if args[0] == "api" and args[-1].endswith("/zip"):
    sys.stdout.buffer.write((here / (args[-1].split("/")[-2] + ".zip")).read_bytes())
    sys.exit(0)
"""
    _install(env.repo.bin, "gh", GH_STUB.format(python=sys.executable).replace(
        'if "query=@-" in args:', binary + 'if "query=@-" in args:'))
    if case == "repair":
        env.reviews(blocked(finding("P0", "Orders cannot open", file=page)), CLEAN)
        _ci_run(env, env.repo.git("rev-parse", "HEAD", cwd=where), [])
        first = env.close(item)
        assert "Orders cannot open" in first.stdout + first.stderr
        env.open_pr("", draft=True)
        env.commit(where, page, "export default () => <h1>Open orders</h1>;\n",
                   "Open orders\n\nProof list:\n- Done when: check: Orders open")
        env.checks([run("tests"), run("forge-pr-check", "failure")])
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    assert BASE not in (env.repo.git("rev-parse", "origin/main", cwd=where),
                        env.repo.git("merge-base", "origin/main", head, cwd=where))
    laptop = where / ".forge/screens/laptop.png"
    laptop.parent.mkdir(parents=True, exist_ok=True)
    laptop.write_bytes(PNG + b"local")
    artifacts = []
    expected = {}
    if case != "missing":
        for number, (suffix, image) in enumerate([
            (f"{BASE}-2-1", "orders"), (f"{BASE}-2-2", "checkout"),
            (f"{BASE}-1-1", "earlier"), (f"{'a' * 40}-2-1", "old-base"), (f"{BASE}-2-3", "expired"),
        ], 100):
            artifacts.append({"id": number, "name": f"forge-screens-7-{head}-{suffix}", "expired": image == "expired"})
            content = PNG + image.encode()
            (env.repo.bin / f"{number}.zip").write_bytes(_zip(
                {image + ".png": content, "ignore.txt": b"text", "bad.png": b"text", "../unsafe.png": PNG}))
            if image in ("orders", "checkout"):
                expected[image + ".png"] = content.hex()
    _ci_run(env, head, artifacts)
    closed = env.close(item)
    output = closed.stdout + closed.stderr
    assert len(env.review_calls()) == (2 if case == "repair" else 1), output
    observed = env.review_calls()[-1]
    assert observed["pushed"] == [head, "refs/heads/fix/tidy-readme"]
    assert "The required pull request tests passed for this commit." in env.prompt()
    assert observed["images"] == expected
    [created] = env.gh_calls("pr", "create")
    assert "--draft" in created
    assert not env.gh_calls("run", "rerun")
    if case == "repair":
        assert closed.returncode == 1 and "forge-pr-check" in output and "Ready:" not in output, output
    else:
        assert closed.returncode == 0 and "Ready:" in output, output


@pytest.mark.platform
def test_5_close_drops_obsolete_attempt_reads_from_wait_schedule(env, tmp_path, fake_clock, monkeypatch):
    # Test audit:
    # 1. Protects the command-level contract that waiting for a new workflow attempt sleeps until
    #    current evidence is due instead of repeatedly revisiting an expired old attempt.
    # 2. Regression: attempt 1's jobs endpoint becomes due when close selects attempt 2; if its
    #    old deadline stays in the schedule, the real close command spins and never reaches the
    #    attempt 2 result.
    # 3. New; closest is this file's test_1_close_reviews_screens_from_required_ci, which selects
    #    one attempt but does not change attempts during a wait. This adds the missing lifecycle.
    # 4. No production seam is needed; the real close command sees scripted GitHub replies and a
    #    controllable clock.
    _client(env, tmp_path)
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "240")
    env.checks(GREEN)
    page = "web/src/pages/orders.tsx"
    item, where = env.start_fix({page: "export default () => <h1>Orders</h1>;\n"}, fix_kind="ui")
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    _ci_run(env, head, [])

    def response(args, answers):
        path = env.gh.responses
        rules = json.loads(path.read_text("utf-8"))
        rules.append({"args": args, "stdout": answers[-1], "stderr": "", "exit": 0,
                      "then": answers})
        path.write_text(json.dumps(rules), encoding="utf-8")

    def workflow(attempt):
        return json.dumps([_workflow(123, 111, head, 7, path=".github/workflows/forge.yml",
                                     attempt=attempt)])

    workflow_query = ["api", "--paginate", "--jq", ".workflow_runs[]", "--method", "GET",
                      "--raw-field", "per_page=100", "--raw-field", f"head_sha={head}"]
    response(workflow_query, [workflow(1), workflow(2)])

    def jobs(status):
        group = _job("test group 1 of 2", 12, 111)
        group["status"] = status
        group["conclusion"] = "success" if status == "completed" else None
        return json.dumps([group])

    response(["api", "--paginate", "--jq", ".jobs[]", "--include",
              "repos/{owner}/{repo}/actions/runs/123/attempts/1/jobs?per_page=100"],
             [jobs("in_progress")])
    response(["api", "--paginate", "--jq", ".jobs[]", "--include",
              "repos/{owner}/{repo}/actions/runs/123/attempts/2/jobs?per_page=100"],
             [jobs("in_progress"), jobs("completed")])

    try:
        closed = env.repo.forge("close", item, timeout=90 if os.name == "nt" else 30)
    except subprocess.TimeoutExpired as error:
        pytest.fail(f"close did not finish after the workflow changed attempts: {error.stdout!r}",
                    pytrace=False)
    output = closed.stdout + closed.stderr
    assert closed.returncode == 0 and "Ready:" in output, output
    old_attempt = env.gh_calls("api", path="/attempts/1/jobs?")
    current_attempt = env.gh_calls("api", path="/attempts/2/jobs?")
    assert old_attempt
    assert len(current_attempt) >= 2


@pytest.mark.platform
@pytest.mark.parametrize("recovery", ["land", "work"])
def test_2_land_uses_existing_recovery_for_failed_screen_ci(land, monkeypatch, tmp_path, recovery):
    env = land
    client, initialized = _fresh_client(env.repo, env.gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    workflow_path = ".github/workflows/forge.yml"
    env.commit(env.repo.path, workflow_path, (client / workflow_path).read_text("utf-8"))
    env.repo.git("push", "-q", "origin", "main")
    where = _fix(env, "working", worked=True, changes={"apps/web/src/orders.tsx": "export default () => <main />;\n"})
    screen_checks(env, where, "failure")
    _red_checks(env)
    # Stop at the repair handoff. A second build would need its own GitHub run.
    monkeypatch.setenv("STUB_CLAUDE_EXIT", "3")
    if recovery == "land":
        done = _land(env)
        assert "Fix round 1 of 1: the worker fixes the failing checks." in _steps(done), done.stdout + done.stderr
        assert "Failing checks:\n- tests\nAssertionError: no greeting in README" in done.stdout, done.stdout
    else:
        closed = env.close(ITEM)
        assert closed.returncode == 1 and f"Next: forge work {ITEM}" in closed.stderr, closed.stdout + closed.stderr
        env.repo.forge("work", ITEM)
    [worker] = _workers(env)
    assert not env.review_calls(), "The failed test run must reach repair before model review"
    assert "Checks failed on the pull request: tests." in worker["brief"]
    assert "### tests" in worker["brief"] and "no greeting in README" in worker["brief"]
