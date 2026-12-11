"""Close reuses a clean review after a CI-only repair."""
from test_board_dependency_timelines import _client
from test_close import GREEN, body, env, run  # noqa: F401

STORY = "close-treats-test-and-workflow-repairs-a"
REUSED = "Close reused the clean review after a CI repair."


def test_1_upgraded_close_reuses_review_and_checks_the_repaired_commit(env, tmp_path):
    # Audit: the real close must publish reuse and still refuse red checks on the
    # repair. A second review or early Ready fails here. The unchanged-branch-diff
    # cases only cover changes from main. Only GitHub and Autoreview are faked.
    _client(env.repo, env.gh, tmp_path, "previous")
    item, where = env.start_fix({"app.py": "def greet():\n    return 'hello'\n"})
    env.checks([run("tests", "failure"), run("forge-pr-check")])

    first = env.close(item)
    assert first.returncode != 0, first.stdout + first.stderr
    assert len(env.review_calls()) == 1
    env.open_pr(body(env.gh_calls("pr", "create")[-1]))

    greeting_test = "from app import greet\n\ndef test_greeting():\n    assert greet() == 'hi'\n"
    env.commit(where, "tests/test_greeting.py", greeting_test)
    env.commit(where, ".github/workflows/greeting.yml", "on: pull_request\n")
    repaired = env.commit(where, "README.md", "# Greeting\n")
    closed = env.close(item)

    assert REUSED in closed.stdout, closed.stdout + closed.stderr
    how_it_went = body(env.gh_calls("pr", "edit")[-1]).split("## How it went\n", 1)[1]
    assert REUSED in how_it_went.split("<!--", 1)[0]
    assert len(env.review_calls()) == 1
    assert closed.returncode != 0
    assert "Ready:" not in closed.stdout
    pushed = env.repo.git("rev-parse", "origin/fix/tidy-readme", cwd=where)
    env.repo.git("merge-base", "--is-ancestor", repaired, pushed, cwd=where)
    assert env.gh_calls("api", path=f"repos/{{owner}}/{{repo}}/commits/{pushed}/check-runs")

    env.commit(where, "app.py", "def greet():\n    return 'welcome'\n")
    closed = env.close(item)
    assert closed.returncode != 0, closed.stdout + closed.stderr
    assert REUSED not in closed.stdout
    assert len(env.review_calls()) == 2

    env.commit(where, "tests/test_greeting.py", greeting_test.replace("'hi'", "'welcome'"))
    env.checks(GREEN)
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "Ready:" in closed.stdout
    assert REUSED in closed.stdout
    assert len(env.review_calls()) == 2
