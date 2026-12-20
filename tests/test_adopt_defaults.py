"""Review and confirm defaults before an interactive repo adoption."""
from __future__ import annotations

import errno
import json
import os
import select
import subprocess
import sys
import time
import tomllib

import pytest

from test_init_uses_signed_in_tools import _auth
from test_live_adopt import _live_app, _snapshot

STORY = "FORGE-SETUPAPPROVAL-1-ADOPT"

try:
    import pty
except ImportError:  # Python has no standard-library pseudo-terminal on Windows.
    pty = None


@pytest.mark.platform
@pytest.mark.skipif(pty is None, reason="Python's standard library has no pseudo-terminal on Windows")
@pytest.mark.parametrize("scenario", ["confirm with missing answers", "known empty checks", "no interfaces", "cancel review",
                                      "cancel final confirmation", "dirty", "existing branch",
                                      "existing forge.toml", "partial flags"])
def test_3_existing_repo_adoption_defaults(repo, gh, scenario):
    _auth(repo, False, True)
    if scenario == "no interfaces":
        repo.write("app.py", "print('hello')\n")
        repo.git("add", "app.py")
        repo.git("commit", "-q", "-m", "Add the app")
        repo.git("push", "-q", "origin", "main")
    else:
        repo.write("package.json", json.dumps({"scripts": {"test": "node --test"}, "packageManager": "pnpm@10.0.0"}))
        _live_app(repo)
    if scenario == "dirty":
        repo.write("uncommitted.txt", "keep this file\n")
    elif scenario == "existing branch":
        repo.git("branch", "fix/adopt-forge")
    elif scenario == "existing forge.toml":
        repo.write("forge.toml", "# existing settings\n")
        repo.git("add", "forge.toml")
        repo.git("commit", "-q", "-m", "Add the team's settings")
        repo.git("push", "-q", "origin", "main")

    if scenario == "no interfaces":
        gh.respond("api", "repos/{owner}/{repo}/actions/permissions", stdout='{"enabled":true}')
        gh.respond("api", "repos/{owner}/{repo}/branches/main/protection",
                   stdout='{"required_status_checks":{"checks":[{}]}}')
    elif scenario == "known empty checks":
        gh.respond("api", "repos/{owner}/{repo}/actions/permissions", stdout='{"enabled":true}')
        gh.respond("api", "repos/{owner}/{repo}/branches/main/protection",
                   stdout='{"required_status_checks":{"contexts":[]}}')
    elif scenario in ("cancel review", "cancel final confirmation"):
        gh.respond("api", "repos/{owner}/{repo}/actions/permissions", stdout='{"enabled":true}')
        gh.respond("api", "repos/{owner}/{repo}/branches/main/protection",
                   stdout='{"required_status_checks":{"contexts":["build"]}}')
    elif scenario == "confirm with missing answers":
        # An unsuccessful read keeps Actions and required checks as owner questions.
        gh.respond("api", "repos/{owner}/{repo}/actions/permissions", exit=1,
                   stderr="GitHub settings unavailable")
        gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", exit=1,
                   stderr="Branch protection unavailable")

    before = _snapshot(repo)
    previous_main = repo.git("rev-parse", "main")
    answers = {
        "confirm with missing answers": "e\n1\nnpm run verify\ny\nyes\nbuild, lint\nSam\nPriya\ny\n",
        "known empty checks": "y\nSam\nPriya\ny\n",
        "no interfaces": "y\nunit\npytest\nnone\nSam\nPriya\ny\n",
        "cancel review": "c\n",
        "cancel final confirmation": "y\nSam\nPriya\nn\n",
        "dirty": "",
        "existing branch": "",
        "existing forge.toml": "",
        "partial flags": "",
    }[scenario]
    args = ("--tools", "antigravity") if scenario == "partial flags" else ()
    result = _run_terminal(repo, answers, *args)
    output = result.stdout.replace("\r\n", "\n")

    if scenario in ("confirm with missing answers", "known empty checks", "no interfaces"):
        assert result.returncode == 0, output
        assert "Forge read this repo and suggests:" in output
        assert "fixed for adoption" in output
        config = tomllib.loads(repo.git("show", "fix/adopt-forge:forge.toml"))
        if scenario == "no interfaces":
            assert config["test"] == "pytest" and config["interfaces"] == []
            assert config["checks"] == ["unit", "tests", "forge-pr-check"]
            return
        assert 'from package.json "test"' in output
        assert "from files in Git" in output
        if scenario == "confirm with missing answers":
            review = output.index("Keep these? [Y]es / [e]dit one / [c]ancel")
            edit = output.index("Which number?")
            changed = output.index("Test command:")
            next_review = output.index("Keep these? [Y]es / [e]dit one / [c]ancel", review + 1)
            actions = output.index("Does this repo run GitHub Actions?")
            checks = output.index("Required checks")
            approver = output.index("Who approves plans?")
            merger = output.index("Who merges pull requests?")
            confirm = output.index("Continue? [Y/n]")
            assert review < edit < changed < next_review < actions < checks < approver < merger < confirm
            assert "one local commit on fix/adopt-forge" in output[:confirm]
            assert "forge close adopt-forge" in output[:confirm]
        else:
            assert "Does this repo run GitHub Actions?" not in output
            assert "Required checks (separate with commas" not in output
            assert "Who approves plans?" in output
            assert "Who merges pull requests?" in output

        main = repo.git("rev-parse", "main", "origin/main").split()
        assert main == [previous_main, previous_main]
        assert repo.git("rev-list", "--count", "main..fix/adopt-forge") == "1"
        assert repo.git("ls-remote", "--heads", "origin", "refs/heads/fix/adopt-forge",
                        _fixture_remote=True) == ""
        assert config["tools"] == config["workers"] == "codex"
        assert config["merge"] == "human"
        if scenario == "confirm with missing answers":
            assert config["test"] == "npm run verify"
            assert config["checks"] == ["build", "lint", "tests", "forge-pr-check"]
            assert "- Approves stories: Sam" in repo.git("show", "fix/adopt-forge:AGENTS.md")
            assert "- Merges pull requests: Priya" in repo.git("show", "fix/adopt-forge:AGENTS.md")
        else:
            assert config["test"] == "pnpm test"
            assert config["checks"] == ["tests", "forge-pr-check"]
        assert config["interfaces"] == ["api/routes/**", "db/migrations/**"]
        changed = set(repo.git("diff", "--name-only", "main...fix/adopt-forge").splitlines())
        assert not changed & {"package.json", "api/routes/orders.js", "db/migrations/0001_orders.sql"}
        assert gh.calls("api", "repos/{owner}/{repo}/actions/permissions")
        assert gh.calls("api", "repos/{owner}/{repo}/branches/main/protection")
    else:
        assert result.returncode != 0
        if scenario == "cancel review":
            assert "Keep these? [Y]es / [e]dit one / [c]ancel" in output
            assert "Cancelled. Forge changed nothing in this repo." in output
        elif scenario == "cancel final confirmation":
            assert "Continue? [Y/n]" in output
            assert "Cancelled. Forge changed nothing in this repo." in output
        elif scenario == "dirty":
            assert "This checkout isn't clean" in output
        elif scenario == "existing branch":
            assert "fix/adopt-forge is already there" in output
        elif scenario == "existing forge.toml":
            assert "forge init won't write over files that Forge didn't write: forge.toml." in output
        else:
            for flag in ("--actions", "--test", "--checks", "--interfaces", "--approver", "--merger"):
                assert flag in output
        assert _snapshot(repo) == before
        if scenario in ("cancel review", "cancel final confirmation"):
            assert "Forge read this repo and suggests:" in output
            assert "build" in output
            assert all(len(call) == 2 and call[0] == "api" for call in gh.calls())
        else:
            assert "Forge read this repo and suggests:" not in output
            assert not gh.calls()


def _run_terminal(repo, answers: str, *args: str) -> subprocess.CompletedProcess[str]:
    master, slave = pty.openpty()
    process = subprocess.Popen([sys.executable, str(repo.bin / "forge"), "init", *args], cwd=repo.path,
                               stdin=slave, stdout=slave, stderr=slave, close_fds=True)
    os.close(slave)
    output = bytearray()
    try:
        os.write(master, answers.encode("utf-8"))
        deadline = time.monotonic() + 60
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                process.kill()
                raise TimeoutError("forge init did not finish its terminal prompts")
            ready, _, _ = select.select([master], [], [], remaining)
            if not ready:
                process.kill()
                raise TimeoutError("forge init did not finish its terminal prompts")
            try:
                chunk = os.read(master, 8192)
            except OSError as error:
                if error.errno == errno.EIO:
                    break
                raise
            if not chunk:
                break
            output.extend(chunk)
        return subprocess.CompletedProcess(process.args, process.wait(timeout=5),
                                           output.decode("utf-8", errors="replace"), "")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        os.close(master)
