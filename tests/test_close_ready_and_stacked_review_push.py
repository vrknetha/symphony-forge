"""Close keeps a CLEAN stacked PR ready without merging main and pushes clean reviews for waiting stacked tasks."""

import json
import subprocess
import sys

import pytest

from test_close import CLEAN, GREEN, env, run  # noqa: F401 -- shared close fixture
from test_close_pushes_record_after_code_ci import HOOK
from test_close_replays_after_parent_review_commits import parent_merged_after_part_picked_up_its_review_commits
from test_reviewchoice_skip import _default_moves_during_checks
from test_stack_start import configured, start

STORY = "close-stalls-stacked-work-and-wastes-ci"


@pytest.mark.platform
def test_1_close_declares_clean_stacked_pr_ready_without_merging_main(env, tmp_path, monkeypatch):
    # Audit: protects the contract that a CLEAN mergeable stacked PR whose parent is already
    # incorporated is declared ready without merging main and restarting CI.
    repo, part = parent_merged_after_part_picked_up_its_review_commits(env, False, "one-pickup")
    merged = subprocess.run(["git", "merge", "-q", "--no-edit", "origin/main"], cwd=part, capture_output=True)
    assert merged.returncode == 0, merged.stdout + merged.stderr
    during = tmp_path / "during-checks"
    during.mkdir()
    _default_moves_during_checks(env, during, part, False, monkeypatch)
    gh = env.repo.bin / "gh"
    gh.write_text(
        gh.read_text("utf-8").replace("'mergeStateStatus': 'BEHIND'", "'mergeStateStatus': 'CLEAN'"),
        "utf-8",
    )

    before_calls = len(env.gh_calls("api", path="/check-runs?"))
    closed = env.close("STACK/B")

    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "Ready: STACK/B" in closed.stdout
    incoming = (during / "default-head").read_text("utf-8").strip()
    head = repo.git("rev-parse", "origin/task/STACK-B")
    assert subprocess.run(
        ["git", "merge-base", "--is-ancestor", incoming, head], cwd=repo.path
    ).returncode != 0, "close merged main into a CLEAN mergeable pull request"
    polled_heads = {
        part_arg.split("/commits/")[1].split("/")[0]
        for call in env.gh_calls("api", path="/check-runs?")[before_calls:]
        for part_arg in call
        if "/commits/" in part_arg
    }
    assert polled_heads == {head}, f"close restarted CI on another head: {polled_heads}"


@pytest.mark.platform
def test_2_close_pushes_clean_review_immediately_for_waiting_stacked_task(env, tmp_path, monkeypatch):
    # Audit: protects the contract that close pushes a clean review record immediately when an
    # unstarted downstream task in the same story can stack on it, without waiting for code CI.
    repo = configured(env, False)
    config = (repo.path / "forge.toml").read_text("utf-8")
    repo.write(
        "forge.toml",
        "\n".join(line for line in config.splitlines() if line.partition("=")[0].strip() != "test_place")
        + '\ntest_place = "ci"\n',
    )
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Tests run in CI")
    repo.git("push", "-q", "origin", "main")
    parent_dir, _ = start(repo, "A")
    env.commit(parent_dir, "app.py", "A_VALUE = 1\n", "Build the base part")
    env.open_pr("")
    repo.git("push", "-q", "-u", "origin", "task/STACK-A", cwd=parent_dir)
    code_head = repo.git("rev-parse", "HEAD", cwd=parent_dir)

    log = tmp_path / "remote-pushes.jsonl"
    origin = repo.path.parent / repo.git("remote", "get-url", "origin")
    hook = (origin if origin.is_absolute() else repo.path / origin) / "hooks/pre-receive"
    hook.write_text(
        HOOK.format(
            python=sys.executable,
            parent=code_head,
            log=log.as_posix(),
            calls=(repo.bin / "gh-calls.jsonl").as_posix(),
        ),
        "utf-8",
    )
    hook.chmod(0o755)
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "0")
    env.reviews(CLEAN)
    env.checks(GREEN)
    lines = lambda rows: "".join(json.dumps(row) + "\n" for row in rows)  # noqa: E731 -- compact test helper
    running = lines([run("docs-check"), run("tests (1/2)", None, "in_progress")])
    endpoint = f"repos/{{owner}}/{{repo}}/commits/{code_head}/check-runs?per_page=100"
    env.gh.respond("api", "--paginate", "--jq", ".check_runs[]", "--include", endpoint, stdout=running)

    closed = env.close("STACK/A")

    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "Waiting: the code's checks are still queued or running." not in closed.stdout
    pushes = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
    [record] = [push for push in pushes if push[1] == code_head]
    assert record[3] == 0, f"close waited on in-flight code CI before pushing the clean review record: {record}"
    repo.git("fetch", "-q", "origin")
    stacked_dir, started = start(repo, "B")
    assert "on top of STACK/A" in started.stdout
    assert stacked_dir.is_dir()
