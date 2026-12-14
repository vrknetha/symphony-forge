"""A started story is written, read, answered and left for human approval by the runner.

Test audit: protects the runner's command-boundary planning loop and its approval notice.
A regression could skip a plan step, repeat a finished step, lose an edit after a killed turn,
or approve/start work before a person approves. Closest: test_runner_moves_approved_work_to_merge
proves detached runner lifecycle after approval; test_codex_reader proves a direct read. Neither
proves background planning. New test; no production seam is needed; model output is stubbed at the
provider edge while assertions inspect committed files and real Forge commands.
"""
from __future__ import annotations

import json
import os
import signal
from pathlib import Path

import pytest

from conftest import _install
from test_antigravity_build import install_agy
from test_close import env  # noqa: F401
from test_codex_worker import _sent, sdk_data  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    _install_multi_gh,
    _lock_is_free,
    _install_process_tracker,
    _runner_lock,
    _runner_exited,
    _wait_for,
    runner_cleanup,
    _approve,
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier, _notices
from test_start_sorts_ideas import _plan
from test_story import DOC, approved_constitution, worktree
from test_tools_session_hold import Session

STORY = "FORGE-PLANQUEUE-1"
READ_NOTE = (
    "1. Blocking: The task needs an observable outcome.\n"
    "   Case: normal use - The builder cannot tell when the change is complete.\n"
    "   Gain 4, Work 1, Harm 2\n"
)


def _plan_stub(land, *, bin_dir: Path | None = None) -> Path:
    """Make the installed Claude SDK stub act on the actual plan prompt and checkout."""
    bin_dir = bin_dir or land.repo.bin
    module = bin_dir / "claude_agent_sdk" / "__init__.py"
    original = module.read_text(encoding="utf-8")
    original = original.replace(
        'if options.permission_mode != "plan" and not int(os.environ.get("STUB_CLAUDE_EXIT", "0")):',
        'if (options.permission_mode != "plan" and not int(os.environ.get("STUB_CLAUDE_EXIT", "0"))\n'
        '        and not prompt.startswith(("Write the plan for ", "Answer the cold read for "))):',
    )
    marker = '    yield AssistantMessage([TextBlock("SDK worker output")], options.model)\n'
    injected = r'''    result = os.environ.get("STUB_CLAUDE_RESULT", "stub claude: built it\n")
    plan_turns = here / "plan-turns.jsonl"
    if "Write the plan for " in prompt or "Answer the cold read for " in prompt:
        key = prompt.split()[4 if prompt.startswith("Write the plan for ") else 5].rstrip(".")
        plan_before = (Path("plans") / f"{key}.md").read_text("utf-8")
        with plan_turns.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"prompt": prompt, "cwd": os.getcwd(),
                                  "step": prompt.splitlines()[0], "pid": os.getpid(),
                                  "plan_before": plan_before}) + "\n")
    if prompt.startswith("Write the plan for "):
        key = prompt.split()[4].rstrip(".")
        plan = Path("plans") / f"{key}.md"
        before = plan.read_text("utf-8")
        intake_marker = "<!-- Update the tasks and evidence for the added idea. -->"
        if intake_marker in before:
            plan.write_text(before.replace(intake_marker, "").replace(
                "A readable basket screen | 1 |", "A readable basket screen | 1, 2 |"), "utf-8")
            yield ResultMessage(session_id=session, result="Plan updated.")
            return
        if os.environ.get("STUB_PLAN_HOLD") and not (here / "plan-held").exists():
            plan.write_text("# Change small basket screen spacing\n<!-- interrupted -->\n", "utf-8")
            (here / "plan-held").write_text("held\n", "utf-8")
            while not (here / "plan-release").exists():
                await asyncio.sleep(0.02)
            before = plan.read_text("utf-8")
        title = before.splitlines()[0].removeprefix("# ").strip()
        person_line = next((line for line in before.splitlines() if line.startswith("Person added:")), "")
        planned = (
            f"# {title}\n\n1 part · Risks: none · New moving parts: none\n\n"
            "## What changes for you\n\n"
            "- The basket screen spacing is clear. (Source: the owner's request)\n\n"
            "Design: none (small spacing change, with no new screen or flow)\n\n"
            "## Why\n\nPeople need a clear basket screen.\n\n"
            "## Done when\n\n1. **People can read the basket screen.**\n\n"
            "## Risks\n\nRisks: none\n\n## For the builders\n\n"
            "### Done-when details\n\n1. Verify the screen's readable spacing.\n\n"
            "## Tasks\n\n"
            "| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |\n"
            "|---|---|---|---|---|---|---|---|---|\n"
            f"| {key} | Adjust spacing | A readable basket screen | 1 | `basket.css` | `tests/test_runner_plans_a_story_to_approval.py` | | yes | |\n\n"
            "New moving parts: none\n\n## Notes\n\n"
            + (person_line + "\n\n" if person_line else "")
            + "Writer choices: used one end-to-end task.\n")
        if "### Question for the owner\n" in before:
            owner_reply = before.partition("### Question for the owner\n")[2]
            owner_reply = owner_reply.split("\n### ", 1)[0].strip()
            planned += f"\n### Question for the owner\n\n{owner_reply}\n"
        plan.write_text(planned, encoding="utf-8")
        if os.environ.get("STUB_PLAN_QUESTION") and "### Question for the owner\n" not in before:
            with plan.open("a", encoding="utf-8") as out:
                out.write("\n### Question for the owner\n\nWhich parser should the plan use?\n")
            result = "Question: Which parser should the plan use?"
    elif prompt.startswith("Answer the cold read for "):
        key = prompt.split()[5].rstrip(".")
        notes = Path("plans") / f"{key}.read.md"
        content = notes.read_text("utf-8")
        lines = content.splitlines()
        score_line = next(index for index in range(len(lines) - 1, -1, -1)
                          if lines[index].strip().startswith("Gain "))
        lines.insert(score_line + 1, "   Disposition: keep The plan now states the observable outcome.")
        notes.write_text("\n".join(lines) + "\n", "utf-8")
        plan = Path("plans") / f"{key}.md"
        content = plan.read_text("utf-8")
        plan.write_text(content.rstrip() + "\n\nChoices made while answering notes:\n- Kept one task and named its outcome.\n", "utf-8")
    elif "Worker brief" in prompt:
        result = "Question: Should the owner choose the task's implementation detail?"
    if options.permission_mode == "plan":
        sequence = here / "reader-sequence.json"
        if sequence.exists():
            sequences = json.loads(sequence.read_text("utf-8"))
            key = os.getcwd()
            count_path = here / f"reader-count-{Path(key).name}.json"
            count = json.loads(count_path.read_text("utf-8")) if count_path.exists() else 0
            selected = sequences.get(key, ["No findings."])
            result = selected[min(count, len(selected) - 1)]
            count_path.write_text(json.dumps(count + 1), encoding="utf-8")
'''
    assert marker in original
    final = ('    yield ResultMessage(session_id=session, result=os.environ.get(\n'
             '        "STUB_CLAUDE_RESULT", "stub claude: built it\\n"))')
    assert final in original
    original = original.replace(final, '    yield ResultMessage(session_id=session, result=result)')
    module.write_text(original.replace(marker, injected + marker), encoding="utf-8")
    return bin_dir


def _reader_sequence(bin_dir: Path, folder: Path, outputs: list[str]) -> None:
    path = bin_dir / "reader-sequence.json"
    data = json.loads(path.read_text("utf-8")) if path.exists() else {}
    data[str(folder)] = outputs
    path.write_text(json.dumps(data), encoding="utf-8")


def _reader_count(bin_dir: Path, folder: Path) -> int:
    path = bin_dir / f"reader-count-{folder.name}.json"
    return json.loads(path.read_text("utf-8")) if path.exists() else 0


def _runner_pids(tmp_path: Path) -> list[int]:
    path = tmp_path / "runner-spawns.jsonl"
    if not path.exists():
        return []
    return [json.loads(line)["pid"] for line in path.read_text("utf-8").splitlines() if line.strip()]


def _process_running(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
        if not handle:
            error = ctypes.get_last_error()
            if error == 87:  # ERROR_INVALID_PARAMETER: no process with that PID
                return False
            raise ctypes.WinError(error)
        try:
            result = kernel.WaitForSingleObject(handle, 0)
            if result == 0xFFFFFFFF:  # WAIT_FAILED
                raise ctypes.WinError(ctypes.get_last_error())
            return result == 0x102  # WAIT_TIMEOUT: still running
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


@pytest.mark.platform
def test_6_antigravity_plans_and_answers_with_the_other_tool(land, tmp_path, monkeypatch, sdk_data):
    approved_constitution(land.repo)
    _install_multi_gh(land, tmp_path)
    _install_process_tracker(land, tmp_path)
    _agent(land, 'tools = "both"\n')
    settings = (land.repo.path / "forge.toml").read_text("utf-8")
    land.commit(land.repo.path, "forge.toml", settings.replace('workers = "claude"', 'workers = "antigravity"'))
    land.repo.git("push", "-q", "origin", "main")
    _install_notifier(land)
    bin_dir = land.repo.bin
    log = install_agy(land.repo, monkeypatch)
    stub = bin_dir / "agy"
    marker = '    elif method == "session/prompt":\n'
    plan = DOC.replace(next(line for line in DOC.splitlines() if line.startswith("Design:")),
                       "Design: none (existing basket spacing)")
    script = f"""        prompt = params["prompt"][0]["text"]
        if prompt.startswith("Write the plan for PLAN."):
            Path("plans/PLAN.md").write_text({plan!r}, encoding="utf-8")
        elif prompt.startswith("Answer the cold read for PLAN."):
            notes = Path("plans/PLAN.read.md")
            notes.write_text(notes.read_text("utf-8").rstrip() + "\\n   Disposition: keep Clarified the outcome.\\n", encoding="utf-8")
            with Path("plans/PLAN.md").open("a", encoding="utf-8") as out:
                out.write("\\nChoices made while answering notes:\\n- Kept the basket flow.\\n")
        update(sessionUpdate="agent_message_chunk", content={{"type": "text", "text": "Plan saved."}})
        send(id=identifier, result={{"stopReason": "end_turn"}})
        continue
"""
    stub.write_text(stub.read_text("utf-8").replace(marker, marker + script), encoding="utf-8")
    reader = (Path(__file__).parent / "stubs/codex-app-server").read_text("utf-8")
    marker = '    item = {"type": "agentMessage",'
    assert marker in reader, "Codex stub no longer has the expected reply insertion point"
    reader = reader.replace(marker, f'''    plan = pathlib.Path(os.environ["STUB_PLAN_PATH"])
    os.environ["STUB_CODEX_TEXT"] = "No findings.\\n" if "Kept the basket flow." in plan.read_text("utf-8") else {READ_NOTE!r}
''' + marker, 1)
    _install(bin_dir, "codex-app-server", reader)
    monkeypatch.setenv("CODEX_BIN", str(bin_dir / ("codex-app-server.cmd" if os.name == "nt" else "codex-app-server")))
    monkeypatch.setenv("XDG_DATA_HOME", str(sdk_data))
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    (codex_home / "config.toml").write_text(
        f'[projects.{json.dumps(str(land.repo.path))}]\ntrust_level = "trusted"\n', encoding="utf-8")
    made = land.repo.forge("story", "new", "PLAN", "Save baskets")
    assert made.returncode == 0, made.stdout + made.stderr
    folder = worktree(land.repo, "story/PLAN")
    monkeypatch.setenv("STUB_PLAN_PATH", str(folder / "plans/PLAN.md"))
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
    land.repo.forge("next")
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60)
    assert log.exists(), (land.repo.path / ".git/forge/runner.log").read_text("utf-8")
    prompts = [entry["params"]["prompt"][0]["text"].splitlines()[0] for entry in
               map(json.loads, log.read_text("utf-8").splitlines()) if entry.get("method") == "session/prompt"]
    assert prompts == ["Write the plan for PLAN.", "Answer the cold read for PLAN."]
    assert len(_sent(bin_dir / "codex-app-server.jsonl", "turn/start")) == 2
    notes = (folder / "plans/PLAN.read.md").read_text("utf-8")
    assert "Disposition: keep Clarified the outcome." in notes and "No findings." in notes


@pytest.mark.platform
@pytest.mark.parametrize("source", ["dirty", "promoted", "renewed", "owner_answer"])
def test_5_runner_resumes_planning_after_a_committed_change(
    source, land, tmp_path, monkeypatch, claude_payload,
):
    approved_constitution(land.repo)
    _install_multi_gh(land, tmp_path)
    _install_process_tracker(land, tmp_path)
    _agent(land, 'tools = "claude"\n')
    notices = _install_notifier(land)
    bin_dir = _plan_stub(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    command = ["story", "new", "PLAN", "Change small basket screen spacing"]
    if source == "promoted":
        land.commit(land.repo.path, "plans/roadmap.json", '{"items":[{"key":"PLAN"}]}\n')
        fix = tmp_path / "repo-fix-keep-baskets"
        land.repo.git("worktree", "add", "-q", "-b", "fix/keep-baskets", str(fix), "main")
        land.commit(fix, ".factory/fixes/keep-baskets.json",
                    '{"why":"Baskets get lost","done_when":"A basket survives signing out"}\n')
        land.commit(fix, "basket.py", "SAVED = True\n")
        command = ["story", "new", "PLAN", "--from-fix", "keep-baskets"]
    if source == "owner_answer":
        monkeypatch.setenv("STUB_PLAN_QUESTION", "1")
    made = land.repo.forge(*command)
    assert made.returncode == 0, made.stdout + made.stderr
    folder = worktree(land.repo, "story/PLAN")
    doc = folder / "plans/PLAN.md"
    turns = bin_dir / "plan-turns.jsonl"
    if source == "promoted":
        assert "| SPEC |" in doc.read_text("utf-8") and "<!--" in doc.read_text("utf-8")

    def wake(until=lambda: True):
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        result = land.repo.forge("next")
        assert result.returncode == 0, result.stdout + result.stderr
        _wait_for(until, timeout=60,
                  detail=lambda: (land.repo.path / ".git/forge/runner.log").read_text("utf-8"))
        _wait_for(lambda: _runner_exited(tmp_path), timeout=60)

    if source == "dirty":
        edit = doc.read_text("utf-8") + "\nPerson added: Keep this edit.\n"
        doc.write_text(edit, encoding="utf-8")
        for _ in range(2):
            wake(lambda: (land.repo.path / ".git/forge/plan-PLAN.lock").exists())
            assert not turns.exists() and not _notices(notices)
            assert doc.read_text("utf-8") == edit
        land.commit(folder, "plans/PLAN.md", edit)

    _reader_sequence(bin_dir, folder, ["No findings.\n",
                                       READ_NOTE.replace("Gain 4, Work 1, Harm 2", "Gain 5, Work 1, Harm 3"),
                                       "No findings.\n"])
    wake(turns.exists)
    assert turns.exists(), (land.repo.path / ".git/forge/runner.log").read_text("utf-8")
    assert "<!--" not in doc.read_text("utf-8")
    if source == "dirty":
        assert "Person added: Keep this edit." in doc.read_text("utf-8")
    if source == "owner_answer":
        question = "Which parser should the plan use?"
        monkeypatch.setenv("FORGE_NO_RUNNER", "1")

        def board_questions():
            board = land.repo.forge("board", "--json")
            assert board.returncode == 0, board.stderr
            return [entry.get("question") for entry in json.loads(board.stdout)["team"]["needs_you"]]

        content = doc.read_text("utf-8")
        assert f"### Question for the owner\n\n{question}" in content
        assert question in board_questions()
        answer = content.replace(f"### Question for the owner\n\n{question}",
                                 f"### Question for the owner\n\n{question}\n\nUse the existing parser.")
        doc.write_text(answer, encoding="utf-8")
        land.repo.git("add", "plans/PLAN.md", ".factory/stories/PLAN/story.json", cwd=folder)
        land.repo.git("commit", "-q", "-m", "Answer the plan question", cwd=folder)
        assert question not in board_questions()  # Refresh before the runner sees the commit.
        state_path = folder / ".factory/stories/PLAN/story.json"
        wake(lambda: json.loads(state_path.read_text("utf-8"))["human_touches"] == 1)
        assert json.loads(state_path.read_text("utf-8"))["human_touches"] == 1
        wake()
        assert json.loads(state_path.read_text("utf-8"))["human_touches"] == 1
        assert "### Owner's answer" in doc.read_text("utf-8")
    if source == "renewed":
        monkeypatch.setenv("FORGE_NO_RUNNER", "1")
        _approve(land, folder, doc.read_text("utf-8"), claude_payload, monkeypatch)
        monkeypatch.setenv("CLAUDE_SESSION_ID", "intake-session")
        owner = Session(land.repo, tmp_path / "intake-host", "claude-intake-session")
        try:
            offered = owner.forge("start", "Share saved baskets")
            assert offered.returncode == 0, offered.stdout + offered.stderr
            turn = json.loads(offered.stdout)
            joined = owner.forge("handback", turn["target"], "--round", str(turn["round"]),
                                 "--subagent", "idea-explorer", "--text", _plan("PLAN"))
        finally:
            owner.close()
        assert joined.returncode == 0, joined.stdout + joined.stderr
        assert "Added the idea to the story PLAN" in joined.stdout
        notes = folder / "plans/PLAN.read.md"
        wake(lambda: "## Round 2" in notes.read_text("utf-8"))
        steps = [json.loads(line)["step"] for line in turns.read_text("utf-8").splitlines()]
        assert steps == ["Write the plan for PLAN.", "Write the plan for PLAN."]
        second_round = notes.read_text("utf-8").split("## Round 2", 1)[1]
        assert "Harm 3" in second_round
        assert "Disposition:" not in second_round


@pytest.mark.platform
def test_1_runner_plans_a_started_story_to_approval(land, tmp_path, monkeypatch, claude_payload, fake_clock):
    approved_constitution(land.repo)
    _install_multi_gh(land, tmp_path)
    _install_process_tracker(land, tmp_path)
    _agent(land, 'tools = "claude"\n')
    notice_log = _install_notifier(land)
    bin_dir = _plan_stub(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")

    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    made = land.repo.forge("story", "new", "PLAN", "Change small basket screen spacing")
    assert made.returncode == 0, made.stdout + made.stderr
    folder = tmp_path / "repo-story-PLAN"
    _reader_sequence(bin_dir, folder, [READ_NOTE, "No findings.\n"])
    prior_runners = _runner_pids(tmp_path)
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
    woke = land.repo.forge("next")
    assert woke.returncode == 0, woke.stdout + woke.stderr

    _wait_for(lambda: len(_runner_pids(tmp_path)) > len(prior_runners), timeout=20)
    _wait_for(lambda: _reader_count(bin_dir, folder) == 2 and
              (folder / "plans/PLAN.read.md").is_file(), timeout=90)
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60)
    assert (folder / "plans/PLAN.read.md").is_file(), (
        land.repo.path / ".git/forge/runner.log"
    ).read_text("utf-8")
    plan = (folder / "plans/PLAN.md").read_text("utf-8")
    notes = (folder / "plans/PLAN.read.md").read_text("utf-8")
    state = json.loads((folder / ".factory/stories/PLAN/story.json").read_text("utf-8"))
    assert "<!--" not in plan and "<Evidence," not in plan
    assert "Design: none (small spacing change, with no new screen or flow)" in plan
    assert "| PLAN | Adjust spacing |" in plan
    assert "Choices made while answering notes:" in plan
    assert "Disposition: keep The plan now states the observable outcome." in notes
    assert "No findings." in notes and not state.get("approval")
    # Check what each provider turn received. A revised plan uses a separate prompt.
    turns = [json.loads(line) for line in (bin_dir / "plan-turns.jsonl").read_text("utf-8").splitlines()]
    assert [turn["step"] for turn in turns] == [
        "Write the plan for PLAN.", "Answer the cold read for PLAN.",
    ]
    sizing = (
        "one demonstrable outcome", "1–3 short Done-when lines",
        "4–8 hand-edited production files", "generated migrations, snapshots and Forge records",
    )
    for turn in turns:
        prompt = " ".join(turn["prompt"].split())
        for instruction in (*sizing, "250 new hand-written test lines", "can share setup",
                            "already prove the same behaviour"):
            assert instruction in prompt, (turn["step"], instruction)
    reads = [json.loads(line)["prompt"] for line in
             (bin_dir / "claude-calls.jsonl").read_text("utf-8").splitlines()]
    assert len(reads) == 2
    for read in reads:
        prompt = " ".join(read.split())
        assert "even when they fit in one Done-when line" in prompt
        assert "name the separate outcomes and suggest a split" in prompt
        assert "give advice when size alone is the concern" in prompt
    for instruction in sizing:
        assert instruction in " ".join(reads[0].split()), instruction
    first_read = land.repo.git(
        "log", "-1", "--format=%H", "--grep=^Save the cold read of PLAN$", cwd=folder
    )
    assert first_read
    assert set(land.repo.git("show", "--format=", "--name-only", first_read, cwd=folder).splitlines()) == {
        ".factory/stories/PLAN/story.json", "plans/PLAN.read.md",
    }
    task_folder = tmp_path / "repo-PLAN-PLAN"
    assert not task_folder.exists()

    notices = _notices(notice_log)
    assert len(notices) == 1, notices
    title = " ".join(notices[0])
    assert f"{land.repo.path.name}: Change small basket screen spacing" in title, title
    assert "ready" in title.lower(), title

    # A fresh wake and a repeated idle pass do not rerun finished turns or notify again.
    turns_before = len((bin_dir / "plan-turns.jsonl").read_text("utf-8").splitlines())
    calls_before = len((bin_dir / "claude-sdk-calls.jsonl").read_text("utf-8").splitlines())
    prior_runners = _runner_pids(tmp_path)
    again = land.repo.forge("next")
    assert again.returncode == 0, again.stdout + again.stderr
    _wait_for(lambda: len(_runner_pids(tmp_path)) > len(prior_runners), timeout=20)
    idle_pid = _runner_pids(tmp_path)[-1]
    _wait_for(lambda: not _process_running(idle_pid) and _runner_exited(tmp_path))
    assert len(_notices(notice_log)) == len(notices)
    assert len((bin_dir / "plan-turns.jsonl").read_text("utf-8").splitlines()) == turns_before
    assert len((bin_dir / "claude-sdk-calls.jsonl").read_text("utf-8").splitlines()) == calls_before

    # Carry a day of fake time into a fresh runner's wall clock as well as its monotonic clock.
    if os.name != "nt":
        with (tmp_path / "clock/sitecustomize.py").open("a", encoding="utf-8") as startup:
            startup.write("\nwall = time.time\ntime.time = lambda: wall() + 86400 + float(offset.read_text())\n")
        prior_runners = _runner_pids(tmp_path)
        assert land.repo.forge("next").returncode == 0
        _wait_for(lambda: len(_runner_pids(tmp_path)) > len(prior_runners)
                  and not _process_running(_runner_pids(tmp_path)[-1]) and _runner_exited(tmp_path))
        assert len(_notices(notice_log)) == 2
        assert "ready for your approval" in " ".join(_notices(notice_log)[-1])

    assert not task_folder.exists()
    _approve(land, folder, plan, claude_payload, monkeypatch)
    assert json.loads((folder / ".factory/stories/PLAN/story.json").read_text("utf-8")).get("approval")
    _wait_for(task_folder.is_dir, timeout=45)
    # The worker asks its owner a question so this crossing proof does not run an unrelated build.
    _wait_for(lambda: _runner_exited(tmp_path), timeout=45)
    assert not any("ready for your approval" in " ".join(args) for args in _notices(notice_log)[2:])


@pytest.mark.platform
def test_4_runner_restarts_a_killed_plan_write_and_keeps_a_person_edit(land, tmp_path, monkeypatch):
    approved_constitution(land.repo)
    _install_multi_gh(land, tmp_path)
    _install_process_tracker(land, tmp_path)
    _agent(land, 'tools = "claude"\n')
    notice_log = _install_notifier(land)
    bin_dir = _plan_stub(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("STUB_PLAN_HOLD", "1")
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    made = land.repo.forge("story", "new", "RESTART", "Change small basket screen spacing")
    assert made.returncode == 0, made.stdout + made.stderr
    folder = tmp_path / "repo-story-RESTART"
    _reader_sequence(bin_dir, folder, ["No findings.\n"])

    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
    prior_runners = _runner_pids(tmp_path)
    woke = land.repo.forge("next")
    assert woke.returncode == 0, woke.stdout + woke.stderr
    _wait_for(lambda: len(_runner_pids(tmp_path)) > len(prior_runners), timeout=20)
    held = bin_dir / "plan-held"
    _wait_for(lambda: held.exists(), timeout=45)
    turns = bin_dir / "plan-turns.jsonl"
    first_turn = json.loads(turns.read_text("utf-8").splitlines()[0])
    runner_info = json.loads((tmp_path / "config/forge/runner.json").read_text("utf-8"))
    runner_pid = runner_info["pid"]
    writer_pid = first_turn["pid"]
    assert runner_pid != writer_pid
    if os.name == "nt":
        import subprocess
        subprocess.run(["taskkill", "/F", "/PID", str(runner_pid)], capture_output=True, timeout=10)
        subprocess.run(["taskkill", "/F", "/PID", str(writer_pid)], capture_output=True, timeout=10)
    else:
        os.kill(runner_pid, signal.SIGKILL)
        os.kill(writer_pid, signal.SIGKILL)

    common_dir = Path(land.repo.git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=folder))
    _wait_for(lambda: _lock_is_free(_runner_lock(tmp_path)), timeout=15)
    _wait_for(lambda: _lock_is_free(common_dir / "forge/plan-RESTART.lock"), timeout=15)

    doc = folder / "plans/RESTART.md"
    _wait_for(lambda: doc.is_file(), timeout=15)
    partial = doc.read_text("utf-8")
    assert "<!-- interrupted -->" in partial
    doc.write_text(partial + "Person added: Keep this edit.\n", encoding="utf-8")
    monkeypatch.delenv("STUB_PLAN_HOLD", raising=False)

    prior_runners = _runner_pids(tmp_path)
    resumed = land.repo.forge("next")
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    _wait_for(lambda: len(_runner_pids(tmp_path)) > len(prior_runners), timeout=20)
    _wait_for(lambda: len(turns.read_text("utf-8").splitlines()) >= 2, timeout=45)
    turn_rows = [json.loads(line) for line in turns.read_text("utf-8").splitlines()]
    assert [turn["step"] for turn in turn_rows] == [
        "Write the plan for RESTART.", "Write the plan for RESTART.",
    ], turn_rows
    second_turn = turn_rows[1]
    assert "<!-- interrupted -->" in second_turn["plan_before"]
    assert "Person added: Keep this edit." in second_turn["plan_before"]
    _wait_for(lambda: "Person added: Keep this edit." in doc.read_text("utf-8"), timeout=45)
    _wait_for(lambda: _reader_count(bin_dir, folder) == 1 and
              (folder / "plans/RESTART.read.md").is_file(), timeout=60)
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60)
    finished = doc.read_text("utf-8")
    assert "<!--" not in finished and "<Evidence," not in finished
    assert finished.count("| RESTART | Adjust spacing |") == 1
    assert "Person added: Keep this edit." in land.repo.git("show", "HEAD:plans/RESTART.md", cwd=folder)
    assert _reader_count(bin_dir, folder) == 1
    assert land.repo.git("status", "--porcelain", cwd=folder) == ""
    assert json.loads((folder / ".factory/stories/RESTART/story.json").read_text("utf-8")).get("approval") is None
    notices = _notices(notice_log)
    assert len(notices) == 1 and "ready" in " ".join(notices[0]).lower()
