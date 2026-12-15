"""The cold read runs on the family that isn't coordinating: under Claude Code on a read-only Codex
"Grill" conversation, under Codex on Claude, each with the grill kind's models.

The pinned SDK runs for real against the stub app-server, as in test_codex_worker.py.
Each test is named test_<n>_<rule> after the Done-when item of STORY it proves.
"""
from __future__ import annotations

import hashlib
import json
import os
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

from conftest import _install
from test_codex_record import _crash, _down, _held
from test_codex_worker import MODELS_REFUSAL, NOW, QUIET, ROOT, _lines, _sent, _stub, _toml
from test_codex_worker import sdk_data  # noqa: F401  (a fixture)
from test_setup import _fresh_client
from test_story import DOC, new_story, setup
from test_worker import calls as claude_calls

import pytest

STORY = "FORGE-WARM-1"
GRILL = {"grill.codex": {"model": "gpt-6.1-terra", "effort": "max"},
         "grill.claude": {"model": "opus", "effort": "high"}}
COORDINATOR = ("Forge can't tell which app is coordinating, so it can't pick the other one to "
               "read.\nNext: run forge read SHOP from Claude Code or Codex\n")


@pytest.mark.platform
def test_10_the_cold_read_runs_on_the_other_family(repo, gh, monkeypatch, sdk_data, tmp_path):
    monkeypatch.setenv("STUB_CODEX_RESUME", "1")
    monkeypatch.setenv("FORGE_NOW", NOW)
    setup(repo, keys=("SHOP", "WISH"))
    _install(repo.bin, "codex-app-server",
             (ROOT / "tests" / "stubs" / "codex-app-server").read_text(encoding="utf-8"))
    program = repo.bin / ("codex-app-server.cmd" if os.name == "nt" else "codex-app-server")
    monkeypatch.setenv("CODEX_BIN", str(program))
    monkeypatch.setenv("XDG_DATA_HOME", str(sdk_data))
    (tmp_path / "codex-home").mkdir()
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    # Codex runs project hooks, Forge's guard among them, only in a project it trusts.
    ((tmp_path / "codex-home") / "config.toml").write_text(
        f'[projects.{json.dumps(str(repo.path))}]\ntrust_level = "trusted"\n', encoding="utf-8")
    stub, claude = repo.bin / "codex-app-server.jsonl", repo.bin / "claude-calls.jsonl"
    version = repo.forge("--version").stdout.split()[-1]
    shop = new_story(repo, "SHOP")
    doc, notes = shop / "plans" / "SHOP.md", shop / "plans" / "SHOP.read.md"
    state = shop / ".factory" / "stories" / "SHOP" / "story.json"
    doc.write_text(DOC, encoding="utf-8")
    toml = shop / "forge.toml"  # the grill kind's models come from the story's own checkout
    toml.write_text(_toml(version, "claude", GRILL), encoding="utf-8")
    head, planned = repo.git("rev-parse", "HEAD", cwd=shop), state.read_text("utf-8")

    def unchanged() -> bool:
        return (not notes.exists() and state.read_text("utf-8") == planned
                and repo.git("rev-parse", "HEAD", cwd=shop) == head)

    # Neither app, or both: Forge can't pick the other family, so it refuses and nothing runs.
    monkeypatch.delenv("CODEX_THREAD_ID")
    assert repo.forge("read", "SHOP").stderr == COORDINATOR
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-coordinator")
    assert repo.forge("read", "SHOP").stderr == COORDINATOR
    assert unchanged() and not stub.exists() and not claude.exists()

    # Under Claude Code the reader is Codex. The grill kind accepts only per-family entries,
    # and Antigravity adds a family to the list in the refusal.
    monkeypatch.delenv("CODEX_THREAD_ID")
    toml.write_text(_toml(version, "claude", {"grill": GRILL["grill.claude"]}), encoding="utf-8")
    assert repo.forge("read", "SHOP").stderr == MODELS_REFUSAL.format(
        "models.grill has one entry per family, codex, claude and antigravity, so it can't set model")
    toml.write_text(_toml(version, "claude", GRILL), encoding="utf-8")
    assert unchanged() and not stub.exists()

    # Started reads keep a durable chat binding; failed and discarded findings stay unaccepted.
    def unaccepted() -> bool:
        return (state.read_text("utf-8") == planned and "read_hash:\n" in notes.read_text("utf-8")
                and "## Round " not in notes.read_text("utf-8"))

    monkeypatch.setenv("STUB_CODEX_STATUS", "failed")
    failed = repo.forge("read", "SHOP")
    assert failed.stderr == ("The cold read of plans/SHOP.md failed: Codex reported the turn "
                             "failed.\nNext: forge read SHOP\n")
    monkeypatch.delenv("STUB_CODEX_STATUS")
    monkeypatch.setenv("STUB_CODEX_TOUCH", "scratch.txt")
    discarded = repo.forge("read", "SHOP")
    assert discarded.stderr == ("A file changed during the cold read of plans/SHOP.md, so the read "
                                "was discarded.\nNext: git status, then forge read SHOP\n")
    monkeypatch.delenv("STUB_CODEX_TOUCH")
    (shop / "scratch.txt").unlink()
    assert unaccepted()

    if os.name != "nt":  # the crash is made with POSIX signals
        # A crashed read leaves its Codex processes behind, and doctor stops them though the
        # workers are Claude's: a record exists only where Codex ran.
        record = repo.path / ".git" / "forge" / "threads" / "read" / "SHOP.json"
        crashed, saved, server = _held(repo, stub, record, "stall", "read", "SHOP", cwd=shop)

        def board_time():
            shown = repo.forge("board", "--json", cwd=shop)
            assert shown.returncode == 0, shown.stdout + shown.stderr
            items = json.loads(shown.stdout)["items"]
            rows = [*items, *(child for item in items for child in item.get("children", []))]
            return next(row["item_time"] for row in rows if row["id"] == "SHOP")

        later = datetime.fromisoformat(NOW) + timedelta(minutes=5)
        try:
            monkeypatch.setenv("FORGE_NOW", later.isoformat())
            while_reading = board_time()
            assert while_reading["seconds"]["cold_read"] == 300
        finally:
            if crashed.poll() is None:
                _crash(crashed, saved)
            monkeypatch.setenv("FORGE_NOW", NOW)
            doctor = repo.forge("doctor", cwd=shop)
        assert ("- Stopped the Codex processes that a crashed forge read SHOP left.\n"
                in doctor.stdout)
        assert _down(server) and _down(saved["driver"]["pid"]) and unaccepted()
        monkeypatch.setenv("FORGE_NOW", (later + timedelta(minutes=5)).isoformat())
        stopped_read = board_time()
        monkeypatch.setenv("FORGE_NOW", (later + timedelta(minutes=10)).isoformat())
        reread = board_time()
        assert stopped_read["seconds"]["cold_read"] == reread["seconds"]["cold_read"] == 0
        monkeypatch.setenv("FORGE_NOW", NOW)
        claude.unlink(missing_ok=True)  # doctor's sign-in check calls Claude; the read itself must not

    # The read: a "Grill" conversation in the story's checkout, read-only with approvals "never"
    # at its start and on its turn, on the grill kind's models. Codex's text becomes the notes.
    win = str(shop).replace("/", "\\")  # the checkout spelled with backslashes, as a Windows reader cites it
    monkeypatch.setenv("STUB_CODEX_TEXT",
                       f"1. See {shop.resolve()}/plans/SHOP.md, {shop}/docs/a.md and {win}\\docs\\c.md")
    read = repo.forge("read", "SHOP")
    assert read.returncode == 0, read.stdout + read.stderr
    starts, turns = _sent(stub, "thread/start"), _sent(stub, "turn/start")
    assert len(starts) == 1 and len(turns) == 3
    assert all(resume["threadId"] == "thr-stub-1" and "model_reasoning_effort" not in resume["config"]
               for resume in _sent(stub, "thread/resume"))
    assert all((start["sandbox"], start["approvalPolicy"]) == ("read-only", "never")
               and start["config"] == {**QUIET, "model": "gpt-6.1-terra", "model_reasoning_effort": "max"}
               and Path(start["cwd"]).resolve() == shop.resolve() for start in starts)
    assert all((turn["sandboxPolicy"]["type"], turn["approvalPolicy"], turn["effort"])
               == ("readOnly", "never", "max")
               for turn in turns)
    assert _sent(stub, "thread/name/set")[-1]["name"] == "Read · SHOP"
    written = notes.read_text("utf-8")
    # The reader gets exactly the bytes whose hash the notes record: one read, after the baseline.
    data = doc.read_bytes()
    blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    assert data.decode("utf-8") in turns[-1]["input"][0]["text"]
    assert "reader: codex (gpt-6.1-terra)" in written

    def check_read(item, plan_hash, result):
        events = _lines(repo.path / ".git" / "forge" / "events.jsonl")
        end = next(e for e in reversed(events) if e.get("item") == item and e["event"] == "run end"
                   and e.get("kind") == "read" and e.get("outcome") == "completed")
        start = next(e for e in events if e.get("id") == end["run_id"])
        assert start["item"] == item and start["event"] == "run start" and start["kind"] == "read"
        assert start["round"] == end["round"] == 1
        assert start["plan_hash"] == plan_hash
        assert start["at"] == end["at"] == NOW
        for fact in (f"read_hash: {plan_hash}", f"read_at: {NOW}",
                     f"run_started_at: {NOW}", f"run_ended_at: {NOW}"):
            assert fact in result, result

    check_read("SHOP", blob, written)
    assert json.loads(state.read_text("utf-8"))["status"] == "read"
    turn_log = repo.path / ".git" / "forge" / "threads" / "read" / "SHOP.log"
    assert [(line["kind"], line.get("status")) for line in _lines(turn_log)][-2:] == [
        ("Grill", None), ("Grill", "completed")]
    # Its record sits beside the turn log, and the lock it held is given back.
    grill = json.loads(turn_log.with_suffix(".json").read_text("utf-8"))
    assert grill["conversation"] == "thr-stub-1"
    if os.name == "nt":
        assert Path(grill["driver"]["command"]).is_file()
    else:
        assert "codex_turn" in grill["driver"]["command"]
    assert not turn_log.with_suffix(".lock").exists()
    assert not claude.exists()

    # Absolute paths under the checkout become repo-root paths in the notes, for either reader.
    assert str(shop.resolve()) not in written and str(shop) not in written and win not in written
    assert "1. See /plans/SHOP.md, /docs/a.md and /docs/c.md" in written

    # The old contract recorded an amendment here with --amended; FORGE-READLOOP-1 removed it.
    monkeypatch.delenv("CLAUDECODE")
    before = len(_stub(stub))

    # Under Codex the reader is Claude, read-only, on the grill kind's model and effort.
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-coordinator")
    wish = new_story(repo, "WISH")
    (wish / "plans" / "WISH.md").write_text(DOC.replace("a basket", "a wish list"), encoding="utf-8")
    wish_hash = repo.git("hash-object", "--", "plans/WISH.md", cwd=wish)
    (repo.bin / "claude-says.md").write_text(f"1. see {wish.resolve()}/docs/b.md\n", encoding="utf-8")
    assert repo.forge("read", "WISH").returncode == 0
    [call] = claude_calls(claude)
    # The SDK replaces the CLI transport and preserves the reader's settings and session.
    assert call["options"]["permission_mode"] == "plan"
    assert call["options"]["model"] == "opus"
    assert call["options"]["effort"] == "high"
    assert call["options"]["session_id"]
    assert Path(call["cwd"]).resolve() == wish.resolve()
    wished = (wish / "plans" / "WISH.read.md").read_text("utf-8")
    assert "reader: claude (opus)" in wished and "see /docs/b.md" in wished
    check_read("WISH", wish_hash, wished)
    (repo.bin / "claude-says.md").unlink()
    monkeypatch.delenv("STUB_CODEX_TEXT")
    assert len(_stub(stub)) == before

    # forge init writes the models table, grill and design with an entry per family, and no single model key;
    # an old one gets the ordinary unknown-key refusal. Codex work uses GPT-6.2 Sol;
    # Codex reads use Sol medium, Codex reviews use Sol high and Claude reviews use Sonnet high.
    client, init = _fresh_client(repo, gh, tmp_path)
    assert init.returncode == 0, init.stderr
    written = tomllib.loads((client / "forge.toml").read_text(encoding="utf-8"))
    assert "model" not in written
    # Lite keeps first fix rounds; explore now owns read-only work with separate host defaults.
    assert written["models"] == {
        "build": {"codex": {"model": "gpt-6.3-astra", "effort": "medium"},
                  "claude": {"model": "claude-sonnet-5-5", "effort": "low",
                             "subagents": "claude-haiku-5-5", "subagent_effort": "high"}},
        "fix": {"codex": {"model": "gpt-6.3-astra", "effort": "medium"},
                "claude": {"model": "claude-sonnet-5-5", "effort": "low",
                           "subagents": "claude-haiku-5-5", "subagent_effort": "high"}},
        "lite": {"codex": {"model": "gpt-6.3-astra", "effort": "medium",
                           "subagents": "gpt-6-luna", "subagent_effort": "max"},
                 "claude": {"model": "claude-sonnet-5-5", "effort": "low",
                            "subagents": "claude-haiku-5-5", "subagent_effort": "high"}},
        "explore": {"codex": {"model": "gpt-6.1-terra", "effort": "medium",
                              "subagents": "gpt-6-luna", "subagent_effort": "max"},
                    "claude": {"model": "claude-haiku-5-5", "effort": "high"},
                    "antigravity": {"model": "gemini-4-neon", "effort": "low"}},
        "grill": {"codex": {"model": "gpt-6.3-astra", "effort": "high"},
                  "claude": {"model": "claude-sonnet-5-5", "effort": "high"}},
        "review": {"codex": {"model": "gpt-6.3-astra", "effort": "high"},
                   "claude": {"model": "claude-sonnet-5-5", "effort": "high"}},
        "light_review": {"codex": {"model": "gpt-6.3-astra", "effort": "high"}},
        "design": {"claude": {"model": "claude-sonnet-5-5", "effort": "high"},
                   "codex": {"model": "gpt-6.3-astra", "effort": "medium"}},
    }
    toml.write_text(f'version = "{version}"\nmodel = "opus"\n', encoding="utf-8")
    old = repo.forge("doctor", cwd=shop)
    assert old.stderr == ("forge.toml is not usable: 'model' is not a forge.toml key.\n"
                          "Next: forge doctor\n")
