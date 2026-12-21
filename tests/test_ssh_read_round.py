"""A Linux cold read can report findings from the current plan without changing it."""
import json
import os
import shlex
import signal
import subprocess
import sys

import pytest

from test_codex_worker import sdk_data  # noqa: F401
from test_runner_moves_approved_work_to_merge import _wait_for
from test_ssh_build_round import _receipts, _stub, _task
from test_task import DOC, story

STORY = "REMOTE-2"
pytestmark = [pytest.mark.platform,
              pytest.mark.skipif(os.name == "nt", reason="the stand-in SSH host runs shell scripts")]

READ_EDGE = '''
        if "Cold read of " in str(params):
            key = "LOCAL" if "Cold read of LOCAL." in str(params) else "READ"
            plan = Path(f"plans/{key}.md")
            seen = plan.read_text(encoding="utf-8").splitlines()[-1]
            assert seen in str(params)
            record(seen=seen)
            release = folder / "release-read"
            deadline = time.monotonic() + 45
            while not release.exists() and time.monotonic() < deadline:
                time.sleep(.05)
            assert release.exists()
            send(id="edit-plan", method="session/request_permission", params={
                "toolCall": {"kind": "edit", "locations": [{"path": str(plan)}]},
                "options": [{"kind": "allow_once", "optionId": "yes"},
                            {"kind": "reject_once", "optionId": "no"}],
            })
            permission = json.loads(next(sys.stdin))["result"]["outcome"]["optionId"]
            record(edit_permission=permission)
            if permission == "yes":
                plan.write_text("The reader overwrote the plan.", encoding="utf-8")
            update(sessionUpdate="agent_message_chunk", content={
                "type": "text", "text": f"1. Advisory: Observed {seen}",
            })
            send(id=identifier, result={"stopReason": "end_turn"})
            continue
'''


def _draft_story(repo, key):
    document = (DOC.replace("tests/test_style.py` | none |", "tests/test_style.py` | PAGE |")
                .replace("tests/test_routes.py` | none |", "tests/test_routes.py` | API |"))
    story(repo, doc=document, approved=None, key=key)
    top = repo.path.parent / f"{repo.path.name}-story-{key}"
    repo.git("worktree", "add", "-q", str(top), f"story/{key}")
    return top


def test_6_the_host_reads_the_current_plan_without_writing_it(repo, monkeypatch, sdk_data):
    # The local read and SSH build tests cannot detect a stale remote read, a
    # writable profile left behind by a build or an active read missed by turn-off.
    host, clone, _, _ = _task(repo, monkeypatch, sdk_data)
    repo.git("config", "user.name", "Laptop Reader")
    host.git("-C", str(clone), "config", "user.name", "Guest Reader")
    host.install_antigravity()
    profile = clone.parent / "antigravity"
    bin_dir = host.home / ".local/bin"
    executable = bin_dir / "agy"
    source = executable.read_text("utf-8")
    executable.write_text(source.replace("import sys\n", "import sys\nimport time\n", 1).replace(
        'model = "gemini-4-argon"', 'record(skills=(profile / "config/skills.json").is_file(), '
        'profile=str(profile))\nmodel = "gemini-4-argon"', 1).replace(
        '    elif method == "session/prompt":\n',
        '    elif method == "session/prompt":\n' + READ_EDGE, 1), "utf-8")
    monkeypatch.setenv("AGY_BIN", str(repo.bin / "unavailable-agy"))
    with monkeypatch.context() as build:
        build.setenv("STUB_AGY_BUILD", "1")
        built = repo.forge("work", "BOARD/PAGE", "--tool", "antigravity")
    assert built.returncode == 0, built.stdout + built.stderr
    calls = bin_dir / "agy-calls.jsonl"
    before_read = _stub(calls)
    build_pid = next(call["pid"] for call in before_read if call.get("method") == "session/prompt")
    assert {"pid": build_pid, "skills": True, "profile": str(profile)} in before_read

    top = _draft_story(repo, "READ")
    local_settings = repo.path / "forge.local.toml"
    local_settings.write_text('reviews = "antigravity"\n', encoding="utf-8")
    doc, notes = top / "plans/READ.md", top / "plans/READ.read.md"
    draft = doc.read_text("utf-8") + "\nFirst laptop draft.\n"
    doc.write_text(draft, encoding="utf-8")
    release = bin_dir / "release-read"
    process = subprocess.Popen(
        [sys.executable, str(repo.bin / "forge"), "read", "READ"], cwd=top,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
        start_new_session=True,
    )
    try:
        _wait_for(lambda: any(call.get("seen") == "First laptop draft." for call in _stub(calls))
                  or process.poll() is not None, timeout=35)
        first = next((call for call in _stub(calls) if call.get("seen") == "First laptop draft."), None)
        assert first, process.communicate(timeout=5)[0]
        assert {"pid": first["pid"], "skills": False, "profile": str(profile)} in _stub(calls)
        off = repo.forge("lanes", "--box", "off")
        assert off.returncode != 0 and "so it may still run" in off.stderr, off.stdout + off.stderr
        doc.write_text(draft + "\nSaved owner edit.\n", encoding="utf-8")
        release.touch()
        stopped, _ = process.communicate(timeout=30)
        assert process.returncode != 0 and "Forge kept the local version." in stopped, stopped
        assert not notes.exists()
    finally:
        release.touch()
        if process.poll() is None:
            try:
                process.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate(timeout=10)

    result = repo.forge("read", "READ", cwd=top)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Observed Saved owner edit." in notes.read_text("utf-8")
    assert doc.read_text("utf-8") == draft + "\nSaved owner edit.\n"
    observed = _stub(calls)
    readers = {call["pid"]: call["seen"] for call in observed if "seen" in call}
    assert set(readers.values()) == {"First laptop draft.", "Saved owner edit."}
    assert {call["pid"] for call in observed if call.get("edit_permission") == "no"} == readers.keys()
    for pid in readers:
        assert {"pid": pid, "skills": False, "profile": str(profile)} in observed
    for pid in {build_pid, *readers}:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    read_receipts, read_totals = _receipts(repo.path, "READ")
    assert len(read_receipts) == 2 and read_totals["attempts"] == 2
    assert read_totals["with_usage"] == 0 and read_totals["unknown"] == 2
    assert all(r["activity"] == "read" and r["family"] == "antigravity"
               and r["starter"] == "Laptop Reader" for r in read_receipts), read_receipts

    # Antigravity wrote the next plan. With only Antigravity signed in on the
    # host, the independent reader that is installed on the laptop must win.
    local_settings.write_text("", encoding="utf-8")
    host.program("codex", "exit 1")
    host.program("claude", "exit 1")
    monkeypatch.delenv("CODEX_THREAD_ID")
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "test-plan-author")
    monkeypatch.setenv("STUB_CODEX_TEXT", "1. Advisory: The laptop Codex reader checked this plan.")
    local = _draft_story(repo, "LOCAL")
    plan = local / "plans/LOCAL.md"
    plan.write_text(plan.read_text("utf-8") + "\nAntigravity wrote this draft.\n", encoding="utf-8")
    result = repo.forge("read", "LOCAL", cwd=local)
    assert result.returncode == 0, result.stdout + result.stderr
    notes = (local / "plans/LOCAL.read.md").read_text("utf-8")
    assert "The laptop Codex reader checked this plan." in notes, notes
    assert "Forge will run this cold read on this laptop" in result.stdout


def test_9_failed_and_missing_usage_remote_reads_record_their_receipts(repo, monkeypatch, sdk_data):
    host, clone, _, _ = _task(repo, monkeypatch, sdk_data)
    repo.git("config", "user.name", "Laptop Reader")
    host.git("-C", str(clone), "config", "user.name", "Guest Reader")
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "test-plan-author")
    top = _draft_story(repo, "FAILREAD")
    (repo.path / "forge.local.toml").write_text('reviews = "codex"\n', encoding="utf-8")

    # Force a failed cold read on the guest after Codex starts and reports its attempt.
    monkeypatch.setenv("STUB_CODEX_STATUS", "failed")
    monkeypatch.setenv("STUB_CODEX_USAGE_BY_TURN", '{"1": {"total": {"inputTokens": 42, "outputTokens": 7}}}')
    failed = repo.forge("read", "FAILREAD", cwd=top)
    assert failed.returncode != 0
    receipts, totals = _receipts(repo.path, "FAILREAD")
    assert len(receipts) == 1 and totals["attempts"] == 1, (failed.stdout, failed.stderr, receipts)
    assert receipts[0]["activity"] == "read" and receipts[0]["family"] == "codex"
    assert receipts[0]["starter"] == "Laptop Reader"
    assert receipts[0]["status"] == "failed"
    assert receipts[0]["uncached_input_tokens"] == 42 and receipts[0]["output_tokens"] == 7

    # When the guest returns no usage payload, keep one observed remote attempt with unknown counts.
    monkeypatch.delenv("STUB_CODEX_STATUS", raising=False)
    monkeypatch.delenv("STUB_CODEX_USAGE_BY_TURN", raising=False)
    host.program("cat", 'for arg; do case "$arg" in *result.json) echo "{}"; exit 0;; esac; done; exec /bin/cat "$@"')
    no_usage = _draft_story(repo, "NOUSAGE")
    missing = repo.forge("read", "NOUSAGE", cwd=no_usage)
    assert missing.returncode != 0
    missing_receipts, missing_totals = _receipts(repo.path, "NOUSAGE")
    assert len(missing_receipts) == 1 and missing_totals["attempts"] == 1
    assert missing_totals["with_usage"] == 0 and missing_totals["unknown"] == 1
    assert missing_receipts[0]["attempt_id"].startswith("remote:")
    assert missing_receipts[0]["activity"] == "read"
    assert missing_receipts[0]["starter"] == "Laptop Reader"

    # A stale result for another read request must not import its unrelated receipts.
    stale_read = _draft_story(repo, "STALEREAD")
    stale_head = repo.git("rev-parse", "HEAD", cwd=stale_read)
    stale_payload = json.dumps({
        "outcome": "completed",
        "output": "1. Advisory: Stale result",
        "head": stale_head,
        "uncommitted": "",
        "receipt": "stale-receipt",
        "files": {},
        "usage": [{
            "attempt_id": "stale-read",
            "activity": "read",
            "item": "STALEREAD",
            "uncached_input_tokens": 999,
        }],
    })
    host.program(
        "cat",
        f'for arg; do case "$arg" in *result.json) printf %s {shlex.quote(stale_payload)}; exit 0;; esac; done; exec /bin/cat "$@"',
    )
    stale = repo.forge("read", "STALEREAD", cwd=stale_read)
    assert stale.returncode != 0 and "unexpected result" in stale.stderr
    assert _receipts(repo.path, "STALEREAD")[0] == []

    # A guest preparation failure before starting the reader must not record a synthetic attempt.
    (host.home / ".local/bin/cat").unlink()
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-plan-author")
    host.install_antigravity()
    monkeypatch.setenv("AGY_BIN", str(repo.bin / "unavailable-agy"))
    prep_read = _draft_story(repo, "PREPFAIL")
    (repo.path / "forge.local.toml").write_text('reviews = "antigravity"\n', encoding="utf-8")
    attrs = clone / ".git/info/attributes"
    attrs.parent.mkdir(parents=True, exist_ok=True)
    attrs.write_text("plans/PREPFAIL.md filter=guest-deny\n", encoding="utf-8")
    prep_failed = repo.forge("read", "PREPFAIL", cwd=prep_read)
    assert prep_failed.returncode != 0 and "unexpected result" in prep_failed.stderr, (
        prep_failed.stdout, prep_failed.stderr)
    agy_calls = _stub(host.home / ".local/bin/agy-calls.jsonl")
    assert not any(call.get("method") == "session/prompt" for call in agy_calls), agy_calls
    assert _receipts(repo.path, "PREPFAIL")[0] == []
