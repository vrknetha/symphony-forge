"""Build rounds for the coordinating app's tool run as that session's own subagents."""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import ROOT, _install
from test_conflicting_pull_requests_stop_check_waits import _publish_default
from test_setup import _fresh_client
from test_task import story
from test_tools_session_hold import Session
from test_worker import calls, install_claude


@pytest.mark.platform
def test_11_claude_chat_with_the_sdk_installed_still_builds_as_a_helper(
        repo, gh, tmp_path, monkeypatch, claude_session):
    # Installed SDKs used to override a Claude Code chat's own worker.
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.path = client
    log = install_claude(repo)
    repo.write("forge.local.toml", 'workers = "claude"\n')
    started = repo.forge("fix", "start", "Tidy the words", "--done", "The words read well",
                         "--kind", "mechanical")
    assert started.returncode == 0, started.stdout + started.stderr
    host = Session(repo, tmp_path / "host", "claude-session")
    try:
        item = "tidy-the-words"
        offered = host.forge("work", item)
        assert offered.returncode == 0, offered.stdout + offered.stderr
        assert "Run this round as a background fixer subagent" in offered.stdout
        assert calls(log) == []
        number = re.search(r"--round (\d+)", offered.stdout)[1]
        returned = host.forge("handback", item, "--round", number,
                              "--subagent", "worker", "--text", "Report: Tidied the words.")
        assert returned.returncode == 0, returned.stdout + returned.stderr

        monkeypatch.setenv("FORGE_RUNNER", "1")
        monkeypatch.setenv("FORGE_RUNNER_AS", "claude")
        worked = host.forge("work", item)
        assert worked.returncode == 0, worked.stdout + worked.stderr
        assert len(calls(log)) == 1
    finally:
        host.close()

STORY = "FORGE-TOOLS-1"
MODELS = {"claude": ('[models.build]\nmodel = "sonnet"\neffort = "medium"\n'
                     '[models.fix]\nmodel = "haiku"\neffort = "low"\n'
                     '[models.lite]\nmodel = "opus"\neffort = "high"\n'),
          "codex": ('[models.build]\nmodel = "gpt-6-sol"\neffort = "high"\n'
                    '[models.fix]\nmodel = "gpt-6-luna"\neffort = "low"\n'
                    '[models.lite]\nmodel = "gpt-6-mini"\neffort = "medium"\n')}


@pytest.mark.platform
@pytest.mark.parametrize("history", ["new"])
@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_3_build_rounds_run_as_session_subagents(repo, gh, monkeypatch, tmp_path, tool, history):
    made = _fresh_client(repo, gh, tmp_path)
    assert made[1].returncode == 0, made[1].stdout + made[1].stderr
    repo.path = made[0]
    claude_log = install_claude(repo)
    _install(repo.bin, "codex-app-server", (ROOT / "tests/stubs/codex-app-server").read_text("utf-8"))
    monkeypatch.setenv("CODEX_BIN", str(repo.bin / (
        "codex-app-server.cmd" if os.name == "nt" else "codex-app-server")))
    # Claude's native fallback needs no SDK; Codex keeps Claude's SDK for the design fallback below.
    data = tmp_path / ("without-claude-sdk" if tool == "claude" else "data")
    data.mkdir(exist_ok=True)
    if tool == "claude":
        monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
        monkeypatch.setenv("CLAUDECODE", "1")
    version = repo.forge("--version").stdout.split()[-1]
    # Native Codex work requires the owner's Fast opt-in; off uses the SDK's own tier.
    setting = ('workers = "claude"' if tool == "claude" else
               'tools = "codex"\nworkers = "claude"\ncodex_fast = "needed"')
    repo.git("switch", "-qc", "fix/settings")
    models = MODELS[tool]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "client"\n{setting}\n'
                             'test_place = "ci"\nchecks = ["tests"]\n'
                             f'test = "pytest -q"\n{models}')
    # Exercise Windows settings bytes on every host, including the later main merge.
    config = repo.path / "forge.toml"
    config.write_bytes(config.read_text("utf-8").replace("\n", "\r\n").encode("utf-8"))
    repo.write("plans/roadmap.json", json.dumps({"items": [{"key": "BOARD"}]}))
    repo.write(".factory/fixes/settings.json", json.dumps({
        "kind": "fix", "branch": "fix/settings", "status": "working",
        "why": "Choose the tools", "done_when": "forge.toml names the tools"}))
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    # Sync prepares SDKs; select the missing-SDK machine only afterward so
    # Claude's worker still uses the native fallback this test owns.
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    repo.git("add", "-A")
    repo.git("commit", "--allow-empty", "-q", "-m", "Pin Forge")
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--ff-only", "fix/settings")
    _publish_default(repo, Path(repo.git("remote", "get-url", "origin")).as_posix())
    story(repo)
    repo.git("worktree", "add", "-q", str(tmp_path / "story"), "story/BOARD")  # next reads it
    folder = repo.path.parent / f"{repo.path.name}-BOARD-HELP"
    home = tmp_path / "codex-home"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    assert repo.forge("task", "start", "BOARD/HELP").returncode == 0
    host = Session(repo, tmp_path / "host", tool + "-session")
    try:
        if tool == "codex":
            # A native Codex round still needs Codex to trust the project, for the session's hooks.
            head = repo.git("rev-parse", "HEAD", cwd=folder)
            untrusted = host.forge("work", "BOARD/HELP")
            assert untrusted.returncode == 1 and "Codex doesn't trust this project" in untrusted.stderr
            assert repo.git("rev-parse", "HEAD", cwd=folder) == head
        (home / "config.toml").write_text("".join(
            f'[projects.{json.dumps(str(path))}]\ntrust_level = "trusted"\n'
            for path in (folder, repo.path.parent / f"{repo.path.name}-BOARD-PAGE")), "utf-8")

        def lane(item):
            shown = repo.forge("lanes", "--json")
            return [entry for entry in json.loads(shown.stdout)["agents"]["entries"]
                    if entry["item"] == item]

        def handout(item, role, *note, cwd=None):
            given = host.forge("work", item, *note, cwd=cwd)
            assert given.returncode == 0, given.stdout + given.stderr
            out = given.stdout
            checkout = re.search(rf"background {role} subagent of this session, working in (.+)\.\r?\n",
                                 out)[1]
            whole = Path(re.search(r"(?i)start a new [\w-]+ subagent with: Read (.+\.fresh\.md) and follow it",
                                   out)[1])
            assert checkout in whole.read_text("utf-8")
            base = repo.git("rev-parse", "HEAD", cwd=Path(checkout))
            assert f"forge test --round {base}" in whole.read_text("utf-8")
            number = int(re.search(rf"forge handback {re.escape(item)} --round (\d+) --subagent", out)[1])
            [entry] = lane(item)
            assert entry["native"] is True and entry["kind"] == "work"
            return given, Path(checkout), number

        def handback(item, number, text, cwd=None):
            return host.forge("handback", item, "--round", str(number), "--subagent", "w1",
                              input=text, cwd=cwd)

        # An explicit tool goes through pickup readiness and still needs no driver SDK for native work.
        given, checkout, number = handout("BOARD/HELP", "worker", "--tool", tool)
        # The worker role file names the model forge work prints, built-in ones included.
        printed = re.search(r"Building BOARD/HELP with \w+ \(([^,]+),", given.stdout)[1]
        role = folder / (".codex/agents/worker.toml" if tool == "codex" else ".claude/agents/worker.md")
        assert re.search(rf'^model(:| =) "{re.escape(printed)}"', role.read_text("utf-8"), re.M), printed
        assert checkout.resolve() == folder.resolve()
        assert "Start a new worker subagent with" in given.stdout
        assert calls(claude_log) == [] and not (repo.bin / "codex-app-server.jsonl").exists()
        next_result = repo.forge("next")
        assert next_result.returncode == 0, next_result.stderr
        next_lines = next_result.stdout.splitlines()
        held_line = next_lines.index(
            "The session holds a round for BOARD/HELP; wait for its subagent to finish.")
        assert next_lines[held_line + 1].startswith("The worker is building it, ")
        assert next_lines[held_line + 2].startswith("Next: forge handback BOARD/HELP --round ")
        board = repo.forge("board", "--json")
        assert board.returncode == 0, board.stdout + board.stderr
        [part] = [child for entry in json.loads(board.stdout)["items"]
                  for child in entry.get("children", []) if "BOARD/HELP" in (child.get("key"), child.get("id"))]
        assert part["activity"] == {"status": "running", "action": "work"}
        head = repo.git("rev-parse", "HEAD", cwd=folder)
        busy = host.forge("work", "BOARD/HELP")
        assert busy.returncode == 1 and repo.git("rev-parse", "HEAD", cwd=folder) == head

        # Uncommitted work gets the commit nudge and keeps the place; a second hand-back with the
        # work still uncommitted warns and frees it.
        (folder / "web").mkdir(exist_ok=True)
        (folder / "web/help.py").write_text("WORDS = {}\n", "utf-8")
        nudged = handback("BOARD/HELP", number, "Report: Built it.")
        assert nudged.returncode == 0, nudged.stdout + nudged.stderr
        assert "Send this to subagent w1, then hand back again:" in nudged.stdout
        assert f"forge test --round {head}" in nudged.stdout
        assert ("run the change's related tests through `forge test` in the foreground"
                not in nudged.stdout.lower())
        assert lane("BOARD/HELP")
        done = handback("BOARD/HELP", number, "Report: Still not committed.")
        assert done.returncode == 0, done.stdout + done.stderr
        assert "Warning: the worker ended its round with changes left uncommitted" in done.stdout
        assert "web/help.py" in done.stdout
        assert lane("BOARD/HELP") == []
        repo.git("add", "-A", cwd=folder)
        repo.git("commit", "--allow-empty", "-q", "-m", "Add the words", cwd=folder)
        assert "Next: forge close BOARD/HELP" in repo.forge("next").stdout  # the round is finished
        timings = (repo.path / ".git/forge/timings.jsonl").read_text("utf-8")
        assert '"item": "BOARD/HELP", "round": 1, "step": "worker round"' in timings
        events = [json.loads(line) for line in
                  (repo.path / ".git/forge/events.jsonl").read_text("utf-8").splitlines()]
        [begun] = [e for e in events if e["event"] == "run start" and e["item"] == "BOARD/HELP"]
        [ended] = [e for e in events if e["event"] == "run end" and e["item"] == "BOARD/HELP"]
        assert (begun["kind"], begun["round"], begun["family"]) == ("work", 1, tool)
        assert begun["requested"] is True
        assert (ended["run_id"], ended["outcome"]) == (begun["id"], "completed")
        assert all(ended[key] is None for key in ("input_tokens", "cached_input_tokens", "output_tokens"))

        # The next round continues the subagent on the role's model; an uncommitted forge.toml
        # edit, even a broken one, is put back, and a closing question is recorded.
        given, _, number = handout("BOARD/HELP", "worker")
        model = {"claude": "sonnet, medium", "codex": "gpt-6-sol, high"}[tool]
        assert f"({model} requested)" in given.stdout
        short = Path(re.search(r"Continue subagent w1 with: Read (.+) and follow it", given.stdout)[1])
        assert "The earlier brief in this conversation still applies." in short.read_text("utf-8")
        assert str(folder.resolve().as_posix()) in short.read_text("utf-8")
        assert "If this session can't reach it, start a new worker subagent with" in given.stdout
        settings = (folder / "forge.toml").read_text("utf-8")
        settings_bytes = (folder / "forge.toml").read_bytes()
        before = repo.git("rev-parse", "HEAD", cwd=folder)
        (folder / "forge.toml").write_text(settings + "[[[ not settings\n", "utf-8")
        # The item's pull request is published, so its record is refreshed with the question.
        with (repo.path / ".git/forge/events.jsonl").open("a", encoding="utf-8") as events:
            events.write(json.dumps({"id": "published", "item": "BOARD/HELP", "round": 1,
                                     "event": "pull request published", "at": "2026-10-01T00:00:00+00:00"}) + "\n")
        gh.respond("pr", "list", stdout=json.dumps([{"number": 7, "state": "OPEN", "body": "<!-- forge:begin -->\nOld record\n<!-- forge:end -->",
                                                     "isDraft": False}]))
        gh.respond("pr", "edit")
        asked = handback("BOARD/HELP", number, "Report: Done.\n\nQuestion: Which colour?", cwd=folder)
        assert any(call[:3] == ["pr", "edit", "7"] for call in gh.calls())
        assert asked.returncode == 0, asked.stdout + asked.stderr
        assert (folder / "forge.toml").read_text("utf-8") == settings
        assert repo.git("status", "--porcelain", cwd=folder) == ""
        assert repo.git("rev-parse", "HEAD", cwd=folder) == before
        assert "Question: Which colour?" in asked.stdout
        waiting = host.forge("work", "BOARD/HELP")
        assert waiting.returncode == 1 and "Which colour?" in waiting.stderr

        # A round that commits its work and a forge.toml change, pin included, hands back from
        # the item's checkout: no nudge, and the settings change is reversed in a new commit.
        given, _, number = handout("BOARD/HELP", "worker", "--note", "Blue.")
        assert "start a new session in" not in given.stdout
        assert repo.git("status", "--porcelain", "-uall", cwd=repo.path) == ""
        assert repo.git("status", "--porcelain", "-uall", cwd=folder) == ""
        handed = repo.git("rev-parse", "HEAD", cwd=folder)
        (folder / "web/help.py").write_text("WORDS = {'done': 'Done'}\n", "utf-8")
        (folder / "forge.toml").write_text(settings.replace(version, "v9.9.9"), "utf-8")
        repo.git("commit", "--allow-empty", "-q", "-am", "Finish the words and try another release", cwd=folder)
        finished = handback("BOARD/HELP", number, "Report: Committed everything.", cwd=folder)
        assert finished.returncode == 0, finished.stdout + finished.stderr
        assert "Send this to subagent" not in finished.stdout and "Warning" not in finished.stdout
        assert lane("BOARD/HELP") == []
        assert (folder / "forge.toml").read_text("utf-8") == settings
        assert repo.git("status", "--porcelain", cwd=folder) == ""
        assert repo.git("log", "-1", "--format=%s", cwd=folder) == (
            "Restore forge.toml; settings change in their own fix")
        assert repo.git("rev-list", "--count", f"{handed}..HEAD", cwd=folder) == "2"
        assert (folder / "forge.toml").read_bytes() == settings_bytes

        # A round that merges the default branch after main's forge.toml changed keeps main's
        # settings: only the worker's own edits come back (issue 921).
        _, _, number = handout("BOARD/HELP", "worker")
        main = repo.git("rev-parse", "origin/main", cwd=folder)
        newer = settings_bytes + b"# A setting main changed\r\n"
        index = tmp_path / "main-index"
        plumbing = {**os.environ, "GIT_INDEX_FILE": str(index)}
        # Raw Git objects must keep the fixture bytes; text stdin translates Windows newlines.
        git = lambda *args, **kw: subprocess.run(["git", *args], cwd=folder, env=plumbing,
                                                 capture_output=True, check=True, **kw).stdout.decode("ascii").strip()
        git("read-tree", main)
        blob = git("hash-object", "-w", "--stdin", input=newer)
        git("update-index", "--cacheinfo", f"100644,{blob},forge.toml")
        moved = git("commit-tree", git("write-tree"), "-p", main, "-m", "Main changes a setting")
        repo.git("update-ref", "refs/remotes/origin/main", moved, cwd=folder)
        no_hooks = tmp_path / "no-hooks"
        no_hooks.mkdir()
        repo.git("-c", f"core.hooksPath={no_hooks.as_posix()}", "merge", "-q", "--no-edit", "origin/main", cwd=folder)
        merged = handback("BOARD/HELP", number, "Report: Merged main.", cwd=folder)
        assert merged.returncode == 0, merged.stdout + merged.stderr
        assert "Restored forge.toml" not in merged.stdout
        assert (folder / "forge.toml").read_bytes() == newer
        assert repo.git("log", "-1", "--format=%s", cwd=folder) != (
            "Restore forge.toml; settings change in their own fix")
        repo.git("update-ref", "refs/remotes/origin/main", main, cwd=folder)
        repo.git("-c", f"core.hooksPath={no_hooks.as_posix()}", "reset", "-q", "--hard", "HEAD~1", cwd=folder)

        # A fix uses the fixer role; land stops at the handout and closes after the hand-back.
        made = repo.forge("fix", "start", "Tidy the words", "--done", "The words read well",
                          "--slug", "tidy-words")
        assert made.returncode == 0, made.stdout + made.stderr
        fix = next(Path(line[9:]) for line in repo.git("worktree", "list", "--porcelain").splitlines()
                   if line.startswith("worktree ") and line.endswith("tidy-words"))
        with (home / "config.toml").open("a", encoding="utf-8") as trusted:
            trusted.write(f'[projects.{json.dumps(str(fix))}]\ntrust_level = "trusted"\n')
        # Close's failed test run makes this round a fix round.
        # Declare scope so file-queue ordering lets tidy-words run beside BOARD/HELP.
        record = fix / ".factory/fixes/tidy-words.json"
        record.write_text(json.dumps({**json.loads(record.read_text("utf-8")),
                                      "tests": "FAILED tests/test_words.py",
                                      "scope": ["words.txt"]}), "utf-8")
        gh.respond("pr", "list", stdout="[]")
        landed = host.forge("land", "tidy-words")
        assert landed.returncode == 0, landed.stdout + landed.stderr
        assert "background fixer subagent" in landed.stdout
        assert "Next: run the subagent, forge handback tidy-words, then forge land tidy-words" in landed.stdout
        assert "Closing" not in landed.stdout
        assert json.loads(record.read_text("utf-8"))["status"] == "fixing"
        again = host.forge("land", "tidy-words")
        assert again.returncode == 0, again.stdout + again.stderr
        assert "Next: run the subagent, forge handback tidy-words" in again.stdout
        assert "Closing" not in again.stdout
        # A round that commits nothing still closes after its hand-back.
        number = int(re.search(r"--round (\d+)", landed.stdout)[1])
        assert handback("tidy-words", number, "Report: Tidied.").returncode == 0
        assert "Closing tidy-words." in host.forge("land", "tidy-words").stdout

        if tool == "codex":
            # Under both tools and split, a failed Claude design run falls back to this Codex
            # session's own frontend subagent, with no Codex SDK.
            assert repo.forge("task", "start", "BOARD/PAGE").returncode == 0
            page = repo.path.parent / f"{repo.path.name}-BOARD-PAGE"
            (page / "forge.toml").write_text((page / "forge.toml").read_text("utf-8").replace(
                'tools = "codex"\nworkers = "claude"', 'tools = "both"\nworkers = "split"'), "utf-8")
            repo.git("commit", "--allow-empty", "-q", "-am", "Both tools, split workers", cwd=page)
            codex_log = repo.bin / "codex-app-server.jsonl"
            codex_before = codex_log.read_text("utf-8") if codex_log.exists() else ""
            monkeypatch.setenv("STUB_CLAUDE_EXIT", "3")
            fell = handout("BOARD/PAGE", "frontend")[0]
            monkeypatch.delenv("STUB_CLAUDE_EXIT")
            assert "fell back to Codex" in fell.stdout
            assert "because Claude failed this design round" in fell.stdout
            # Old contract: native Codex handbacks never launched codex-app-server.
            # New contract (FORGE-COST-1): handback queries read-only thread/resume usage replay
            # with no turn/start or thread/start; the design fallback itself must not launch it.
            codex_after = codex_log.read_text("utf-8") if codex_log.exists() else ""
            assert len(calls(claude_log)) == 1
            assert '"turn/start"' not in codex_after and '"thread/start"' not in codex_after
            assert codex_after == codex_before

            # With one tool and no session open, nothing runs.
            monkeypatch.delenv("CODEX_THREAD_ID")
            head = repo.git("rev-parse", "HEAD", cwd=folder)
            refused = repo.forge("work", "BOARD/HELP")
            assert refused.returncode == 1
            assert "none is open here, so nothing ran" in refused.stderr
            assert repo.git("rev-parse", "HEAD", cwd=folder) == head
            return

        # Under split, a user-facing part coordinated from Claude Code is a frontend subagent.
        assert repo.forge("task", "start", "BOARD/PAGE").returncode == 0
        page = repo.path.parent / f"{repo.path.name}-BOARD-PAGE"
        (page / "forge.toml").write_text((page / "forge.toml").read_text("utf-8").replace(
            'workers = "claude"', 'workers = "split"'), "utf-8")
        repo.git("commit", "--allow-empty", "-q", "-am", "Split workers", cwd=page)
        handout("BOARD/PAGE", "frontend")
        assert calls(claude_log) == []
    finally:
        host.close()


def _usage_receipts(repo, item: str, cwd: Path | None = None) -> list[dict]:
    target = str(cwd or repo.path)
    script = (
        "import json, sys; from pathlib import Path; "
        "from forge import event_log, run_usage; "
        "print(json.dumps(run_usage.attempts(event_log.read(Path(sys.argv[1])), item=sys.argv[2])))"
    )
    done = subprocess.run(
        [sys.executable, "-c", script, target, item],
        capture_output=True, text=True, check=True,
    )
    return json.loads(done.stdout)


def _usage_totals(repo, item: str, cwd: Path | None = None) -> dict:
    target = str(cwd or repo.path)
    script = (
        "import json, sys; from pathlib import Path; "
        "from forge import event_log, run_usage; "
        "print(json.dumps(run_usage.totals(event_log.read(Path(sys.argv[1])), item=sys.argv[2])))"
    )
    done = subprocess.run(
        [sys.executable, "-c", script, target, item],
        capture_output=True, text=True, check=True,
    )
    return json.loads(done.stdout)


def _wait_for_path(path: Path, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert path.exists(), f"Timed out waiting for {path}"


def _has_usage(receipt: dict) -> bool:
    return any(type(receipt.get(field)) is int for field in (
        "uncached_input_tokens", "cache_read_tokens", "cache_write_5m_tokens",
        "cache_write_1h_tokens", "cache_write_tokens", "output_tokens", "reasoning_tokens",
    ))


def _write_claude_stub(repo, body: str) -> None:
    _install(repo.bin, "claude", body)


@pytest.mark.platform
def test_12_native_usage_records_claude_and_codex_builds(repo, gh, monkeypatch, tmp_path):
    """Native Claude Code SubagentStop and Codex thread/resume replay record exact per-attempt receipts."""
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.path = client
    gh.respond("pr", "list", stdout="[]")
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "parent-sess")
    repo.write("forge.local.toml", 'workers = "claude"\n')
    assert repo.forge("fix", "start", "Usage fix", "--done", "Usage is recorded", "--kind", "mechanical").returncode == 0
    item = "usage-fix"

    # Stub claude auth status --json with configurable status, exit code and optional probe barrier.
    _write_claude_stub(
        repo,
        "#!/usr/bin/env python3\n"
        "import os, pathlib, sys, time\n"
        "if sys.argv[1:4] == ['auth', 'status', '--json']:\n"
        "    if started := os.environ.get('STUB_CLAUDE_AUTH_STARTED'):\n"
        "        pathlib.Path(started).write_text('started', encoding='utf-8')\n"
        "    if wait_for := os.environ.get('STUB_CLAUDE_AUTH_WAIT_FOR'):\n"
        "        deadline = time.monotonic() + 10\n"
        "        while not pathlib.Path(wait_for).exists() and time.monotonic() < deadline:\n"
        "            time.sleep(0.02)\n"
        "    code = int(os.environ.get('STUB_CLAUDE_AUTH_EXIT', '0'))\n"
        "    print(os.environ.get('STUB_CLAUDE_AUTH_JSON', ''))\n"
        "    sys.exit(code)\n"
        "sys.exit(1)\n",
    )
    parent_transcript = tmp_path / "parent.jsonl"
    parent_transcript.write_text(json.dumps({
        "type": "assistant",
        "message": {"id": "parent-msg", "model": "claude-opus-4-6",
                    "usage": {"input_tokens": 99999, "output_tokens": 99999}},
    }) + "\n", encoding="utf-8")
    child_transcript = tmp_path / "child-1.jsonl"
    child_transcript.write_text("\n".join([
        # Duplicate content blocks for the same provider response: count once at max output_tokens.
        # Include both 5m and 1h cache-write buckets so neither can be collapsed into the other.
        json.dumps({"type": "assistant", "message": {
            "id": "resp-1", "model": "claude-sonnet-4-5",
            "usage": {"input_tokens": 100, "cache_read_input_tokens": 40,
                      "cache_creation_input_tokens": 35, "output_tokens": 10,
                      "cache_creation": {"ephemeral_5m_input_tokens": 20, "ephemeral_1h_input_tokens": 15}},
        }}),
        json.dumps({"type": "assistant", "message": {
            "id": "resp-1", "model": "claude-sonnet-4-5",
            "usage": {"input_tokens": 100, "cache_read_input_tokens": 40,
                      "cache_creation_input_tokens": 35, "output_tokens": 25,
                      "cache_creation": {"ephemeral_5m_input_tokens": 20, "ephemeral_1h_input_tokens": 15}},
        }}),
        "RAW-SECRET-TOKEN-CANARY",
    ]) + "\n", encoding="utf-8")
    unrelated_transcript = tmp_path / "unrelated-child.jsonl"
    unrelated_transcript.write_text(json.dumps({
        "type": "assistant",
        "message": {"id": "unrelated-msg", "model": "claude-sonnet-4-5",
                    "usage": {"input_tokens": 55555, "output_tokens": 55555}},
    }) + "\n", encoding="utf-8")

    host = Session(repo, tmp_path / "claude-host", "claude-session")
    try:
        # 1. Stop BEFORE handback (plan billing, both 5m and 1h cache-write buckets).
        monkeypatch.setenv("STUB_CLAUDE_AUTH_JSON", json.dumps({
            "loggedIn": True, "apiProvider": "firstParty", "authMethod": "claude.ai",
        }))
        offered = host.forge("work", item)
        assert offered.returncode == 0, offered.stdout + offered.stderr
        r1 = int(re.search(r"--round (\d+)", offered.stdout)[1])
        stop_payload = {
            "hook_event_name": "SubagentStop",
            "session_id": "parent-sess",
            "agent_id": "child-1",
            "cwd": str(repo.path),
            "transcript_path": str(parent_transcript),
            "agent_transcript_path": str(child_transcript),
        }
        hook_cmd = json.loads((repo.path / ".claude/settings.json").read_text("utf-8"))["hooks"]["SubagentStop"][0]["hooks"][0]["command"]
        # An unrelated internal helper in the same session exits 0 and must not leak into child-1.
        internal = {
            **stop_payload,
            "agent_id": "internal-helper",
            "agent_transcript_path": str(unrelated_transcript),
        }
        internal_run = subprocess.run(["sh", "-c", hook_cmd], input=json.dumps(internal),
                                      cwd=repo.path, capture_output=True, text=True)
        assert internal_run.returncode == 0 and internal_run.stdout == ""
        stop1 = subprocess.run(["sh", "-c", hook_cmd], input=json.dumps(stop_payload),
                               cwd=repo.path, capture_output=True, text=True)
        assert stop1.returncode == 0 and stop1.stdout == ""
        hb1 = host.forge("handback", item, "--round", str(r1), "--subagent", "child-1",
                         "--text", "Report: First round done.")
        assert hb1.returncode == 0, hb1.stdout + hb1.stderr
        [rec1] = _usage_receipts(repo, item)
        assert rec1["activity"] == "build"
        assert rec1["family"] == "claude"
        assert rec1["billing"] == "plan"
        assert rec1["model"] == "claude-sonnet-4-5"
        assert rec1["uncached_input_tokens"] == 100
        assert rec1["cache_read_tokens"] == 40
        assert rec1["cache_write_5m_tokens"] == 20
        assert rec1["cache_write_1h_tokens"] == 15
        assert rec1["cache_write_tokens"] is None
        assert rec1["output_tokens"] == 25
        serialized = json.dumps(rec1)
        assert "RAW-SECRET-TOKEN-CANARY" not in serialized
        assert str(child_transcript) not in serialized
        assert str(parent_transcript) not in serialized

        # 2. Resumed agent, handback BEFORE stop (api_key billing, unspecified cache-write duration).
        child_transcript.write_text(child_transcript.read_text("utf-8") + json.dumps({
            "type": "assistant",
            "message": {"id": "resp-2", "model": "claude-sonnet-4-5",
                        "usage": {"input_tokens": 50, "cache_creation_input_tokens": 25, "output_tokens": 12}},
        }) + "\n", encoding="utf-8")
        monkeypatch.setenv("STUB_CLAUDE_AUTH_JSON", json.dumps({
            "loggedIn": True, "apiProvider": "firstParty", "authMethod": "api_key",
        }))
        offered2 = host.forge("work", item)
        assert offered2.returncode == 0, offered2.stdout + offered2.stderr
        r2 = int(re.search(r"--round (\d+)", offered2.stdout)[1])
        hb2 = host.forge("handback", item, "--round", str(r2), "--subagent", "child-1",
                         "--text", "Report: Second round done.")
        assert hb2.returncode == 0, hb2.stdout + hb2.stderr
        stop2 = subprocess.run(["sh", "-c", hook_cmd], input=json.dumps(stop_payload),
                               cwd=repo.path, capture_output=True, text=True)
        assert stop2.returncode == 0 and stop2.stdout == ""
        # Repeated stop signal leaves totals unchanged.
        before_dup = _usage_totals(repo, item)
        stop2_dup = subprocess.run(["sh", "-c", hook_cmd], input=json.dumps(stop_payload),
                                   cwd=repo.path, capture_output=True, text=True)
        assert stop2_dup.returncode == 0 and stop2_dup.stdout == ""
        assert _usage_totals(repo, item) == before_dup
        recs = _usage_receipts(repo, item)
        assert len(recs) == 2
        assert recs[1]["billing"] == "api_key"
        assert recs[1]["uncached_input_tokens"] == 50
        assert recs[1]["cache_write_5m_tokens"] is None
        assert recs[1]["cache_write_1h_tokens"] is None
        assert recs[1]["cache_write_tokens"] == 25
        assert recs[1]["output_tokens"] == 12

        # 3. Resumed agent, stop BEFORE handback with nonempty transcript (only resp-3 counted).
        child_transcript.write_text(child_transcript.read_text("utf-8") + json.dumps({
            "type": "assistant",
            "message": {"id": "resp-3", "model": "claude-sonnet-4-5",
                        "usage": {"input_tokens": 70, "output_tokens": 18}},
        }) + "\n", encoding="utf-8")
        monkeypatch.setenv("STUB_CLAUDE_AUTH_JSON", json.dumps({
            "loggedIn": True, "apiProvider": "firstParty", "authMethod": "claude.ai",
        }))
        offered3 = host.forge("work", item)
        assert offered3.returncode == 0, offered3.stdout + offered3.stderr
        r3 = int(re.search(r"--round (\d+)", offered3.stdout)[1])
        stop3 = subprocess.run(["sh", "-c", hook_cmd], input=json.dumps(stop_payload),
                               cwd=repo.path, capture_output=True, text=True)
        assert stop3.returncode == 0 and stop3.stdout == ""
        hb3 = host.forge("handback", item, "--round", str(r3), "--subagent", "child-1",
                         "--text", "Report: Third round done.")
        assert hb3.returncode == 0, hb3.stdout + hb3.stderr
        recs = _usage_receipts(repo, item)
        assert len(recs) == 3
        assert recs[2]["billing"] == "plan"
        assert recs[2]["uncached_input_tokens"] == 70
        assert recs[2]["output_tokens"] == 18

        # 4. Missing intermediate count (round 4 misses stop) must leave round 5 unknown,
        # then re-baseline round 5 so round 6 reports only resp-6.
        offered4 = host.forge("work", item)
        assert offered4.returncode == 0, offered4.stdout + offered4.stderr
        r4 = int(re.search(r"--round (\d+)", offered4.stdout)[1])
        hb4 = host.forge("handback", item, "--round", str(r4), "--subagent", "child-1",
                         "--text", "Report: Fourth round missed stop.")
        assert hb4.returncode == 0, hb4.stdout + hb4.stderr
        child_transcript.write_text(child_transcript.read_text("utf-8") + "\n".join([
            json.dumps({"type": "assistant", "message": {
                "id": "resp-4", "model": "claude-sonnet-4-5",
                "usage": {"input_tokens": 900, "output_tokens": 90}}}),
            json.dumps({"type": "assistant", "message": {
                "id": "resp-5", "model": "claude-sonnet-4-5",
                "usage": {"input_tokens": 60, "output_tokens": 15}}}),
        ]) + "\n", encoding="utf-8")
        offered5 = host.forge("work", item)
        assert offered5.returncode == 0, offered5.stdout + offered5.stderr
        r5 = int(re.search(r"--round (\d+)", offered5.stdout)[1])
        stop5 = subprocess.run(["sh", "-c", hook_cmd], input=json.dumps(stop_payload),
                               cwd=repo.path, capture_output=True, text=True)
        assert stop5.returncode == 0 and stop5.stdout == ""
        hb5 = host.forge("handback", item, "--round", str(r5), "--subagent", "child-1",
                         "--text", "Report: Fifth round after gap.")
        assert hb5.returncode == 0, hb5.stdout + hb5.stderr
        recs = _usage_receipts(repo, item)
        assert len(recs) == 5
        assert not _has_usage(recs[3])
        assert not _has_usage(recs[4])

        # 5. Handback completes AND round 7 is offered while round 6's billing probe is running:
        # round 6's stop must still attach to round 6 and baseline round 7 accurately.
        child_transcript.write_text(child_transcript.read_text("utf-8") + json.dumps({
            "type": "assistant",
            "message": {"id": "resp-6", "model": "claude-sonnet-4-5",
                        "usage": {"input_tokens": 33, "output_tokens": 11}},
        }) + "\n", encoding="utf-8")
        started_marker = tmp_path / "auth-started"
        release_marker = tmp_path / "auth-release"
        monkeypatch.setenv("STUB_CLAUDE_AUTH_STARTED", str(started_marker))
        monkeypatch.setenv("STUB_CLAUDE_AUTH_WAIT_FOR", str(release_marker))
        offered6 = host.forge("work", item)
        assert offered6.returncode == 0, offered6.stdout + offered6.stderr
        r6 = int(re.search(r"--round (\d+)", offered6.stdout)[1])
        hook_proc = subprocess.Popen(
            ["sh", "-c", hook_cmd], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=repo.path, text=True,
        )
        try:
            assert hook_proc.stdin is not None
            hook_proc.stdin.write(json.dumps(stop_payload))
            hook_proc.stdin.close()
            hook_proc.stdin = None
            _wait_for_path(started_marker)
            hb6 = host.forge("handback", item, "--round", str(r6), "--subagent", "child-1",
                             "--text", "Report: Sixth round finished during probe.")
            assert hb6.returncode == 0, hb6.stdout + hb6.stderr
            # Offer round 7 (resuming child-1) BEFORE releasing round 6's billing probe.
            offered7 = host.forge("work", item)
            assert offered7.returncode == 0, offered7.stdout + offered7.stderr
            r7 = int(re.search(r"--round (\d+)", offered7.stdout)[1])
            release_marker.touch()
            out, err = hook_proc.communicate(timeout=10)
            assert hook_proc.returncode == 0 and out == "", (out, err)
        finally:
            release_marker.touch()
            if hook_proc.poll() is None:
                hook_proc.kill()
                hook_proc.wait(timeout=5)
            monkeypatch.delenv("STUB_CLAUDE_AUTH_STARTED", raising=False)
            monkeypatch.delenv("STUB_CLAUDE_AUTH_WAIT_FOR", raising=False)
        child_transcript.write_text(child_transcript.read_text("utf-8") + json.dumps({
            "type": "assistant",
            "message": {"id": "resp-7", "model": "claude-sonnet-4-5",
                        "usage": {"input_tokens": 22, "output_tokens": 8}},
        }) + "\n", encoding="utf-8")
        stop7 = subprocess.run(["sh", "-c", hook_cmd], input=json.dumps(stop_payload),
                               cwd=repo.path, capture_output=True, text=True)
        assert stop7.returncode == 0 and stop7.stdout == ""
        hb7 = host.forge("handback", item, "--round", str(r7), "--subagent", "child-1",
                         "--text", "Report: Seventh round after overlapping probe.")
        assert hb7.returncode == 0, hb7.stdout + hb7.stderr
        recs = _usage_receipts(repo, item)
        assert len(recs) == 7
        assert recs[5]["billing"] == "plan"
        assert recs[5]["uncached_input_tokens"] == 33
        assert recs[5]["output_tokens"] == 11
        assert recs[6]["billing"] == "plan"
        assert recs[6]["uncached_input_tokens"] == 22
        assert recs[6]["output_tokens"] == 8

        # 6. Unavailable auth (nonzero exit) with a fresh response -> unknown billing, real tokens kept.
        child_transcript.write_text(child_transcript.read_text("utf-8") + json.dumps({
            "type": "assistant",
            "message": {"id": "resp-8", "model": "claude-sonnet-4-5",
                        "usage": {"input_tokens": 29, "output_tokens": 7}},
        }) + "\n", encoding="utf-8")
        monkeypatch.setenv("STUB_CLAUDE_AUTH_EXIT", "1")
        monkeypatch.setenv("STUB_CLAUDE_AUTH_JSON", "")
        offered8 = host.forge("work", item)
        assert offered8.returncode == 0, offered8.stdout + offered8.stderr
        r8 = int(re.search(r"--round (\d+)", offered8.stdout)[1])
        subprocess.run(["sh", "-c", hook_cmd], input=json.dumps(stop_payload),
                       cwd=repo.path, capture_output=True, text=True, check=True)
        hb8 = host.forge("handback", item, "--round", str(r8), "--subagent", "child-1",
                         "--text", "Report: Eighth round unavailable auth.")
        assert hb8.returncode == 0, hb8.stdout + hb8.stderr
        monkeypatch.delenv("STUB_CLAUDE_AUTH_EXIT", raising=False)

        # Ambiguous env override -> unknown billing; parent transcript path rejected -> unknown usage.
        monkeypatch.setenv("STUB_CLAUDE_AUTH_JSON", json.dumps({
            "loggedIn": True, "apiProvider": "firstParty", "authMethod": "claude.ai",
        }))
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-override-test")
        offered9 = host.forge("work", item)
        assert offered9.returncode == 0, offered9.stdout + offered9.stderr
        r9 = int(re.search(r"--round (\d+)", offered9.stdout)[1])
        parent_only = {**stop_payload, "agent_transcript_path": str(parent_transcript)}
        subprocess.run(["sh", "-c", hook_cmd], input=json.dumps(parent_only),
                       cwd=repo.path, capture_output=True, text=True, check=True)
        hb9 = host.forge("handback", item, "--round", str(r9), "--subagent", "child-1",
                         "--text", "Report: Ninth round env override.")
        assert hb9.returncode == 0, hb9.stdout + hb9.stderr
        recs = _usage_receipts(repo, item)
        assert len(recs) == 9
        assert recs[7]["billing"] == "unknown"
        assert recs[7]["uncached_input_tokens"] == 29
        assert recs[7]["output_tokens"] == 7
        assert recs[8]["billing"] == "unknown"
        assert not _has_usage(recs[8])
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        # 7. Cancellation keeps a receipt with unknown usage.
        offered10 = host.forge("work", item)
        assert offered10.returncode == 0, offered10.stdout + offered10.stderr
        stopped = host.forge("stop", item, input="y\n")
        assert stopped.returncode == 0, stopped.stdout + stopped.stderr
        recs = _usage_receipts(repo, item)
        assert len(recs) == 10
        assert recs[9]["status"] == "interrupted"
        assert not _has_usage(recs[9])

        # Fresh client first-build totals via production reader.
        totals = _usage_totals(repo, item)
        assert totals["attempts"] == 10
        assert totals["with_usage"] == 6
        assert totals["unknown"] == 4
        dropped = repo.forge("fix", "drop", item, "--because", "Finished usage check.")
        assert dropped.returncode == 0, dropped.stdout + dropped.stderr

        # Foreign-session stop must not attribute usage to a matching offer when handed back.
        assert repo.forge("fix", "start", "Foreign session", "--done", "Foreign excluded", "--kind", "mechanical").returncode == 0
        foreign_item = "foreign-session"
        fo = host.forge("work", foreign_item)
        assert fo.returncode == 0, fo.stdout + fo.stderr
        fr = int(re.search(r"--round (\d+)", fo.stdout)[1])
        other_sess = {
            **stop_payload,
            "session_id": "other-session",
            "agent_id": "foreign-agent",
            "agent_transcript_path": str(unrelated_transcript),
        }
        foreign_run = subprocess.run(["sh", "-c", hook_cmd], input=json.dumps(other_sess),
                                     cwd=repo.path, capture_output=True, text=True)
        assert foreign_run.returncode == 0 and foreign_run.stdout == ""
        fhb = host.forge("handback", foreign_item, "--round", str(fr), "--subagent", "foreign-agent",
                         "--text", "Report: Handback after foreign stop.")
        assert fhb.returncode == 0, fhb.stdout + fhb.stderr
        [foreign_rec] = _usage_receipts(repo, foreign_item)
        assert not _has_usage(foreign_rec)
        dropped = repo.forge("fix", "drop", foreign_item, "--because", "Finished foreign session check.")
        assert dropped.returncode == 0, dropped.stdout + dropped.stderr

        # 8. Fresh offer race: handback finishes AND round 2 is offered while round 1's probe runs.
        assert repo.forge("fix", "start", "Fresh race", "--done", "Race stop kept", "--kind", "mechanical").returncode == 0
        race_item = "fresh-race"
        race_transcript = tmp_path / "race-child.jsonl"
        race_transcript.write_text(json.dumps({
            "type": "assistant",
            "message": {"id": "race-1", "model": "claude-sonnet-4-5",
                        "usage": {"input_tokens": 41, "output_tokens": 9}},
        }) + "\n", encoding="utf-8")
        started2 = tmp_path / "auth-started-2"
        release2 = tmp_path / "auth-release-2"
        monkeypatch.setenv("STUB_CLAUDE_AUTH_STARTED", str(started2))
        monkeypatch.setenv("STUB_CLAUDE_AUTH_WAIT_FOR", str(release2))
        ro = host.forge("work", race_item)
        assert ro.returncode == 0, ro.stdout + ro.stderr
        rr = int(re.search(r"--round (\d+)", ro.stdout)[1])
        race_payload = {
            "hook_event_name": "SubagentStop",
            "session_id": "parent-sess",
            "agent_id": "race-child",
            "cwd": str(repo.path),
            "transcript_path": str(parent_transcript),
            "agent_transcript_path": str(race_transcript),
        }
        race_proc = subprocess.Popen(
            ["sh", "-c", hook_cmd], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=repo.path, text=True,
        )
        try:
            assert race_proc.stdin is not None
            race_proc.stdin.write(json.dumps(race_payload))
            race_proc.stdin.close()
            race_proc.stdin = None
            _wait_for_path(started2)
            rhb = host.forge("handback", race_item, "--round", str(rr), "--subagent", "race-child",
                             "--text", "Report: Fresh race round 1 done.")
            assert rhb.returncode == 0, rhb.stdout + rhb.stderr
            # Resume race-child BEFORE releasing round 1's billing probe.
            ro2 = host.forge("work", race_item)
            assert ro2.returncode == 0, ro2.stdout + ro2.stderr
            rr2 = int(re.search(r"--round (\d+)", ro2.stdout)[1])
            release2.touch()
            out, err = race_proc.communicate(timeout=10)
            assert race_proc.returncode == 0 and out == "", (out, err)
        finally:
            release2.touch()
            if race_proc.poll() is None:
                race_proc.kill()
                race_proc.wait(timeout=5)
            monkeypatch.delenv("STUB_CLAUDE_AUTH_STARTED", raising=False)
            monkeypatch.delenv("STUB_CLAUDE_AUTH_WAIT_FOR", raising=False)
        race_transcript.write_text(race_transcript.read_text("utf-8") + json.dumps({
            "type": "assistant",
            "message": {"id": "race-2", "model": "claude-sonnet-4-5",
                        "usage": {"input_tokens": 19, "output_tokens": 5}},
        }) + "\n", encoding="utf-8")
        rstop2 = subprocess.run(["sh", "-c", hook_cmd], input=json.dumps(race_payload),
                                cwd=repo.path, capture_output=True, text=True)
        assert rstop2.returncode == 0 and rstop2.stdout == ""
        rhb2 = host.forge("handback", race_item, "--round", str(rr2), "--subagent", "race-child",
                          "--text", "Report: Fresh race round 2 done.")
        assert rhb2.returncode == 0, rhb2.stdout + rhb2.stderr
        race_recs = _usage_receipts(repo, race_item)
        assert len(race_recs) == 2
        assert race_recs[0]["billing"] == "plan"
        assert race_recs[0]["uncached_input_tokens"] == 41
        assert race_recs[0]["output_tokens"] == 9
        assert race_recs[1]["billing"] == "plan"
        assert race_recs[1]["uncached_input_tokens"] == 19
        assert race_recs[1]["output_tokens"] == 5
        dropped = repo.forge("fix", "drop", race_item, "--because", "Finished fresh race check.")
        assert dropped.returncode == 0, dropped.stdout + dropped.stderr
    finally:
        host.close()

    # 5. Codex native work replays child usage via thread/resume with NO turn/start.
    _install(repo.bin, "codex-app-server", (ROOT / "tests/stubs/codex-app-server").read_text("utf-8"))
    monkeypatch.setenv("CODEX_BIN", str(repo.bin / (
        "codex-app-server.cmd" if os.name == "nt" else "codex-app-server")))
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "codex-parent-thread")
    monkeypatch.setenv("STUB_CODEX_ACCOUNT", "chatgpt")
    monkeypatch.setenv("STUB_CODEX_REPLAY_DELAY_MS", "150")
    monkeypatch.setenv("STUB_CODEX_REPLAY_USAGE", json.dumps({
        "codex-child-1": {"inputTokens": 300, "cachedInputTokens": 100, "outputTokens": 40, "reasoningOutputTokens": 10},
        "__other__": {"inputTokens": 88888, "outputTokens": 88888},
    }))
    (repo.path / "forge.local.toml").unlink(missing_ok=True)
    toml = repo.path / "forge.toml"
    toml.write_text(toml.read_text("utf-8").replace(
        'workers = "claude"', 'tools = "codex"\nworkers = "codex"\ncodex_fast = "needed"'), "utf-8")
    no_hooks = tmp_path / "no-hooks"
    no_hooks.mkdir(exist_ok=True)
    repo.git("-c", f"core.hooksPath={no_hooks.as_posix()}", "commit", "-q", "-m",
             "Configure native Codex usage", "--", "forge.toml")
    repo.git("-c", f"core.hooksPath={no_hooks.as_posix()}", "push", "-q", "origin", "main")
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    (codex_home / "config.toml").write_text(
        f'[projects.{json.dumps(str(repo.path))}]\ntrust_level = "trusted"\n', "utf-8")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    assert repo.forge("fix", "start", "Codex usage", "--done", "Codex usage recorded", "--kind", "mechanical").returncode == 0
    citem = "codex-usage"
    chost = Session(repo, tmp_path / "codex-host", "codex-session")
    try:
        co1 = chost.forge("work", citem)
        assert co1.returncode == 0, co1.stdout + co1.stderr
        cr1 = int(re.search(r"--round (\d+)", co1.stdout)[1])
        chb1 = chost.forge("handback", citem, "--round", str(cr1), "--subagent", "codex-child-1",
                           "--text", "Report: Codex round 1 done.")
        assert chb1.returncode == 0, chb1.stdout + chb1.stderr
        [crec1] = _usage_receipts(repo, citem)
        assert crec1["family"] == "codex"
        assert crec1["billing"] == "plan"
        assert crec1["uncached_input_tokens"] == 200
        assert crec1["cache_read_tokens"] == 100
        assert crec1["output_tokens"] == 40
        assert crec1["reasoning_tokens"] == 10
        log_text = (repo.bin / "codex-app-server.jsonl").read_text("utf-8")
        assert '"turn/start"' not in log_text
        assert '"thread/resume"' in log_text

        # Resumed Codex child counts only the delta above saved baseline.
        monkeypatch.setenv("STUB_CODEX_REPLAY_USAGE", json.dumps({
            "codex-child-1": {"inputTokens": 420, "cachedInputTokens": 150, "outputTokens": 65, "reasoningOutputTokens": 15},
        }))
        co2 = chost.forge("work", citem)
        assert co2.returncode == 0, co2.stdout + co2.stderr
        cr2 = int(re.search(r"--round (\d+)", co2.stdout)[1])
        chb2 = chost.forge("handback", citem, "--round", str(cr2), "--subagent", "codex-child-1",
                           "--text", "Report: Codex round 2 done.")
        assert chb2.returncode == 0, chb2.stdout + chb2.stderr
        crecs = _usage_receipts(repo, citem)
        assert len(crecs) == 2
        assert crecs[1]["uncached_input_tokens"] == 70
        assert crecs[1]["cache_read_tokens"] == 50
        assert crecs[1]["output_tokens"] == 25
        assert crecs[1]["reasoning_tokens"] == 5

        # Round 3 misses replay -> unknown; round 4 reports cumulative -> stays unknown while
        # saving a replacement baseline; round 5 reports cumulative -> recovers exact delta.
        monkeypatch.delenv("STUB_CODEX_REPLAY_USAGE", raising=False)
        co3 = chost.forge("work", citem)
        assert co3.returncode == 0, co3.stdout + co3.stderr
        cr3 = int(re.search(r"--round (\d+)", co3.stdout)[1])
        chb3 = chost.forge("handback", citem, "--round", str(cr3), "--subagent", "codex-child-1",
                           "--text", "Report: Codex round 3 missing replay.")
        assert chb3.returncode == 0, chb3.stdout + chb3.stderr
        monkeypatch.setenv("STUB_CODEX_REPLAY_USAGE", json.dumps({
            "codex-child-1": {"inputTokens": 900, "cachedInputTokens": 300, "outputTokens": 100, "reasoningOutputTokens": 20},
        }))
        co4 = chost.forge("work", citem)
        assert co4.returncode == 0, co4.stdout + co4.stderr
        cr4 = int(re.search(r"--round (\d+)", co4.stdout)[1])
        chb4 = chost.forge("handback", citem, "--round", str(cr4), "--subagent", "codex-child-1",
                           "--text", "Report: Codex round 4 after missing baseline.")
        assert chb4.returncode == 0, chb4.stdout + chb4.stderr
        monkeypatch.setenv("STUB_CODEX_REPLAY_USAGE", json.dumps({
            "codex-child-1": {"inputTokens": 990, "cachedInputTokens": 330, "outputTokens": 115, "reasoningOutputTokens": 25},
        }))
        co5 = chost.forge("work", citem)
        assert co5.returncode == 0, co5.stdout + co5.stderr
        cr5 = int(re.search(r"--round (\d+)", co5.stdout)[1])
        chb5 = chost.forge("handback", citem, "--round", str(cr5), "--subagent", "codex-child-1",
                           "--text", "Report: Codex round 5 recovered after re-baseline.")
        assert chb5.returncode == 0, chb5.stdout + chb5.stderr
        crecs = _usage_receipts(repo, citem)
        assert len(crecs) == 5
        assert not _has_usage(crecs[2])
        assert not _has_usage(crecs[3])
        assert crecs[4]["uncached_input_tokens"] == 60
        assert crecs[4]["cache_read_tokens"] == 30
        assert crecs[4]["output_tokens"] == 15
        assert crecs[4]["reasoning_tokens"] == 5
        dropped = repo.forge("fix", "drop", citem, "--because", "Finished Codex usage check.")
        assert dropped.returncode == 0, dropped.stdout + dropped.stderr

        # Parent-only Codex replay leaves child usage unknown.
        assert repo.forge("fix", "start", "Codex parent only", "--done", "Parent excluded", "--kind", "mechanical").returncode == 0
        pitem = "codex-parent-only"
        monkeypatch.setenv("STUB_CODEX_REPLAY_USAGE", json.dumps({
            "__other__": {"inputTokens": 77777, "outputTokens": 77777},
        }))
        po1 = chost.forge("work", pitem)
        assert po1.returncode == 0, po1.stdout + po1.stderr
        pr1 = int(re.search(r"--round (\d+)", po1.stdout)[1])
        phb1 = chost.forge("handback", pitem, "--round", str(pr1), "--subagent", "codex-child-parent-only",
                           "--text", "Report: Parent-only replay.")
        assert phb1.returncode == 0, phb1.stdout + phb1.stderr
        [prec] = _usage_receipts(repo, pitem)
        assert not _has_usage(prec)
    finally:
        chost.close()


# reason: calls a real signed-in Claude Code CLI and is opt-in via FORGE_LIVE_CLAUDE=1.
@pytest.mark.skipif(
    os.environ.get("FORGE_LIVE_CLAUDE") != "1",
    reason="calls a real signed-in Claude Code session: runs only with FORGE_LIVE_CLAUDE=1",
)
@pytest.mark.platform
def test_14_live_claude_subagent_stop_and_plan_billing(repo, gh, monkeypatch, tmp_path):
    """Opt-in live Claude Code check: async SubagentStop exit 2 lets subagents finish, and the installed hook records plan billing."""
    import shutil
    import uuid

    client, initialized = _fresh_client(repo, gh, tmp_path / "exit-check")
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    live_client, live_init = _fresh_client(repo, gh, tmp_path / "live-hook")
    assert live_init.returncode == 0, live_init.stdout + live_init.stderr
    # Remove the fixture's claude stub after sync so both the CLI runs and the
    # installed hook's auth probe invoke the signed-in claude binary while keeping
    # repo.bin/forge first on PATH.
    for name in ("claude", "claude.cmd"):
        (repo.bin / name).unlink(missing_ok=True)
    real_claude = shutil.which("claude")
    assert real_claude, "real claude CLI is required when FORGE_LIVE_CLAUDE=1"

    marker = tmp_path / "hook-ran"
    settings_path = client / ".claude" / "settings.json"
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    settings["hooks"]["SubagentStop"] = [{
        "hooks": [{
            "type": "command",
            "command": f"sh -c 'echo ran > {json.dumps(str(marker))}; exit 2'",
            "async": True,
        }],
    }]
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    exit_check = subprocess.run(
        [real_claude, "-p", "--no-session-persistence",
         "Spawn a minimal Task subagent that replies OK, wait for it, then reply DONE."],
        cwd=client, capture_output=True, text=True, timeout=120,
    )
    assert exit_check.returncode == 0, exit_check.stdout + exit_check.stderr
    assert "DONE" in exit_check.stdout
    _wait_for_path(marker, timeout=10.0)

    # Verify a real native offer and handback through the installed Forge SubagentStop hook
    # with the signed-in Claude Code host records plan billing and measured tokens.
    # Keep session persistence enabled so Claude Code writes the child transcript Forge reads.
    repo.path = live_client
    live_session_id = str(uuid.uuid4())
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", live_session_id)
    repo.write("forge.local.toml", 'workers = "claude"\n')
    started = repo.forge("fix", "start", "Live usage", "--done", "Plan billing recorded", "--kind", "mechanical")
    assert started.returncode == 0, started.stdout + started.stderr
    host = Session(repo, tmp_path / "live-claude-host", "claude-session")
    try:
        offered = host.forge("work", "live-usage")
        assert offered.returncode == 0, offered.stdout + offered.stderr
        round_num = int(re.search(r"--round (\d+)", offered.stdout)[1])
        run = subprocess.run(
            [real_claude, "-p", "--session-id", live_session_id,
             "--output-format", "stream-json", "--verbose",
             "Spawn a minimal Task subagent that replies OK, wait for it, then reply DONE."],
            cwd=live_client, capture_output=True, text=True, timeout=120,
        )
        assert run.returncode == 0, run.stdout + run.stderr
        agent_id = None
        for line in run.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                candidate = event.get("agent_id") or (
                    event.get("task_id") if event.get("subtype") in ("task_started", "task_notification") else None
                )
                if isinstance(candidate, str) and candidate.strip():
                    agent_id = candidate.strip()
        assert agent_id, f"Could not determine real subagent id from Claude stream-json output:\n{run.stdout}"
        handed_back = host.forge("handback", "live-usage", "--round", str(round_num),
                                 "--subagent", agent_id, "--text", "Report: Done.")
        assert handed_back.returncode == 0, handed_back.stdout + handed_back.stderr
        deadline = time.monotonic() + 10.0
        recs = _usage_receipts(repo, "live-usage")
        while (not recs or not _has_usage(recs[0])) and time.monotonic() < deadline:
            time.sleep(0.1)
            recs = _usage_receipts(repo, "live-usage")
        assert len(recs) == 1, recs
        assert recs[0]["billing"] == "plan", recs[0]
        assert _has_usage(recs[0]), recs[0]
    finally:
        host.close()
