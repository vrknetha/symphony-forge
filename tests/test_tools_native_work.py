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
        # forge.local.toml's model writes a git-ignored local role file, leaving committed roles shared.
        local = "gpt-6-local" if tool == "codex" else "claude-local"
        (repo.path / "forge.local.toml").write_text(
            f'[models.build]\nmodel = "{local}"\neffort = "low"\n', "utf-8")
        given, _, number = handout("BOARD/HELP", "forge-local-worker", "--note", "Blue.")
        (repo.path / "forge.local.toml").unlink()
        rel_role = (".codex/agents/forge-local-worker.toml"
                    if tool == "codex" else ".claude/agents/forge-local-worker.md")
        local_role = repo.path / rel_role
        assert f"Local role file: {local_role.as_posix()}" in given.stdout
        assert "start a new session in" not in given.stdout
        assert f"Start it on {local} at low effort." in given.stdout
        assert f'"{local}"' in local_role.read_text("utf-8")
        assert f'"{local}"' in (folder / rel_role).read_text("utf-8")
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
