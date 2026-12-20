"""Work rounds merge the default before settings; conflicts keep the full build contract.

The real command and real git history own these contracts. Only the coordinating
host and external tools use the existing client fixtures. Earlier coverage stops
at close's conflict refusal and does not inspect the worker round that follows it.
"""
import json
import re
import subprocess
from pathlib import Path

import pytest

from test_conflicting_pull_requests_stop_check_waits import (  # noqa: F401
    _publish_default, client,
)
from test_close import env  # noqa: F401
from test_tools_session_hold import Session
from test_worker import install_claude
from ssh_host import setup_machine
from test_codex_worker import sdk_data  # noqa: F401

STORY = "work-round-default-merge"
ITEM = "keep-work-current"


@pytest.fixture
def rounds(client, monkeypatch, tmp_path):
    environment, _, remote = client
    repo = environment.repo
    install_claude(repo)
    # These tests cover the native fallback; the repo fixture installs the SDK by default.
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "without-claude-sdk"))
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    repo.git("switch", "-qc", "fix/default-update")
    environment.commit(repo.path, ".factory/fixes/default-update.json", json.dumps({
        "kind": "fix", "branch": "fix/default-update", "status": "working",
        "why": "Update the default", "done_when": "The default has its changes"}))
    environment.commit(repo.path, "shared.txt", "Original text\n")
    _publish_default(repo, remote)
    repo.git("switch", "main")
    repo.git("merge", "--ff-only", "fix/default-update")
    made = repo.forge("fix", "start", "Keep work current", "--done",
                      "The item keeps its work", "--slug", ITEM)
    assert made.returncode == 0, made.stdout + made.stderr
    where = next(Path(line[9:]) for line in repo.git("worktree", "list", "--porcelain").splitlines()
                 if line.startswith("worktree ") and line.endswith(ITEM))
    environment.commit(where, "item.txt", "The item's work\n")
    repo.git("switch", "fix/default-update")
    host = Session(repo, tmp_path / "round-host", "claude-session")
    try:
        yield environment, remote, where, host
    finally:
        host.close()


def _advance(environment, remote, path, text):
    repo = environment.repo
    stale = repo.git("rev-parse", "origin/main")
    moved = environment.commit(repo.path, path, text)
    _publish_default(repo, remote)
    # A work round must fetch, rather than relying on another command's fetch.
    repo.git("update-ref", "refs/remotes/origin/main", stale)
    return moved


def _handout(host, *args, cwd=None):
    given = host.forge("work", ITEM, *args, cwd=cwd)
    assert given.returncode == 0, given.stdout + given.stderr
    number = re.search(r"forge handback " + ITEM + r" --round (\d+) --subagent", given.stdout)[1]
    delivered = re.search(
        r"(?:Continue subagent \S+ with|[Ss]tart a new \w+ subagent with): Read (.+\.md) and follow it",
        given.stdout)[1]
    return number, Path(delivered).read_text("utf-8")


def test_1_every_work_round_merges_the_latest_default(rounds):
    environment, remote, where, host = rounds
    repo = environment.repo
    for round_number in (1, 2):
        path = f"default-{round_number}.txt"
        moved = _advance(environment, remote, path, f"Default change {round_number}\n")
        number, brief = _handout(host)
        base = repo.git("rev-parse", "HEAD", cwd=where)
        assert f"forge test --round {base}" in brief
        assert repo.git("merge-base", moved, "HEAD", cwd=where) == moved
        assert (where / path).read_text("utf-8") == f"Default change {round_number}\n"
        assert repo.git("diff", "--name-status", "origin/main...HEAD", cwd=where).splitlines() == [
            f"A\t.factory/fixes/{ITEM}.json", "A\titem.txt"]
        handed = host.forge("handback", ITEM, "--round", number, "--subagent", "w1",
                            input="Report: The work is committed.")
        assert handed.returncode == 0, handed.stdout + handed.stderr


@pytest.mark.parametrize("client,continued", [("new", False), ("new", True)],
                         indirect=["client"])
def test_2_conflicts_keep_the_full_brief_and_coordinator_answers(rounds, continued):
    environment, remote, where, host = rounds
    repo = environment.repo
    if continued:
        number, _ = _handout(host)
        handed = host.forge("handback", ITEM, "--round", number, "--subagent", "w1",
                            input="Report: The worker needs an answer.\n\nQuestion:\nShould I keep the item's text?")
        assert handed.returncode == 0, handed.stdout + handed.stderr
    environment.commit(where, "shared.txt", "The item's text\n")
    incoming = _advance(environment, remote, "shared.txt", "The default's text\n")
    if not continued:
        refused = repo.forge("close", ITEM)
        assert refused.returncode != 0
        assert "shared.txt" in refused.stderr
        assert f"Next: forge work {ITEM}" in refused.stderr
        assert "resolve-only" not in refused.stderr.lower()
    number, brief = _handout(host, "--note", "Keep the item's text and add the default's text.")
    assert brief.splitlines()[0] == (
        f"First, finish the merge of origin/main: run git merge {incoming}, resolve conflicts, "
        "and commit it before other work.")
    before = repo.git("rev-parse", "HEAD", cwd=where)
    assert f"first merge on the first-parent history after {before}" in brief
    assert f"with {incoming} as its other parent" in brief
    assert "forge test --round <resolution-commit>" in brief
    assert "The item keeps its work" in brief
    # A non-UI fix's full brief includes standards; Functional check is for user-facing tasks.
    assert "## Standards" in brief
    assert "Every Done-when item needs an end-to-end test" in brief
    assert "Keep the item's text and add the default's text." in brief
    if continued:
        assert "Should I keep the item's text?" in brief
    assert "Resolve only the merge conflicts" not in brief
    assert repo.git("status", "--porcelain", cwd=where) == ""
    # Work aborts its trial before handing out a round, so its records can commit.
    assert not (where / repo.git("rev-parse", "--git-path", "MERGE_HEAD", cwd=where)).exists()
    if continued:
        # The reminder must identify the same resolution even after later builder commits.
        with pytest.raises(subprocess.CalledProcessError):
            repo.git("merge", "--no-edit", incoming, cwd=where)
        assert repo.git("rev-parse", "MERGE_HEAD", cwd=where) == incoming
        resolution = environment.commit(where, "shared.txt", "The item's text\nThe default's text\n")
        environment.commit(where, "item.txt", "More work\n")
        (where / "item.txt").write_text("Finish the repair\n", encoding="utf-8")
        reminder = host.forge("handback", ITEM, "--round", number, "--subagent", "w1",
                              input="Report: One edit remains.")
        assert reminder.returncode == 0, reminder.stderr
        assert f"first merge on the first-parent history after {before}" in reminder.stdout
        assert f"with {incoming} as its other parent" in reminder.stdout
        assert "forge test --round <resolution-commit>" in reminder.stdout
        assert repo.git("log", "--first-parent", "--merges", "--reverse", "--format=%H %P",
                        f"{before}..HEAD", cwd=where) == f"{resolution} {before} {incoming}"
        environment.commit(where, "item.txt", "Finish the repair\n")
    handed = host.forge("handback", ITEM, "--round", number, "--subagent", "w1",
                        input="Report: The full build contract was delivered.")
    assert handed.returncode == 0, handed.stdout + handed.stderr


def test_3_merge_precedes_settings_validation_and_worker_model_selection(rounds):
    environment, remote, where, host = rounds
    repo = environment.repo
    config = (where / "forge.toml").read_text("utf-8")
    # Build a shared obsolete release without asking today's hooks to accept its settings.
    # A branch-only edit would survive a correct merge, so both tips inherit this old setting.
    old_default = ""
    for folder in (repo.path, where):
        parent = repo.git("rev-parse", "HEAD", cwd=folder)
        (folder / "forge.toml").write_bytes(config.replace(
            'workers = "claude"', 'workers = "retired"').encode("utf-8"))
        repo.git("add", "forge.toml", cwd=folder)
        parents = ["-p", parent] + (["-p", old_default] if old_default else [])
        old_default = repo.git("commit-tree", repo.git("write-tree", cwd=folder),
                               *parents, "-m", "Earlier release settings", cwd=folder)
        repo.git("update-ref", "HEAD", old_default, cwd=folder)
    # This mechanical fix uses Lite, so the incoming model must configure that actual phase.
    incoming = config + 'models.lite = { model = "sonnet", effort = "medium" }\n'
    moved = _advance(environment, remote, "forge.toml", incoming)
    given = host.forge("work", ITEM, cwd=where)
    assert given.returncode == 0, given.stdout + given.stderr
    assert "Start it on sonnet at medium effort" in given.stdout
    assert repo.git("merge-base", moved, "HEAD", cwd=where) == moved
    assert (where / "forge.toml").read_text("utf-8") == incoming
    number = re.search(r"forge handback " + ITEM + r" --round (\d+) --subagent", given.stdout)[1]
    handed = host.forge("handback", ITEM, "--round", number, "--subagent", "w1",
                        input="Report: The current worker settings were used.")
    assert handed.returncode == 0, handed.stdout + handed.stderr


@pytest.mark.parametrize("entry", ["work", "land"])
def test_4_pending_ssh_build_returns_before_default_merge(client, monkeypatch, sdk_data, tmp_path, entry):
    environment, _, remote = client
    repo = environment.repo
    config = (repo.path / "forge.toml").read_text("utf-8")
    assert 'boxes = "ssh"' not in config
    config = config.replace('workers = "claude"', 'workers = "codex"\nboxes = "ssh"', 1)
    repo.git("switch", "-qc", "fix/enable-ssh")
    environment.commit(repo.path, ".factory/fixes/enable-ssh.json", json.dumps({
        "kind": "fix", "branch": "fix/enable-ssh", "status": "working",
        "why": "Enable SSH builds", "done_when": "The test repo can use SSH builds"}))
    environment.commit(repo.path, "forge.toml", config, "Enable SSH builds")
    _publish_default(repo, remote)
    repo.git("switch", "main")
    repo.git("merge", "--ff-only", "fix/enable-ssh")
    host, clone = setup_machine(repo, monkeypatch, sdk_data)

    made = repo.forge("fix", "start", "Recover a disconnected build", "--done",
                      "The remote commit returns before the default merge", "--slug", "recover-round")
    assert made.returncode == 0, made.stdout + made.stderr
    where = next(Path(line[9:]) for line in repo.git("worktree", "list", "--porcelain").splitlines()
                 if line.startswith("worktree ") and line.endswith("recover-round"))
    state_path = ".factory/fixes/recover-round.json"
    state = json.loads((where / state_path).read_text("utf-8"))
    state.update(status="fixing", tests="The previous close test failed.")
    environment.commit(where, state_path, json.dumps(state), "Keep the fix in its repair round")
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    (codex_home / "config.toml").write_text(
        f'[projects.{json.dumps(str(where))}]\ntrust_level = "trusted"\n', encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("STUB_CODEX_COMMIT", "1")
    monkeypatch.setenv("STUB_CODEX_TOUCH", "worker.txt")
    host.fail('done" && test')
    lost = repo.forge("work", "recover-round")
    assert lost.returncode == 1, lost.stdout + lost.stderr
    assert "cannot collect the build" in lost.stderr
    refs = host.git("-C", str(clone), "for-each-ref", "--format=%(refname)",
                    "refs/heads/forge-round").splitlines()
    assert len(refs) == 1
    remote_commit = host.git("-C", str(clone), "rev-parse", refs[0])
    assert host.git("-C", str(clone), "show", f"{refs[0]}:worker.txt") == "changed by the reader"

    moved_config = config.replace('boxes = "ssh"', 'boxes = "off"', 1)
    repo.git("switch", "-c", "fix/default-ahead")
    environment.commit(repo.path, ".factory/fixes/default-ahead.json", json.dumps({
        "kind": "fix", "branch": "fix/default-ahead", "status": "working",
        "why": "Advance the default", "done_when": "The default has moved ahead"}))
    (repo.path / "forge.toml").write_text(moved_config, encoding="utf-8")
    default = environment.commit(repo.path, "default-ahead.txt", "Default moved ahead\n",
                                "Advance the default while the host is disconnected")
    _publish_default(repo, remote)
    repo.git("switch", "main")
    repo.git("merge", "--ff-only", "fix/default-ahead")

    for command in ("close", "merge"):
        refused = repo.forge(command, "recover-round")
        assert refused.returncode == 1, refused.stdout + refused.stderr
        assert "still needs to be checked" in refused.stderr
        assert "Next: forge work recover-round" in refused.stderr

    if entry == "land":
        monkeypatch.delenv("STUB_CODEX_STATUS", raising=False)
        done = repo.forge("land", "recover-round")
        assert "Closing recover-round." in done.stdout + done.stderr
    else:
        done = repo.forge("work", "recover-round")
        assert done.returncode == 0, done.stdout + done.stderr

    repo.git("merge-base", "--is-ancestor", remote_commit, "HEAD", cwd=where)
    repo.git("merge-base", "--is-ancestor", default, "HEAD", cwd=where)
    assert (where / "worker.txt").read_text("utf-8") == "changed by the reader\n"
    assert repo.git("log", "--format=%H", "--", "worker.txt", cwd=where).splitlines() == [remote_commit]
