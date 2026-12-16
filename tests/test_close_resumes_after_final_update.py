"""Close resumes after GitHub loses the final pull request update."""

import json

from test_close import env  # noqa: F401

STORY = "FIX-A-DROPPED-CONNECTION-IN-THAT-FINAL-STEP"


def test_1_close_resumes_after_the_final_github_update_drops(env):
    item, where = env.start_fix()
    env.open_pr("", draft=True)
    env.gh.respond("pr", "view", "7", "--json", "body", stderr="Connection reset", exit=1)
    gh = env.repo.bin / "gh"
    original = gh.read_text("utf-8")
    gh.write_text(original.replace('responses = here / "gh-responses.json"', '''
if args[:2] == ["pr", "edit"]:
    body = pathlib.Path(args[args.index("--body-file") + 1]).read_text("utf-8")
    if "CI passed" in body:
        sys.exit("Connection reset")
responses = here / "gh-responses.json"
'''), "utf-8")

    interrupted = env.close(item)

    assert interrupted.returncode == 1, interrupted.stdout + interrupted.stderr
    assert "confirmation of the pull request update is missing" in interrupted.stderr
    assert f"Next: forge close {item}" in interrupted.stderr
    ready = env.repo.path / ".git" / "forge" / "ready" / f"{item}.json"
    assert not ready.exists()
    assert len(env.review_calls()) == 1
    head = env.repo.git("rev-parse", "HEAD", cwd=where)

    gh.write_text(original, "utf-8")
    env.open_pr("")
    env.gh.log.write_text("", "utf-8")
    resumed = env.close(item)

    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert f"Ready: {item} has a clean review and green checks." in resumed.stdout
    assert env.gh_calls("api", path=f"/commits/{head}/check-runs?")
    assert json.loads(ready.read_text("utf-8"))["commit"] == head
    assert len(env.review_calls()) == 1
