from __future__ import annotations

import json

import pytest

from test_close import env, finding, report  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    TWO_PART_PLAN,
    _approve,
    _human_merge,
    _install_multi_gh,
    _runner_exited,
    _runner_log,
    _setup_two_part_story,
    _wait_for,
    runner_cleanup,
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier, _notices
from test_worker import calls as claude_calls

STORY = "FORGE-RUNNER-2"
ONE_PART_PLAN = TWO_PART_PLAN.replace(
    "- First part lands, then second part lands.", "- First part lands."
).replace(
    "2. Second part is done.\n", ""
).replace(
    "| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | |\n", ""
)
ANSWER_PROMPT = "Answer one Forge builder question from checked sources."
DEFAULT_QUESTION = "Question: Which file is in task ONE's Scope?"


def _configure_ask(land, *, merge: str = "agent", extra: str = "") -> None:
    _agent(land, f'merge = "{merge}"\n{extra}[models.ask]\n'
           'model = "claude-haiku-5-5"\neffort = "high"\n')


def _patch_question_worker(land) -> None:
    """Make the SDK stub ask on the first requested turns and return a controlled answer."""
    module = land.repo.bin / "claude_agent_sdk" / "__init__.py"
    original = module.read_text(encoding="utf-8")
    worker_commit = '        Path(f"work-{done + 1}.txt").write_text("worked\\n", encoding="utf-8")\n'
    size_question = (
        "Question: Allow this fix to change these code files: a.py, b.py, c.py, d.py, e.py, f.py?\n"
        'The coordinator can record the choice with forge fix allow-large "reason".'
    )
    question = (
        '        if "size-fix" in os.getcwd() and os.environ.get("STUB_SIZE_QUESTION"):\n'
        f'            yield ResultMessage(session_id=session, result={size_question!r})\n'
        '            return\n'
        '        if "repo-SHOP-1-ONE" in os.getcwd():\n'
        '            counter = Path(__file__).resolve().parent.parent / "builder-question-count"\n'
        '            count = int(counter.read_text("utf-8")) + 1 if counter.exists() else 1\n'
        '            counter.write_text(str(count), encoding="utf-8")\n'
        '            if count <= int(os.environ.get("STUB_QUESTION_LIMIT", "1")):\n'
        '                yield ResultMessage(session_id=session, result=os.environ.get(\n'
        f'                    "STUB_QUESTION", {DEFAULT_QUESTION!r}))\n'
        '                if os.environ.get("STUB_REMOVE_ASKER"):\n'
        '                    marker = (Path(os.environ["XDG_DATA_HOME"]) / "forge/claude-sdk/"\n'
        '                              / "claude-agent-sdk-0.2.187/forge-sdk-ready")\n'
        '                    marker.unlink(missing_ok=True)\n'
        '                return\n'
        + worker_commit
    )
    assert worker_commit in original
    original = original.replace(worker_commit, question, 1)
    original_result = (
        '    yield ResultMessage(session_id=session, result=os.environ.get(\n'
        '        "STUB_CLAUDE_RESULT", "stub claude: built it\\n"))\n'
    )
    default_answer = "ANSWER: Task ONE's Scope is one.txt.\nSource: plans/SHOP-1.md"
    answer_result = (
        '    result = (os.environ.get("STUB_AUTO_ANSWER",\n'
        f'                          {default_answer!r})\n'
        '              if options.permission_mode == "plan" and prompt.startswith(\n'
        f'                  {ANSWER_PROMPT!r})\n'
        '              else os.environ.get("STUB_CLAUDE_RESULT", "stub claude: built it\\n"))\n'
        '    yield ResultMessage(session_id=session, result=result)\n'
    )
    assert original_result in original
    module.write_text(original.replace(original_result, answer_result, 1), encoding="utf-8")


def _events(land) -> list[dict]:
    path = land.repo.path / ".git" / "forge" / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _answer_runs(events: list[dict]) -> list[dict]:
    # Builder answers now have their own run kind, distinct from cold reads.
    return [event for event in events if event.get("event") == "run start"
            and event.get("kind") == "ask" and event.get("item", "").startswith("ask-")]


def _owner_notices(log, question: str) -> list[list[str]]:
    notices = _notices(log)
    owner = [notice for notice in notices
             if not any("Forge runner done" in arg for arg in notice)]
    assert len(owner) == 1, notices
    assert any(question in arg for arg in owner[0]), owner[0]
    return owner


def _run_question_case(land, tmp_path, monkeypatch, claude_payload, *, question_limit=1,
                       answer: str | None = None, question: str = DEFAULT_QUESTION,
                       remove_asker: bool = False,
                       preserve_owner_ask: bool = False) -> tuple[list[dict], object]:
    _install_multi_gh(land, tmp_path)
    _configure_ask(land)
    notice_log = _install_notifier(land)
    _patch_question_worker(land)
    monkeypatch.setenv("STUB_QUESTION_LIMIT", str(question_limit))
    monkeypatch.setenv("STUB_QUESTION", question)
    if answer is not None:
        monkeypatch.setenv("STUB_AUTO_ANSWER", answer)
    if remove_asker:
        monkeypatch.setenv("STUB_REMOVE_ASKER", "1")
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)

    folder = _setup_two_part_story(land, plan=ONE_PART_PLAN)
    owner_ask = None
    owner_session = None
    owner_ask_bytes = None
    if preserve_owner_ask:
        asked = land.repo.forge("ask", "Remember this owner conversation", cwd=folder)
        assert asked.returncode == 0, asked.stdout + asked.stderr
        owner_ask_dir = land.repo.path / ".git" / "forge" / "threads" / "ask"
        owner_ask = next(owner_ask_dir.glob("*.json"))
        saved = json.loads(owner_ask.read_text("utf-8"))
        assert saved["family"] == "claude"
        owner_session = saved["conversation"]
        owner_ask_bytes = owner_ask.read_bytes()
    _approve(land, folder, ONE_PART_PLAN, claude_payload, monkeypatch)
    assert land.repo.forge("lanes").returncode == 0
    _wait_for(lambda: _runner_exited(tmp_path), timeout=45.0)
    if owner_ask is not None:
        assert set(owner_ask.parent.glob("*.json")) == {owner_ask}
        assert owner_ask.read_bytes() == owner_ask_bytes
        calls = claude_calls(land.repo.bin / "claude-calls.jsonl")
        runner_call = next(call for call in calls if call["prompt"].startswith(ANSWER_PROMPT))
        assert runner_call["options"].get("resume") is None
        assert runner_call["session_id"] != owner_session
    return _events(land), notice_log


@pytest.mark.platform
def test_3_runner_answers_a_source_backed_builder_question_and_merges(
    land, tmp_path, monkeypatch, claude_payload
):
    events, notice_log = _run_question_case(land, tmp_path, monkeypatch, claude_payload,
                                            preserve_owner_ask=True)

    questions = [event for event in events if event.get("item") == "SHOP-1/ONE"
                 and event.get("event") == "worker question"]
    assert len(questions) == 1, events
    assert (land.repo.bin / "merged-task-SHOP-1-ONE").exists()
    answers = [event for event in events if event.get("item") == "SHOP-1/ONE"
               and event.get("event") == "auto answer"]
    assert len(answers) == 1, answers
    assert answers[0]["source"] == "plans/SHOP-1.md"
    published = json.loads((land.repo.bin / "pr-task-SHOP-1-ONE.json").read_text("utf-8"))
    assert "Human touches: 0\n" in published["body"]
    calls = [json.loads(line) for line in (land.repo.bin / "claude-sdk-calls.jsonl").read_text(
        encoding="utf-8").splitlines()]
    assert any("The coordinator answered:" in call["prompt"] for call in calls), calls
    assert [notice for notice in _notices(notice_log)
            if not any("Forge runner done" in arg for arg in notice)] == []


def _assert_unanswered_builder_question_reaches_owner(
    case, land, tmp_path, monkeypatch, claude_payload
):
    question, answer, limit, remove_asker = DEFAULT_QUESTION, None, 1, False
    if case == "missing_source":
        answer = "ANSWER: Task ONE's Scope is one.txt."
    elif case == "unknown_source":
        answer = "ANSWER: Task ONE's Scope is one.txt.\nSource: docs/missing.md"
    elif case == "owner":
        answer = "OWNER: The source does not settle the choice."
    elif case == "third_question":
        limit = 3
    elif case == "widen_scope":
        question = "Question: May I change files outside the part's Scope?"
        answer = "OWNER: This asks to widen the approved scope."
    elif case == "unavailable_tool":
        remove_asker = True

    events, notice_log = _run_question_case(
        land, tmp_path, monkeypatch, claude_payload, question_limit=limit,
        answer=answer, question=question, remove_asker=remove_asker,
    )
    questions = [event for event in events if event.get("item") == "SHOP-1/ONE"
                 and event.get("event") == "worker question"]
    answers = [event for event in events if event.get("item") == "SHOP-1/ONE"
               and event.get("event") == "auto answer"]
    if case == "third_question":
        assert len(questions) == 3, questions
        assert len(answers) == 2, answers
    else:
        assert len(questions) == 1, questions
        assert answers == []
    expected_answer_calls = 2 if case == "third_question" else 0 if case == "unavailable_tool" else 1
    assert len(_answer_runs(events)) == expected_answer_calls, events
    assert not (land.repo.bin / "merged-task-SHOP-1-ONE").exists()
    _owner_notices(notice_log, question)
    if case == "widen_scope":
        prompt_log = land.repo.bin / "claude-calls.jsonl"
        prompts = [json.loads(line)["prompt"] for line in prompt_log.read_text(
            encoding="utf-8").splitlines()]
        answer_prompt = next(prompt for prompt in prompts if prompt.startswith(ANSWER_PROMPT))
        answer_prompt = answer_prompt.lower()
        for reserved in ("approving a plan", "widening scope", "accepting a known defect",
                         "another review round or a split"):
            assert reserved in answer_prompt


def _assert_nonquestion_stop_does_not_run_answer_step(
    case, land, tmp_path, monkeypatch, claude_payload
):
    _install_multi_gh(land, tmp_path)
    extra = "task_review_rounds = 1\n" if case == "review_limit" else ""
    _configure_ask(land, merge="human" if case == "human_merge" else "agent", extra=extra)
    notice_log = _install_notifier(land)
    _patch_question_worker(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)

    if case == "human_merge":
        monkeypatch.setenv("STUB_QUESTION_LIMIT", "0")
        folder = _setup_two_part_story(land, plan=ONE_PART_PLAN)
        _approve(land, folder, ONE_PART_PLAN, claude_payload, monkeypatch)
        assert land.repo.forge("lanes").returncode == 0
        _wait_for(lambda: "SHOP-1/ONE is ready; a human merges" in _runner_log(land), timeout=45.0)
        events = _events(land)
        assert _answer_runs(events) == []
        _human_merge(land, tmp_path, "task/SHOP-1-ONE")
        _wait_for(lambda: _runner_exited(tmp_path), timeout=45.0)
        return

    if case == "size_question":
        monkeypatch.setenv("STUB_SIZE_QUESTION", "1")
        started = land.repo.forge("fix", "start", "Size fix", "--done", "Size fixed",
                                 "--slug", "size-fix")
        assert started.returncode == 0, started.stderr
    else:
        p0 = finding("P0", "Missing error check on empty input", file="work-1.txt")
        land.reviews({"exit": 0, "report": report(p0)})
        started = land.repo.forge("fix", "start", "Review fix", "--done", "Review fixed",
                                 "--slug", "review-fix")
        assert started.returncode == 0, started.stderr

    assert land.repo.forge("lanes").returncode == 0
    _wait_for(lambda: _runner_exited(tmp_path), timeout=45.0)
    events = _events(land)
    assert _answer_runs(events) == []
    assert not any(event.get("event") == "auto answer" for event in events), events
    assert _notices(notice_log)


@pytest.mark.platform
@pytest.mark.parametrize("case", [
    "missing_source",
    "unknown_source",
    "owner",
    "third_question",
    "widen_scope",
    "unavailable_tool",
    "size_question",
    "review_limit",
    "human_merge",
])
def test_4_only_answerable_builder_questions_use_the_answer_step(
    case, land, tmp_path, monkeypatch, claude_payload
):
    if case in {"size_question", "review_limit", "human_merge"}:
        _assert_nonquestion_stop_does_not_run_answer_step(
            case, land, tmp_path, monkeypatch, claude_payload
        )
        return
    _assert_unanswered_builder_question_reaches_owner(
        case, land, tmp_path, monkeypatch, claude_payload
    )
