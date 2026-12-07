"""A changed default branch needs checks on the refreshed pull request head."""

import json

import pytest

from conftest import _install
from test_close import GREEN, env, run  # noqa: F401
from test_merge_refreshes_behind_base import _client, _github_moves_default

STORY = "FORGE-MERGEQ-1"


def _check_lines(rows):
    return "".join(json.dumps(row) + "\n" for row in rows)


# The merge command owns stale-head admission. A disjoint default-branch move
# still needs checks on the combined head; a failed candidate must not merge,
# and a green retry must merge that same candidate. Only GitHub is stubbed.
@pytest.mark.parametrize("case", ["disjoint", "second-move", "overlap", "strict"])
def test_1_merge_checks_the_refreshed_head_after_a_default_move(env, tmp_path, case):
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
    if case == "second-move":
        env.commit(other, "later.py", "LATER = 1\n")
    _github_moves_default(env, False, "CLEAN")
    if case != "strict":
        code = (env.repo.bin / "gh").read_text("utf-8")
        _install(env.repo.bin, "gh", code.replace(
            '    subprocess.run(["git", "merge-base", "--is-ancestor", marker.read_text(), "FETCH_HEAD"],\n'
            '                   cwd=checkout, check=True)\n', ""))
    (env.repo.bin / "default-moved").write_text(advanced, encoding="utf-8")
    if case == "second-move":
        red = "".join(json.dumps(row) + "\n" for row in
                      [run("tests", "failure"), run("forge-pr-check")])
        hook = (
            f"second_repo = pathlib.Path({json.dumps(other.as_posix())})\n"
            "if (args[:4] == ['api', '--paginate', '--jq', '.check_runs[]']\n"
            "        and args[-1].endswith('/check-runs?per_page=100')):\n"
            "    checked = args[-1].split('/commits/', 1)[1].split('/', 1)[0]\n"
            "    current = subprocess.check_output(['git', 'ls-remote', remote,\n"
            "                                       'refs/heads/fix/tidy-readme'],\n"
            "                                      text=True).split()[0]\n"
            "    first = here / 'first-ci-head'\n"
            "    pushed = here / 'second-default-pushed'\n"
            f"    advanced = {advanced!r}\n"
            "    includes_first_move = subprocess.run(['git', 'merge-base', '--is-ancestor',\n"
            "        advanced, checked], cwd=remote, capture_output=True).returncode == 0\n"
            "    if not pushed.exists() and checked == current and includes_first_move:\n"
            "        subprocess.run(['git', 'push', '-q', 'origin', 'main'],\n"
            "                       cwd=second_repo, check=True)\n"
            "        first.write_text(checked, encoding='utf-8')\n"
            "        (here / 'second-default-head').write_text(\n"
            "            subprocess.check_output(['git', 'rev-parse', 'main'],\n"
            "                                     cwd=second_repo, text=True).strip(),\n"
            "            encoding='utf-8')\n"
            "        pushed.touch()\n"
            "    elif (pushed.exists() and first.exists() and checked != first.read_text()\n"
            "          and checked == current and not (here / 'second-head-red').exists()):\n"
            "        response_file = here / 'gh-responses.json'\n"
            "        rules = json.loads(response_file.read_text('utf-8'))\n"
            "        rules.append({'args': ['api', '--paginate', '--jq', '.check_runs[]',\n"
            f"                       args[-1]], 'stdout': {json.dumps(red)},\n"
            "                      'stderr': '', 'exit': 0})\n"
            "        response_file.write_text(json.dumps(rules), encoding='utf-8')\n"
            "        (here / 'second-head-red').touch()\n"
        )
        remote_line = f"remote = {json.dumps(remote)}\n"
        _install(env.repo.bin, "gh", (env.repo.bin / "gh").read_text("utf-8").replace(
            remote_line, remote_line + hook, 1))
    env.gh.respond("api", "repos/{owner}/{repo}/rules/branches/main", stdout=json.dumps([
        {"type": "required_status_checks",
         "parameters": {"strict_required_status_checks_policy": case == "strict"}}
    ]))

    if case == "disjoint":
        # The old checked head stays green. The combined head first lacks its
        # required test check, then reports a failure, then passes on retry.
        env.checks([run("forge-pr-check")])
        old_checks = f"repos/{{owner}}/{{repo}}/commits/{original}/check-runs?per_page=100"
        env.gh.respond("api", "--paginate", "--jq", ".check_runs[]", old_checks,
                       stdout=_check_lines(GREEN))

    merged = env.repo.forge("merge", item)
    assert not log.exists()

    if case == "disjoint":
        assert merged.returncode != 0, merged.stdout + merged.stderr
        assert "Pull request CI runs the combined change's tests." in merged.stdout
        assert "tests has not reported" in merged.stderr
        assert f"Next: forge close {item}" in merged.stderr
        assert not env.gh_calls("pr", "merge")
        published = env.repo.git("rev-parse", "HEAD", cwd=where)
        assert published != original
        env.repo.git("merge-base", "--is-ancestor", advanced, published, cwd=remote)
        fresh_checks = f"repos/{{owner}}/{{repo}}/commits/{published}/check-runs?per_page=100"
        assert env.gh_calls("api", path=fresh_checks)

        env.gh.respond("api", "--paginate", "--jq", ".check_runs[]", fresh_checks,
                       stdout=_check_lines([run("tests", "failure"), run("forge-pr-check")]))
        merged = env.repo.forge("merge", item)
        assert merged.returncode != 0, merged.stdout + merged.stderr
        assert "Checks failed on the pull request: tests." in merged.stderr
        assert not env.gh_calls("pr", "merge")
        assert env.repo.git("rev-parse", "HEAD", cwd=where) == published

        env.gh.respond("api", "--paginate", "--jq", ".check_runs[]", fresh_checks,
                       stdout=_check_lines(GREEN))
        merged = env.repo.forge("merge", item)
        assert merged.returncode == 0, merged.stdout + merged.stderr
        assert not log.exists()
        attempt, = env.gh_calls("pr", "merge")
        assert attempt[attempt.index("--match-head-commit") + 1] == published
    elif case == "second-move":
        assert merged.returncode != 0, merged.stdout + merged.stderr
        assert "Checks failed on the pull request: tests." in merged.stderr
        assert "Pull request CI runs the combined change's tests." in merged.stdout
        assert not env.gh_calls("pr", "merge")
        first_checked = (env.repo.bin / "first-ci-head").read_text("utf-8")
        published = env.repo.git("rev-parse", "HEAD", cwd=where)
        assert first_checked != published
        moved_again = (env.repo.bin / "second-default-head").read_text("utf-8")
        assert moved_again != advanced
        env.repo.git("merge-base", "--is-ancestor", advanced, moved_again, cwd=remote)
        env.repo.git("merge-base", "--is-ancestor", moved_again, published, cwd=remote)
        first_checks = f"repos/{{owner}}/{{repo}}/commits/{first_checked}/check-runs?per_page=100"
        fresh_checks = f"repos/{{owner}}/{{repo}}/commits/{published}/check-runs?per_page=100"
        assert env.gh_calls("api", path=first_checks)
        assert env.gh_calls("api", path=fresh_checks)

        env.gh.respond("api", "--paginate", "--jq", ".check_runs[]", fresh_checks,
                       stdout=_check_lines(GREEN))
        merged = env.repo.forge("merge", item)
        assert merged.returncode == 0, merged.stdout + merged.stderr
        attempt, = env.gh_calls("pr", "merge")
        assert attempt[attempt.index("--match-head-commit") + 1] == published
    else:
        assert merged.returncode == 0, merged.stdout + merged.stderr
        assert not log.exists()
        attempt, = env.gh_calls("pr", "merge")
        published = attempt[attempt.index("--match-head-commit") + 1]
        assert published != original
        env.repo.git("merge-base", "--is-ancestor", advanced, published, cwd=remote)
        polled = any(any(f"/commits/{published}/" in arg for arg in call)
                     for call in env.gh_calls("api"))
        assert polled
        assert "Pull request CI runs the combined change's tests." in merged.stdout
    assert env.repo.git("show", f"main:{guide}", cwd=remote) == "Project guide"
    assert env.repo.git("show", "main:app.py", cwd=remote) == (
        (app.replace("hello", "incoming") if case == "overlap" else app) + "\n\nITEM = 1")
    if case != "overlap":
        assert env.repo.git("show", "main:other.py", cwd=remote) == "OTHER = 1"
