from __future__ import annotations

STORY = "FORGE-RUNNER-1"
# Done-when 3 & 4: an item that needs the owner stops alone while other ready work keeps going,
# the owner gets one desktop notice with its question (worker question, review-limit question, or
# pull request link) and one summary notice at the end on macOS and Linux (excluding resolved
# items). Windows sends the owner stop with its next step first. Wakes send no duplicates.

import json
import os
import sys
from pathlib import Path

import pytest

from conftest import _install
from test_close import CLEAN, env, finding, report  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (  # noqa: F401
    _human_merge,
    _install_multi_gh,
    _runner_exited,
    _runner_log,
    _wait_for,
    runner_cleanup,
)
from test_worker import calls

NOTIFIER_STUB = """#!{python}
import json, pathlib, sys
log = pathlib.Path({log!r})
with log.open("a", encoding="utf-8") as out:
    out.write(json.dumps(sys.argv[1:]) + "\\n")
"""


def _install_notifier(land) -> Path:
    log = land.repo.bin / "notices.jsonl"
    if os.name == "nt":
        # Extend the active startup hook so the fake clock still runs when installed.
        startup = next(
            (path for folder in os.environ["PYTHONPATH"].split(os.pathsep) if folder
             if (path := Path(folder) / "sitecustomize.py").exists()),
            land.repo.bin / "sitecustomize.py",
        )
        with startup.open("a", encoding="utf-8") as out:
            out.write(f'''
import json, subprocess, sys
from pathlib import Path

_notice_popen_init = subprocess.Popen.__init__

def _capture_notice(process, args, *positional, **options):
    if isinstance(args, (list, tuple)) and len(args) > 1 and Path(args[1]).name == "windows_notice.py":
        assert Path(args[0]) == Path(sys.executable) and Path(args[1]).is_absolute()
        assert len(args) == 4 and not options.get("shell")
        assert options.get("creationflags", 0) & subprocess.CREATE_NO_WINDOW
        with Path({json.dumps(log.as_posix())}).open("a", encoding="utf-8") as log:
            log.write(json.dumps(args[2:]) + "\\n")
        return None
    return _notice_popen_init(process, args, *positional, **options)

# Forge uses Popen as a generic type at import time.
subprocess.Popen.__init__ = _capture_notice
''')
    else:
        name = "osascript" if sys.platform == "darwin" else "notify-send"
        _install(land.repo.bin, name, NOTIFIER_STUB.format(python=sys.executable, log=str(log)))
    return log


def _notices(log: Path) -> list[list[str]]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.mark.platform
@pytest.mark.parametrize("case", [
    "cold_read",
    "worker_and_size_questions",
    "review_limit_and_resolved_summary",
])
def test_3_4_runner_stops_one_item_and_tells_the_owner(case, land, tmp_path, monkeypatch, request, gh):
    if case == "cold_read":
        request.getfixturevalue("fake_clock")
        _cold_read_question_survives_failed_delivery_and_restart(land, tmp_path, monkeypatch, gh)
        return
    if case == "review_limit_and_resolved_summary":
        request.getfixturevalue("fake_clock")
        _install_multi_gh(land, tmp_path)
        _agent(land, 'task_review_rounds = 1\n')
        notice_log = _install_notifier(land)
        monkeypatch.setenv("FORGE_RUNNER_TICK", "2")
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)

        # Session 1: human-fix reaches ready for human merge and sends one notice with its PR link.
        land.reviews(CLEAN)
        s1 = land.repo.forge("fix", "start", "Human fix", "--done", "Human fix done", "--slug", "human-fix")
        assert s1.returncode == 0, s1.stderr
        _wait_for(lambda: "human-fix is ready; a human merges" in _runner_log(land), timeout=45.0)
        _human_merge(land, tmp_path, "fix/human-fix")
        _wait_for(lambda: not (tmp_path / "repo-fix-human-fix").exists() and _runner_exited(tmp_path), timeout=45.0)

        sent_after_first = _notices(notice_log)
        if os.name == "nt":
            [(title, body)] = sent_after_first
            assert title == f"{land.repo.path.name}: human-fix"
            assert body.startswith("Next: merge https://"), body
        else:
            human_notices = [a for a in sent_after_first if any("human-fix" in x for x in a)
                             and not any("Forge runner done" in x for x in a)]
            assert len(human_notices) == 1, sent_after_first
            assert any("https://" in x for x in human_notices[0]), human_notices[0]

        # Session 2: review-fix stops after two reviews leave the same P0 open;
        # summary must include review-fix and exclude already-resolved human-fix.
        p0 = finding("P0", "Missing error check on empty input", file="work-1.txt")
        land.reviews({"exit": 0, "report": report(p0)})
        s2 = land.repo.forge("fix", "start", "Review fix", "--done", "Review fix done", "--slug", "review-fix")
        assert s2.returncode == 0, s2.stderr
        _wait_for(lambda: "Stopped: review-fix needs you." in _runner_log(land) and _runner_exited(tmp_path), timeout=45.0)

        sent_after_review = _notices(notice_log)
        if os.name == "nt":
            assert len(sent_after_review) == 2, sent_after_review
            title, body = sent_after_review[-1]
            assert title == f"{land.repo.path.name}: review-fix"
            assert body.startswith("Next: "), body
            assert "Missing error check on empty input" in body, body
        else:
            review_notices = [a for a in sent_after_review if any("review-fix" in x for x in a)
                              and not any("Forge runner done" in x for x in a)]
            assert len(review_notices) == 1, sent_after_review
            body = " ".join(review_notices[0])
            assert "Missing error check on empty input" in body, body
            assert "more" in body.lower() and "split" in body.lower() and "accept" in body.lower(), body
            summaries = [a for a in sent_after_review if any("Forge runner done" in x for x in a)]
            last_summary = " ".join(summaries[-1])
            assert "review-fix" in last_summary, last_summary
            assert "human-fix" not in last_summary, last_summary
        return

    _install_multi_gh(land, tmp_path)
    _agent(land)
    notice_log = _install_notifier(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)

    # Make the builder ask a Question: when building ask-fix, and ask for allow-large on size-fix.
    module = land.repo.bin / "claude_agent_sdk" / "__init__.py"
    original = module.read_text(encoding="utf-8")
    patch = (
        '        if "ask-fix" in os.getcwd():\n'
        '            yield ResultMessage(result="Question: Should ask-fix keep the old default?", session_id="s1")\n'
        '            return\n'
        '        if "size-fix" in os.getcwd():\n'
        '            yield ResultMessage(result="Question: Allow this fix to change these code files: a.py, b.py, c.py, d.py, e.py, f.py?\\nThe coordinator can record the choice with forge fix allow-large \\"reason\\".", session_id="s1")\n'
        '            return\n'
        '        Path(f"work-{done + 1}.txt").write_text("worked\\n", encoding="utf-8")\n'
    )
    assert '        Path(f"work-{done + 1}.txt").write_text("worked\\n", encoding="utf-8")\n' in original
    module.write_text(
        original.replace('        Path(f"work-{done + 1}.txt").write_text("worked\\n", encoding="utf-8")\n', patch),
        encoding="utf-8",
    )

    for title, slug in (("Ask fix", "ask-fix"), ("Size fix", "size-fix"), ("Ok fix", "ok-fix")):
        started = land.repo.forge("fix", "start", title, "--done", f"{title} done", "--slug", slug)
        assert started.returncode == 0, started.stderr
        record = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1]) / f".factory/fixes/{slug}.json"
        record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "scope": [f"{slug}.txt"]}), "utf-8")

    _wait_for(lambda: (land.repo.bin / "merged-fix-ok-fix").exists() and _runner_exited(tmp_path), timeout=45.0)
    assert not (tmp_path / "repo-fix-ok-fix").exists()
    assert (tmp_path / "repo-fix-ask-fix").exists()
    assert (tmp_path / "repo-fix-size-fix").exists()

    sent = _notices(notice_log)
    if os.name == "nt":
        assert len(sent) == 2, sent
        notices_by_title = dict(sent)
        body = notices_by_title[f"{land.repo.path.name}: ask-fix"]
        assert body.splitlines()[0] == 'Next: forge work ask-fix --note "<answer>"', body
        assert "Should ask-fix keep the old default?" in body, body
        assert "allow-large" in notices_by_title[f"{land.repo.path.name}: size-fix"]
    else:
        ask_notices = [args for args in sent if any("ask-fix" in a for a in args)
                       and not any("Forge runner done" in a for a in args)]
        size_notices = [args for args in sent if any("size-fix" in a for a in args)
                        and not any("Forge runner done" in a for a in args)]
        summary_notices = [args for args in sent if any("Forge runner done" in a for a in args)]

        assert len(ask_notices) == 1, sent
        assert any("Should ask-fix keep the old default?" in a for a in ask_notices[0]), ask_notices[0]
        assert len(size_notices) == 1, sent
        assert any("allow-large" in a for a in size_notices[0]), size_notices[0]
        assert len(summary_notices) == 1, sent
        summary_text = " ".join(summary_notices[0])
        assert "1 merged" in summary_text and "ask-fix" in summary_text and "size-fix" in summary_text, summary_text

    # Repeated wake / restart: no duplicate notice, no new build for parked items, and no summary when idle.
    calls_before = len(calls(land.repo.bin / "claude-sdk-calls.jsonl"))
    woke = land.repo.forge("next")
    assert woke.returncode == 0, woke.stderr
    _wait_for(lambda: _runner_exited(tmp_path), timeout=30.0)

    assert len(_notices(notice_log)) == len(sent), _notices(notice_log)
    assert len(calls(land.repo.bin / "claude-sdk-calls.jsonl")) == calls_before


def _cold_read_question_survives_failed_delivery_and_restart(land, tmp_path, monkeypatch, gh):
    from test_runner_moves_approved_work_to_merge import _install_process_tracker
    from test_runner_plans_a_story_to_approval import _process_running, _runner_pids
    from test_story import DOC, approved_constitution

    approved_constitution(land.repo)
    _install_multi_gh(land, tmp_path)
    _install_process_tracker(land, tmp_path)
    _agent(land, 'tools = "claude"\ncold_read_rounds = 2\n')
    log = _install_notifier(land)
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    made = land.repo.forge("story", "new", "ASK", "Save a basket")
    assert made.returncode == 0, made.stderr
    folder = tmp_path / "repo-story-ASK"
    plan = DOC.replace(next(line for line in DOC.splitlines() if line.startswith("Design:")),
                       "Design: none (existing basket)")
    land.commit(folder, "plans/ASK.md", plan)
    # A pre-upgrade read with two high-harm rounds still requires the owner's decision.
    land.commit(folder, "plans/ASK.read.md", """---
round: 2
passed: no
---

## Round 1

1. Blocking: Saving loses quantities.
   Gain 4, Work 1, Harm 5
   Disposition: keep Preserve quantities.

## Round 2

2. Blocking: Saving deletes another basket.
   Gain 4, Work 1, Harm 5
""")
    land.repo.git("push", "-q", "origin", "story/ASK", cwd=folder)
    pr = land.repo.bin / "pr-story-ASK.json"
    pr.write_text(json.dumps({"number": 7, "state": "OPEN", "headRefName": "story/ASK",
                              "headRefOid": land.repo.git("rev-parse", "HEAD", cwd=folder),
                              "body": "<!-- forge:begin -->\n<!-- forge:end -->"}), encoding="utf-8")
    if os.name != "nt":
        # Another question has no notifier while the basket retries keep the runner awake.
        made = land.repo.forge("story", "new", "ALSO", "Save a receipt")
        assert made.returncode == 0, made.stderr
        other = tmp_path / "repo-story-ALSO"
        land.commit(other, "plans/ALSO.md", plan)
        notes = (folder / "plans/ASK.read.md").read_text("utf-8")
        land.commit(other, "plans/ALSO.read.md", notes.replace("basket", "receipt"))
        # Two nonzero exits, then a missing executable. Never fall through to the host desktop.
        name = "osascript" if sys.platform == "darwin" else "notify-send"
        attempts = tmp_path / "attempts"
        with (land.repo.bin / name).open("a", encoding="utf-8") as out:
            out.write("sys.exit(1)\n")
        with (tmp_path / "clock/sitecustomize.py").open("a", encoding="utf-8") as startup:
            startup.write(f'''
attempts = Path({attempts.as_posix()!r})
run = subprocess.run
def desktop(args, *pos, **kw):
    if args[0] == {name!r} and not attempts.with_suffix(".restored").exists():
        if "Saving deletes another receipt" in args[-1]:
            with attempts.with_suffix(".missing").open("a") as log:
                log.write(str(time.monotonic()) + "\\n")
            raise FileNotFoundError(args[0])
        with attempts.open("a") as log:
            log.write(str(time.monotonic()) + "\\n")
        if len(attempts.read_text().splitlines()) > 2:
            raise FileNotFoundError(args[0])
    return run(args, *pos, **kw)
subprocess.run = desktop
''')

    def wake():
        before = _runner_pids(tmp_path)
        monkeypatch.delenv("FORGE_NO_RUNNER")
        result = land.repo.forge("next")
        assert result.returncode == 0, result.stderr
        monkeypatch.setenv("FORGE_NO_RUNNER", "1")
        _wait_for(lambda: len(_runner_pids(tmp_path)) > len(before)
                  and not _process_running(_runner_pids(tmp_path)[-1]) and _runner_exited(tmp_path),
                  timeout=60, detail=lambda: _runner_log(land))

    wake()
    question = "Saving deletes another basket"
    pending = "Desktop notice pending."
    report = land.repo.forge("next").stdout
    assert question in report and pending in report, report

    def basket_questions():
        board = land.repo.forge("board", "--json")
        assert board.returncode == 0, board.stderr
        return [entry["question_accepted"] for entry in json.loads(board.stdout)["team"]["needs_you"]
                if question in entry.get("question", "")]

    def published_question():
        body = json.loads(pr.read_text("utf-8"))["body"]
        marker = body.partition("<!-- forge:runner-stop ")[2].partition(" -->")[0]
        return json.loads(marker)["question"]

    assert basket_questions() == [False]
    published = published_question()
    assert question in published["text"] and published["accepted"] is False
    if os.name == "nt":
        return  # Windows has no acceptance receipt.
    # The two retries only change local timing. No repeated lookup of the published stop.
    lookups = gh.calls("pr", "list", query="story/ASK")
    assert len(lookups) == 1, lookups
    first, second, missing = map(float, attempts.read_text().splitlines())
    assert 45 <= second - first < 120 and 105 <= missing - second < 240
    assert len(_notices(log)) == 2 and question in " ".join(_notices(log)[0])
    attempts.with_suffix(".restored").touch()
    _install_notifier(land)
    wake()
    assert sum(question in " ".join(args) for args in _notices(log)) == 3
    assert basket_questions() == [True]
    assert published_question()["accepted"] is True
    assert pending not in land.repo.forge("next").stdout
    from test_close import answer_stop
    answer_stop(land.repo, "ASK", "accept", kind="read", cwd=folder)
    answered = land.repo.forge("read", "ASK", "--resolve", "accept", "--reason",
                               "Keep a separate copy", cwd=folder)
    assert answered.returncode == 0, answered.stderr
    with (tmp_path / "clock/sitecustomize.py").open("a", encoding="utf-8") as startup:
        startup.write("\nwall = time.time\ntime.time = lambda: wall() + 86400 + float(offset.read_text())\n")
    wake()
    assert sum(question in " ".join(args) for args in _notices(log)) == 3
    assert basket_questions() == []
    assert question not in json.loads(pr.read_text("utf-8"))["body"]
    assert len(attempts.with_suffix(".missing").read_text().splitlines()) == 1
