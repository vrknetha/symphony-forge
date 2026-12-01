"""Ready CI pull requests can reuse their checked head."""

import json

import pytest

from conftest import _install
from test_close import env  # noqa: F401
from test_merge_refreshes_behind_base import _client, _github_moves_default

STORY = "FORGE-MERGEQ-1"


# The existing CI merge case owns check failures and retries. This case owns
# reuse of the checked head, which an unconditional CI push breaks, and the
# two exceptions. It runs the merge command with only GitHub at its edge.
@pytest.mark.parametrize("case", ["disjoint", "overlap", "strict"])
def test_1_a_ci_item_without_overlap_merges_with_no_new_run(env, tmp_path, case):
    log = _client(env, tmp_path, False)
    app = "print('hello')\n\n\nKEEP = 0\n"
    remote = env.repo.git("remote", "get-url", "origin")
    other = tmp_path / "incoming"
    env.repo.git("clone", "-q", remote, str(other))
    env.commit(other, "app.py", app)
    env.repo.git("push", "-q", "origin", "main", cwd=other)
    env.repo.git("fetch", "-q", "origin", "main")
    env.repo.git("merge", "-q", "--ff-only", "origin/main")
    template = "src/forge/templates/skill.md"
    guide = ".codex/skills/project/SKILL.md"
    item, where = env.start_fix({"app.py": app + "\n\nITEM = 1\n",
                                 template: "Guide template\n", guide: "Project guide\n"})
    env.open_pr("")
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    original = env.repo.git("rev-parse", "HEAD", cwd=where)
    if case == "overlap":
        env.commit(other, "app.py", app.replace("hello", "incoming"))
    else:
        env.commit(other, "other.py", "OTHER = 1\n")
    env.repo.git("push", "-q", "origin", "main", cwd=other)
    advanced = env.repo.git("rev-parse", "HEAD", cwd=other)
    _github_moves_default(env, False, "CLEAN")
    if case != "strict":
        code = (env.repo.bin / "gh").read_text("utf-8")
        _install(env.repo.bin, "gh", code.replace(
            '    subprocess.run(["git", "merge-base", "--is-ancestor", marker.read_text(), "FETCH_HEAD"],\n'
            '                   cwd=checkout, check=True)\n', ""))
    (env.repo.bin / "default-moved").write_text(advanced, encoding="utf-8")
    env.gh.respond("api", "repos/{owner}/{repo}/rules/branches/main", stdout=json.dumps([
        {"type": "required_status_checks",
         "parameters": {"strict_required_status_checks_policy": case == "strict"}}
    ]))
    calls_before = len(env.gh.calls())

    merged = env.repo.forge("merge", item)

    assert merged.returncode == 0, merged.stdout + merged.stderr
    assert not log.exists()
    attempt, = env.gh_calls("pr", "merge")
    published = attempt[attempt.index("--match-head-commit") + 1]
    polled = any(call[0] == "api" and any(f"/commits/{published}/" in arg for arg in call)
                 for call in env.gh.calls()[calls_before:])
    if case == "disjoint":
        assert published == original, merged.stdout
        assert "Pull request CI runs the combined change's tests." not in merged.stdout
    else:
        assert published != original
        env.repo.git("merge-base", "--is-ancestor", advanced, published, cwd=remote)
        assert polled
        assert "Pull request CI runs the combined change's tests." in merged.stdout
    assert env.repo.git("show", f"main:{guide}", cwd=remote) == "Project guide"
    assert env.repo.git("show", "main:app.py", cwd=remote) == (
        (app.replace("hello", "incoming") if case == "overlap" else app) + "\n\nITEM = 1")
    if case != "overlap":
        assert env.repo.git("show", "main:other.py", cwd=remote) == "OTHER = 1"
