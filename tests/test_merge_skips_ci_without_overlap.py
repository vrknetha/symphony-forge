"""A clean, independent catch-up can reuse checks on the original head."""

import json
import re

import pytest

from conftest import _install
from test_close import GREEN, env, run  # noqa: F401
from test_merge_refreshes_behind_base import _client, _github_moves_default

STORY = "FORGE-MERGEQ-1"


def _check_lines(rows):
    return "".join(json.dumps(row) + "\n" for row in rows)


# The merge command owns stale-head admission. A disjoint default-branch move
# keeps its original head. Strict rules used to rely on a rejected merge.
# Require a checked refresh before the first attempt, even with a clean merge.
# Only GitHub is stubbed and no production seam is needed.
@pytest.mark.parametrize("case", ["disjoint", "disjoint-pytest", "npm", "second-move", "overlap", "strict",
                                 "behind", "template", "forge.toml", ".github/workflows/extra.yml", "uv.lock",
                                 "selected-test", "import", "pytest-no-picker",
                                 "package.json", "pnpm-lock.yaml", "scripts/test.mjs",
                                 "db-group-overlap", "db-group-disjoint",
                                 "free-plan-403", "free-plan-403-behind", "rules-403"])
def test_1_merge_reuses_checks_only_for_clean_independent_catch_ups(env, tmp_path, case):
    log = _client(env, tmp_path, False)
    app = "print('hello')\n\n\nKEEP = 0\n"
    remote = env.repo.git("remote", "get-url", "origin")
    other = tmp_path / "incoming"
    env.repo.git("clone", "-q", remote, str(other))
    env.commit(other, "app.py", app)
    npm = case in {"npm", "package.json", "pnpm-lock.yaml", "scripts/test.mjs"}
    db_case = case in {"db-group-overlap", "db-group-disjoint"}
    pytest_picker = case in {"disjoint-pytest", "selected-test", "import"}
    reuse = case in {"disjoint", "disjoint-pytest", "npm", "db-group-disjoint", "free-plan-403"}
    npm_script = "import { accessSync } from 'node:fs';\naccessSync('app.py');\n"
    pytest_file = "import app\nimport helper\n\ndef test_app():\n    assert app.KEEP <= helper.VALUE\n"
    if npm or pytest_picker or case == "pytest-no-picker":
        settings = (other / "forge.toml").read_text("utf-8")
        settings = re.sub(r'^fast_test = .*\n', "", settings, flags=re.M)
        command = "node scripts/test.mjs" if npm else "uv run pytest"
        settings = re.sub(r'^test = .*$', f'test = "{command}"', settings, flags=re.M)
        if pytest_picker:
            settings = 'fast_test = "forge test --pytest {base}"\n' + settings
        env.commit(other, "forge.toml", settings)
        if npm:
            env.commit(other, "package.json", '{"scripts": {"test": "node scripts/test.mjs"}}\n')
            env.commit(other, "scripts/test.mjs", npm_script)
        else:
            env.commit(other, "test_app.py", pytest_file)
            env.commit(other, "helper.py", "VALUE = 1\n")
    if db_case:
        env.commit(other, ".forge/database-tests.toml", (
            '[[groups]]\nname = "conversations"\nsource = ["app.py"]\n'
            'tests = ["tests/test_conversations.py"]\ncommand = "echo conversations"\n\n'
            '[[groups]]\nname = "billing"\nsource = ["other.py"]\n'
            'tests = ["tests/test_billing.py"]\ncommand = "echo billing"\n'
        ))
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
    blockers = {
        # Client templates/ remain shared inputs; Forge's own src/forge/templates/*.md guides do not.
        "template": ("site/templates/help.md", "Shared client template\n"),
        "forge.toml": ("forge.toml", (other / "forge.toml").read_text("utf-8") + "\n# New settings\n"),
        ".github/workflows/extra.yml": (".github/workflows/extra.yml", "name: Extra checks\n"),
        "uv.lock": ("uv.lock", "version = 1\n"),
        "selected-test": ("test_app.py", pytest_file.replace("<=", "<")),
        "pytest-no-picker": ("test_app.py", pytest_file.replace("<=", "<")),
        "import": ("helper.py", "VALUE = 2\n"),
        "package.json": ("package.json", '{"scripts": {"test": "node scripts/test.mjs"}, "private": true}\n'),
        "pnpm-lock.yaml": ("pnpm-lock.yaml", "lockfileVersion: '9.0'\n"),
        "scripts/test.mjs": ("scripts/test.mjs", npm_script + "accessSync('package.json');\n"),
        "db-group-overlap": ("tests/test_conversations.py", "def test_delete():\n    assert True\n"),
    }
    if case in blockers:
        env.commit(other, *blockers[case])
    if case == "second-move":
        env.commit(other, "uv.lock", "version = 1\n")
    env.repo.git("push", "-q", "origin", "main", cwd=other)
    advanced = env.repo.git("rev-parse", "HEAD", cwd=other)
    if case == "second-move":
        env.commit(other, "pytest.ini", "[pytest]\n")
    _github_moves_default(env, False, "BEHIND" if case in {"behind", "free-plan-403-behind"} else "CLEAN")
    code = (env.repo.bin / "gh").read_text("utf-8")
    code = code.replace(
        '    subprocess.run(["git", "merge-base", "--is-ancestor", marker.read_text(), "FETCH_HEAD"],\n'
        '                   cwd=checkout, check=True)\n', "")
    code = code.replace(
        '    assert args[args.index("--match-head-commit") + 1] == head\n',
        '    assert args[args.index("--match-head-commit") + 1] == head\n'
        f'    (here / "merge-worktree-head").write_text(git("rev-parse", "HEAD", cwd={where.as_posix()!r}))\n')
    _install(env.repo.bin, "gh", code)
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
            f"        rules.append({{'args': args, 'stdout': {json.dumps(red)},\n"
            "                      'stderr': '', 'exit': 0})\n"
            "        response_file.write_text(json.dumps(rules), encoding='utf-8')\n"
            "        (here / 'second-head-red').touch()\n"
        )
        remote_line = f"remote = {json.dumps(remote)}\n"
        _install(env.repo.bin, "gh", (env.repo.bin / "gh").read_text("utf-8").replace(
            remote_line, remote_line + hook, 1))
    if case in {"free-plan-403", "free-plan-403-behind"}:
        upgrade = "Upgrade to GitHub Pro or make this repository public to enable this feature."
        env.gh.respond("api", "repos/{owner}/{repo}/rules/branches/main", exit=1,
                       stderr=f"gh: {upgrade} (HTTP 403)\n",
                       stdout=json.dumps({"message": upgrade, "status": "403"}))
    elif case == "rules-403":
        env.gh.respond("api", "repos/{owner}/{repo}/rules/branches/main", exit=1,
                       stderr="gh: Resource not accessible by integration (HTTP 403)\n",
                       stdout=json.dumps({"message": "Resource not accessible by integration", "status": "403"}))
    else:
        env.gh.respond("api", "repos/{owner}/{repo}/rules/branches/main", stdout=json.dumps([
            {"type": "required_status_checks",
             "parameters": {"strict_required_status_checks_policy": case == "strict"}}
        ]))

    started = len(env.gh_calls("api"))
    old_checks = f"repos/{{owner}}/{{repo}}/commits/{original}/check-runs?per_page=100"
    if reuse or case in blockers:
        # Only the old head is green. A fresh head has no test result yet.
        env.checks([run("forge-pr-check")])
        env.gh.respond("api", "--paginate", "--jq", ".check_runs[]", "--include", old_checks,
                       stdout=_check_lines(GREEN))

    merged = env.repo.forge("merge", item)
    assert not log.exists()

    if reuse:
        assert merged.returncode == 0, merged.stdout + merged.stderr
        attempt, = env.gh_calls("pr", "merge")
        assert attempt[attempt.index("--match-head-commit") + 1] == original
        assert (env.repo.bin / "merge-worktree-head").read_text("utf-8") == original
        assert {call[-1] for call in env.gh_calls("api")[started:]
                if "/check-runs?" in call[-1]} == {old_checks}
    elif case in blockers:
        assert merged.returncode != 0, merged.stdout + merged.stderr
        assert "Pull request CI runs the combined change's tests." in merged.stdout
        assert "tests has not reported" in merged.stderr
        assert f"Next: forge close {item}" in merged.stderr
        assert not env.gh_calls("pr", "merge")
        published = env.repo.git("rev-parse", "HEAD", cwd=where)
        assert published != original
        assert env.repo.git("ls-remote", "origin", "refs/heads/fix/tidy-readme").split()[0] == published
        env.repo.git("merge-base", "--is-ancestor", advanced, published, cwd=remote)
        fresh_checks = f"repos/{{owner}}/{{repo}}/commits/{published}/check-runs?per_page=100"
        assert env.gh_calls("api", path=fresh_checks)

        return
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

        env.gh.respond("api", "--paginate", "--jq", ".check_runs[]", "--include", fresh_checks,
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
