from contextlib import contextmanager, ExitStack
from copy import copy
import json
import os
import subprocess
import sys

import pytest

from conftest import FORGE_SHIM, machine_cores
from installed_release import installed_target_release, uv_no_index_config  # noqa: F401 -- pytest discovers the imported fixture here
from test_short_guide import client_guides  # noqa: F401 -- pytest discovers the imported fixture here
from test_ask_command import _install_agy_with_autoreview
from test_close import env  # noqa: F401 -- pytest discovers the imported fixture here
from test_codex_worker import NOW, _codex_repo, _sent, sdk_data  # noqa: F401 -- pytest discovers the imported fixture here
from test_land import ITEM, _fix
from test_round_notes import _provider_setup, _spawn_forge, _until
from test_ssh_read_round import _draft_story
from test_worker import install_claude

STORY = "FORGE-NOTES-1"
NOTE = 'Keep "this" focused.  No hurry!'


@contextmanager
def _turn(repo, monkeypatch, tmp_path, name, *args, provider="CODEX"):
    marker, release = tmp_path / name, tmp_path / f"{name}-release"
    if provider == "CODEX":
        monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "python -c \"print('tests passed')\"")
        monkeypatch.setenv("STUB_CODEX_WAIT_FOR", str(release))
        monkeypatch.setenv("STUB_CODEX_WAITING", str(marker))
    else:
        monkeypatch.setenv(f"STUB_{provider}_ROUNDNOTE_GATE", str(release))
        monkeypatch.setenv(f"STUB_{provider}_ROUNDNOTE_WAITING", str(marker))
    process, out, err = _spawn_forge(repo, tmp_path, name, *args)
    try:
        _until(lambda: marker.exists() or process.poll() is not None, name)
        assert marker.exists(), out.read_text("utf-8") + err.read_text("utf-8")
        yield
    finally:
        release.touch()
        try:
            process.wait(timeout=90)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=30)
            raise
    assert process.returncode == 0, out.read_text("utf-8") + err.read_text("utf-8")


@pytest.mark.platform
@pytest.mark.parametrize("kind", ["build", "fix", "read", "ask"])
def test_1_a_note_reaches_a_running_codex_turn(
        env, monkeypatch, tmp_path, sdk_data, claude_session, kind):
    repo = env.repo
    _, log = _codex_repo(repo, monkeypatch, sdk_data, start_task=kind == "build")
    owner = copy(repo)
    item = "BOARD/PAGE"
    if kind == "fix":
        _fix(env)
        item = ITEM
    elif kind == "read":
        item = "LOCAL"
        owner.path = _draft_story(repo, item)
        monkeypatch.setenv("STUB_CODEX_TEXT", "1. Advisory: Check the wording.")
    elif kind == "ask":
        item = "ask"
        machine_cores(repo, 16)
    command = ("ask", "Local question") if kind == "ask" else (
        "read" if kind == "read" else "work", item)
    folder = repo.path / ".git" / "forge"
    with ExitStack() as stack:
        if kind == "ask":
            other = copy(repo)
            other.path = tmp_path / "linked"
            repo.git("worktree", "add", "-q", "--detach", str(other.path))
            stack.enter_context(_turn(other, monkeypatch, tmp_path, "remote", "ask", "Other question"))
            [other_log] = folder.glob("work-ask-*.log")
        stack.enter_context(_turn(owner, monkeypatch, tmp_path, "active", *command))
        result = repo.forge("note", item, NOTE)
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"Codex received the note for {item}." in result.stdout
    [steer] = _sent(log, "turn/steer")
    turns = _sent(log, "turn/start")
    assert len(turns) == (2 if kind == "ask" else 1)
    assert steer["threadId"] == turns[-1]["threadId"]
    assert steer["expectedTurnId"] == "turn-stub-1"
    assert [part["text"] for part in steer["input"]] == [NOTE]
    if kind == "ask":
        assert json.dumps(NOTE) not in other_log.read_text("utf-8")
        [work_log] = set(folder.glob("work-ask-*.log")) - {other_log}
    else:
        work_log = folder / f"work-{item.replace('/', '-')}.log"
    [receipt] = [json.loads(line) for line in work_log.read_text("utf-8").splitlines()
                 if json.dumps(NOTE) in line]
    assert receipt["note"] == NOTE and receipt["turn"] == steer["expectedTurnId"]


@pytest.mark.platform
@pytest.mark.parametrize("case", ["items", "build", "Claude", "Gemini"])
def test_3_forge_note_refuses_with_the_next_step(
        env, monkeypatch, tmp_path, sdk_data, claude_session, case):
    repo = env.repo

    def refused(item, reason, step="forge next", text=NOTE):
        result = repo.forge("note", item, text)
        assert result.returncode == 1, result.stdout + result.stderr
        assert reason.lower() in result.stderr.lower(), result.stderr
        assert f"Next: {step}" in result.stderr, result.stderr

    ask = 'forge ask "<text>"'
    work = f'forge work {ITEM} --note "<text>"'
    if case == "build":
        _, log = _provider_setup("antigravity", env, monkeypatch, sdk_data, tmp_path)
        _fix(env)
        monkeypatch.setenv("STUB_AGY_COMMIT", "1")
        with _turn(repo, monkeypatch, tmp_path, "builder", "work", ITEM, provider="AGY"):
            refused(ITEM, "Gemini cannot take a note", work)
        again = repo.forge("work", ITEM)
        assert again.returncode == 0, again.stdout + again.stderr
        rows = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
        prompts = [row["params"]["prompt"] for row in rows if row.get("method") == "session/prompt"]
        assert len(prompts) == 2
        assert all(NOTE not in part["text"] for prompt in prompts for part in prompt)
        refused(ITEM, "no running turn")
    elif case in ("Claude", "Gemini"):
        _codex_repo(repo, monkeypatch, sdk_data, start_task=False)
        if case == "Claude":
            install_claude(repo, worker=True)
            model, provider = "claude-haiku-5-5", "CLAUDE"
        else:
            _install_agy_with_autoreview(repo, monkeypatch)
            model, provider = "gemini-4-neon", "AGY"
        with _turn(repo, monkeypatch, tmp_path, "question", "ask", "Why?", "--model", model,
                   provider=provider):
            refused("ask", f"{case} cannot take a note", ask)
    else:
        refused(ITEM, "The note text is empty", 'forge note <item> "<text>"', "  ")
        refused("../bad", "Invalid item")
        refused("nonsense", "no running turn")
        history = repo.path / ".git/forge/events.jsonl"
        history.parent.mkdir(exist_ok=True)

        def start(item, kind, **fields):
            return dict(id=item, item=item, kind=kind, event="run start", family="codex",
                        process={"pid": os.getpid()}, at=NOW, round=1, **fields)

        def events(*rows):
            history.write_text("".join(json.dumps(row) + "\n" for row in rows), "utf-8")

        events(start(ITEM, "review"))
        refused(ITEM, "review tool")
        events(start(ITEM, "work"))
        refused(ITEM, "no live note channel", work)
        events(start(ITEM, "work"), dict(event="progress", id="waiting", item=ITEM, at=NOW,
                                         run_id=ITEM, retry_at="2099-01-01T00:00:00Z"))
        refused(ITEM, "between attempts", work)
        events(*(start(name, "ask", checkout=repo.path.resolve().as_posix())
                 for name in ("ask-one", "ask-two")))
        refused("ask", "More than one", "Wait until only one remains.")
        refused("ask-one", "no running turn")
        events(start("ask-old", "ask"))
        refused("ask", "cannot identify", ask)



@pytest.mark.platform
def test_4_new_and_existing_repos_get_forge_note(repo, client_guides, installed_target_release, tmp_path, monkeypatch):
    client, guides = client_guides

    def check_note():
        help_result = repo.forge("note", "--help", cwd=client)
        assert help_result.returncode == 0, help_result.stderr
        assert "Codex" in help_result.stdout
        for guide in guides:
            text = guide.read_text("utf-8")
            assert 'forge note <item> "<text>"' in text and 'forge note ask "<text>"' in text
            assert 'forge work <item> --note "<text>"' in text and 'forge ask "<text>"' in text

    check_note()
    for guide in guides:
        guide.write_text("Earlier guide without live notes.\n", encoding="utf-8")
    repo.git("switch", "-qc", "fix/update-guides", cwd=client)
    # Run sync from the installed wheel with its matching UI package available offline.
    monkeypatch.setenv("UV_CONFIG_FILE", uv_no_index_config(tmp_path))
    monkeypatch.setenv("UV_FIND_LINKS", str(installed_target_release["feed"]))
    (repo.bin / "forge").write_text(
        FORGE_SHIM.format(python=sys.executable, src=str(installed_target_release["site"])), "utf-8")
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    check_note()
