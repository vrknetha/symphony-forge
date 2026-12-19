"""Build rounds for the coordinating app's tool run as that session's own subagents."""
import json
import os
import re
import subprocess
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
            whole = Path(re.search(r"(?i)start a new \w+ subagent with: Read (.+\.fresh\.md) and follow it",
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
        # forge.local.toml's model reaches the hand-out, which the role files can't carry.
        local = "gpt-6-local" if tool == "codex" else "claude-local"
        (repo.path / "forge.local.toml").write_text(
            f'[models.build]\nmodel = "{local}"\neffort = "low"\n', "utf-8")
        given, _, number = handout("BOARD/HELP", "worker", "--note", "Blue.")
        (repo.path / "forge.local.toml").unlink()
        assert f"Start it on {local} at low effort, over the role's own model." in given.stdout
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
        record = fix / ".factory/fixes/tidy-words.json"
        record.write_text(json.dumps({**json.loads(record.read_text("utf-8")),
                                      "tests": "FAILED tests/test_words.py"}), "utf-8")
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
            monkeypatch.setenv("STUB_CLAUDE_EXIT", "3")
            fell = handout("BOARD/PAGE", "frontend")[0]
            monkeypatch.delenv("STUB_CLAUDE_EXIT")
            assert "fell back to Codex" in fell.stdout
            assert "because Claude failed this design round" in fell.stdout
            assert len(calls(claude_log)) == 1 and not (repo.bin / "codex-app-server.jsonl").exists()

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
    common = Path(repo.git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=cwd or repo.path))
    events_path = common / "forge" / "events.jsonl"
    if not events_path.is_file():
        return []
    token_fields = (
        "uncached_input_tokens", "cache_read_tokens", "cache_write_5m_tokens",
        "cache_write_1h_tokens", "cache_write_tokens", "output_tokens", "reasoning_tokens",
    )
    by_id: dict[str, dict] = {}
    for line in events_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("event") != "usage attempt" or row.get("item") != item:
            continue
        aid = row.get("attempt_id")
        if not aid:
            continue
        if aid not in by_id:
            by_id[aid] = dict(row)
        else:
            merged = dict(by_id[aid])
            for key in ("run_id", "family", "model", "starter", "role", "thread_id", "ended_at"):
                if row.get(key):
                    merged[key] = row[key]
            if row.get("billing") and row["billing"] != "unknown":
                merged["billing"] = row["billing"]
            if row.get("status") in ("completed", "failed", "interrupted"):
                merged["status"] = row["status"]
            for field in token_fields:
                if type(row.get(field)) is int:
                    merged[field] = row[field]
            by_id[aid] = merged
    return list(by_id.values())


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
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    repo.write("forge.local.toml", 'workers = "claude"\n')
    assert repo.forge("fix", "start", "Usage fix", "--done", "Usage is recorded", "--kind", "mechanical").returncode == 0
    item = "usage-fix"

    # Stub claude auth status --json with configurable status via env.
    _write_claude_stub(
        repo,
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        "if sys.argv[1:4] == ['auth', 'status', '--json']:\n"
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
        json.dumps({"type": "assistant", "message": {
            "id": "resp-1", "model": "claude-sonnet-4-5",
            "usage": {"input_tokens": 100, "cache_read_input_tokens": 40,
                      "cache_creation_input_tokens": 20, "output_tokens": 10,
                      "cache_creation": {"ephemeral_5m_input_tokens": 20, "ephemeral_1h_input_tokens": 0}},
        }}),
        json.dumps({"type": "assistant", "message": {
            "id": "resp-1", "model": "claude-sonnet-4-5",
            "usage": {"input_tokens": 100, "cache_read_input_tokens": 40,
                      "cache_creation_input_tokens": 20, "output_tokens": 25,
                      "cache_creation": {"ephemeral_5m_input_tokens": 20, "ephemeral_1h_input_tokens": 0}},
        }}),
        "RAW-SECRET-TOKEN-CANARY",
    ]) + "\n", encoding="utf-8")

    host = Session(repo, tmp_path / "claude-host", "claude-session")
    try:
        # 1. Stop BEFORE handback (plan billing).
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
        assert rec1["output_tokens"] == 25
        serialized = json.dumps(rec1)
        assert "RAW-SECRET-TOKEN-CANARY" not in serialized
        assert str(child_transcript) not in serialized
        assert str(parent_transcript) not in serialized

        # 2. Resumed agent, handback BEFORE stop (api_key billing, only new resp-2 counted).
        child_transcript.write_text(child_transcript.read_text("utf-8") + json.dumps({
            "type": "assistant",
            "message": {"id": "resp-2", "model": "claude-sonnet-4-5",
                        "usage": {"input_tokens": 50, "output_tokens": 12}},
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
        stop2_dup = subprocess.run(["sh", "-c", hook_cmd], input=json.dumps(stop_payload),
                                   cwd=repo.path, capture_output=True, text=True)
        assert stop2_dup.returncode == 0 and stop2_dup.stdout == ""
        recs = _usage_receipts(repo, item)
        assert len(recs) == 2
        assert recs[1]["billing"] == "api_key"
        assert recs[1]["uncached_input_tokens"] == 50
        assert recs[1]["output_tokens"] == 12

        # 3. Ambiguous env override -> unknown billing; unavailable auth -> unknown billing;
        # parent transcript path rejected -> unknown usage.
        monkeypatch.setenv("STUB_CLAUDE_AUTH_JSON", json.dumps({
            "loggedIn": True, "apiProvider": "firstParty", "authMethod": "claude.ai",
        }))
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-override-test")
        offered3 = host.forge("work", item)
        assert offered3.returncode == 0, offered3.stdout + offered3.stderr
        r3 = int(re.search(r"--round (\d+)", offered3.stdout)[1])
        parent_only = {**stop_payload, "agent_transcript_path": str(parent_transcript)}
        subprocess.run(["sh", "-c", hook_cmd], input=json.dumps(parent_only),
                       cwd=repo.path, capture_output=True, text=True, check=True)
        hb3 = host.forge("handback", item, "--round", str(r3), "--subagent", "child-1",
                         "--text", "Report: Third round done.")
        assert hb3.returncode == 0, hb3.stdout + hb3.stderr
        recs = _usage_receipts(repo, item)
        assert len(recs) == 3
        assert recs[2]["billing"] == "unknown"
        assert not _has_usage(recs[2])
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        # 4. Cancellation keeps a receipt with unknown usage.
        offered4 = host.forge("work", item)
        assert offered4.returncode == 0, offered4.stdout + offered4.stderr
        stopped = host.forge("stop", item, input="y\n")
        assert stopped.returncode == 0, stopped.stdout + stopped.stderr
        recs = _usage_receipts(repo, item)
        assert len(recs) == 4
        assert recs[3]["status"] == "interrupted"
        assert not _has_usage(recs[3])
    finally:
        host.close()

    # 5. Codex native work replays child usage via thread/resume with NO turn/start.
    _install(repo.bin, "codex-app-server", (ROOT / "tests/stubs/codex-app-server").read_text("utf-8"))
    monkeypatch.setenv("CODEX_BIN", str(repo.bin / (
        "codex-app-server.cmd" if os.name == "nt" else "codex-app-server")))
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "codex-parent-thread")
    monkeypatch.setenv("STUB_CODEX_ACCOUNT", "chatgpt")
    monkeypatch.setenv("STUB_CODEX_REPLAY_USAGE", json.dumps({
        "codex-child-1": {"inputTokens": 300, "cachedInputTokens": 100, "outputTokens": 40, "reasoningOutputTokens": 10},
        "__other__": {"inputTokens": 88888, "outputTokens": 88888},
    }))
    (repo.path / "forge.local.toml").unlink(missing_ok=True)
    toml = repo.path / "forge.toml"
    toml.write_text(toml.read_text("utf-8").replace(
        'workers = "claude"', 'tools = "codex"\nworkers = "codex"\ncodex_fast = "needed"'), "utf-8")
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    (codex_home / "config.toml").write_text(
        f'[projects.{json.dumps(str(repo.path))}]\ntrust_level = "trusted"\n', "utf-8")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    assert repo.forge("fix", "start", "Codex usage", "--done", "Codex usage recorded", "--kind", "mechanical").returncode == 0
    citem = "codex-usage"
    cdir = repo.path.parent / f"{repo.path.name}-fix-{citem}"
    (cdir / "forge.toml").write_text((repo.path / "forge.toml").read_text("utf-8"), "utf-8")
    repo.git("commit", "-q", "-am", "Configure native Codex usage", cwd=cdir)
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
    finally:
        chost.close()
