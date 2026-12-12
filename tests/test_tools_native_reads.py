"""Same-tool reads belong to the session until their results are handed back.

The old contract drove another CLI conversation in a one-tool repo. The session
now owns that read; only a cross-tool read calls the external kit.
"""
import json
import os
from pathlib import Path

import pytest

from conftest import ROOT, _install
from test_codex_reader import GRILL
from test_codex_worker import _toml
from test_story import DOC, new_story, setup
from test_worker import calls
from test_tools_session_hold import Session

STORY = "FORGE-TOOLS-1"


@pytest.fixture
def native_host(repo, monkeypatch, tmp_path, tool):
    owner = Session(repo, tmp_path / "reader-host", tool + "-session")
    monkeypatch.setattr(repo, "forge", owner.forge)
    try:
        yield owner
    finally:
        owner.close()


@pytest.mark.platform
@pytest.mark.parametrize("tool,model,effort", [("codex", "gpt-6.1-terra", "max"), ("claude", "opus", "high")])
def test_5_plan_reads_belong_to_the_coordinating_session(repo, gh, monkeypatch, tmp_path,
                                                       tool, model, effort, native_host):
    setup(repo, keys=("SHOP", "WISH"))
    # This home has no Codex SDK, so native Codex reads need no driver SDK.
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    _install(repo.bin, "codex-app-server", (ROOT / "tests/stubs/codex-app-server").read_text("utf-8"))
    monkeypatch.setenv("CODEX_BIN", str(repo.bin / (
        "codex-app-server.cmd" if os.name == "nt" else "codex-app-server")))
    if tool == "claude":
        monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
        monkeypatch.setenv("CLAUDECODE", "1")
        monkeypatch.setenv("CLAUDE_SESSION_ID", "native-reader-session")
    shop = new_story(repo, "SHOP")
    doc, notes = shop / "plans/SHOP.md", shop / "plans/SHOP.read.md"
    doc.write_text(DOC, "utf-8")
    version = repo.forge("--version").stdout.split()[-1]
    config = shop / "forge.toml"
    config.write_text(_toml(version, "split", GRILL).replace(
        'workers = "split"', f'workers = "split"\ntools = "{tool}"'), "utf-8")
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "config.toml").write_text(
        f'[projects.{json.dumps(str(shop))}]\ntrust_level = "trusted"\n', "utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))

    def lane():
        shown = repo.forge("lanes", "--json")
        assert shown.returncode == 0, shown.stdout + shown.stderr
        return [entry for entry in json.loads(shown.stdout)["agents"]["entries"]
                if entry["item"] == "SHOP"]

    pending_round = None

    def handout(result=None):
        nonlocal pending_round
        if result is None:
            result = repo.forge("read", "SHOP")
        assert result.returncode == 0, result.stdout + result.stderr
        handed = json.loads(result.stdout)
        pending_round = handed["round"]
        assert handed["role"] == "reader"
        assert Path(handed["checkout"]).resolve() == shop.resolve()
        assert (handed["tool"], handed["model"], handed["effort"]) == (tool, model, effort)
        assert DOC in handed["fresh_prompt"].replace("\r\n", "\n")
        [entry] = lane()
        assert entry["native"] is True and entry["kind"] == "read"
        assert entry["model"] == model
        return handed

    def handback(text):
        result = repo.forge("handback", "SHOP", "--round", str(pending_round),
                            "--text", text, "--subagent", "reader-chat")
        assert lane() == []
        return result

    # Lane lifetime, queueing, stop and foreign-session safety have one owner in HOLD's test.
    wish = new_story(repo, "WISH")
    (wish / "plans/WISH.md").write_text(DOC, "utf-8")
    (wish / "forge.toml").write_text(config.read_text("utf-8"), "utf-8")
    trusted = home / "config.toml"
    trusted.write_text(trusted.read_text("utf-8") +
                       f'\n[projects.{json.dumps(str(wish))}]\ntrust_level = "trusted"\n', "utf-8")
    initial = handout()
    assert DOC in initial["prompt"].replace("\r\n", "\n")
    assert not notes.exists()
    scratch = shop / "scratch.txt"
    scratch.write_text("changed during the read\n", "utf-8")
    discarded = handback("No findings.")
    assert discarded.returncode == 1
    assert "A file changed during the cold read" in discarded.stderr
    assert not notes.exists()
    scratch.unlink()
    handout()
    # An empty read result still fails the read and frees its hold. The retry
    # for a missing build message does not change the reader's result contract.
    empty = handback("")
    assert empty.returncode == 1 and "cold read" in empty.stderr and "failed" in empty.stderr
    assert not notes.exists()
    findings_offer = handout()
    titles = ("Missing saved basket ownership.", "Missing save failure behavior.")
    findings = handback("\n".join(f"{i}. {title}\n   Gain 4, Work 1, Harm 3"
                                  for i, title in enumerate(titles, 1)))
    assert findings.returncode == 0, findings.stdout + findings.stderr
    written = notes.read_text("utf-8")
    assert f"reader: {tool} ({model}), a subagent of this " in written
    assert f"because forge.toml's tools is {tool}" in written
    # Failed handouts consume rounds too. These new Harm 3 notes arrive after round one.
    assert f"round: {findings_offer['round']}\n" in written
    latest = written.rsplit("## Round ", 1)[1]
    assert all(title in latest for title in titles)
    assert "Disposition:" not in latest
    assert "passed: yes\n" in written
    assert repo.git("show", "HEAD:plans/SHOP.read.md", cwd=shop) == written.strip()
    doc.write_text(DOC + "\nSaved baskets belong to their shopper; failures leave the basket intact.\n", "utf-8")
    second = handout()
    assert all(title in second["fresh_prompt"] for title in titles)
    assert second["subagent"] == "reader-chat"
    result = handback("1. Advisory: State how long baskets are kept.")
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"## Round {second['round']}\n\n3. Advisory: State how long baskets are kept." in notes.read_text("utf-8")
    doc.write_text(doc.read_text("utf-8") + "\nBaskets last thirty days.\n", "utf-8")
    clean_offer = handout()
    clean = handback("No findings.")
    assert clean.returncode == 0, clean.stdout + clean.stderr
    assert "passed: yes\n" in notes.read_text("utf-8")
    assert f"## Round {clean_offer['round']}\n\nNo findings." in notes.read_text("utf-8")
    assert repo.git("show", "HEAD:plans/SHOP.read.md", cwd=shop) == notes.read_text("utf-8").strip()
    assert json.loads((shop / ".factory/stories/SHOP/story.json").read_text("utf-8"))["status"] == "read"
    assert not (repo.bin / "codex-app-server.jsonl").exists()
    assert calls(repo.bin / "claude-calls.jsonl") == []
    # A session subagent does not report counts. Each read still records them as unknown.
    events = [json.loads(line) for line in
              (repo.path / ".git/forge/events.jsonl").read_text("utf-8").splitlines()]
    ends = {row["round"]: row for row in events if row.get("item") == "SHOP"
            and row["event"] == "run end" and row.get("kind") == "read"}
    for offer in (second, clean_offer):
        end = ends[offer["round"]]
        assert all(end[key] is None for key in ("input_tokens", "cached_input_tokens", "output_tokens"))

    # Both tools still use this session for its already-recorded same-tool reader.
    config.write_text(config.read_text("utf-8").replace(f'tools = "{tool}"', 'tools = "both"'),
                      "utf-8")
    doc.write_text(doc.read_text("utf-8") + "\nExpired baskets can be saved again.\n", "utf-8")
    same_tool = handout()
    assert same_tool["subagent"] == "reader-chat"
    both_clean = handback("No findings.")
    assert both_clean.returncode == 0, both_clean.stdout + both_clean.stderr
    config.write_text(config.read_text("utf-8").replace('tools = "both"', f'tools = "{tool}"'),
                      "utf-8")

    if tool == "codex":
        # Handback from the main checkout finishes a spec in its original worktree.
        def main_docs():
            return {path.relative_to(repo.path).as_posix(): path.read_bytes()
                    for path in (repo.path / "docs").rglob("*") if path.is_file()}

        before_docs = main_docs()
        spec_checkout = tmp_path / "spec"
        repo.git("worktree", "add", "-q", "-b", "fix/native-spec", str(spec_checkout))
        (spec_checkout / "forge.toml").write_text(config.read_text("utf-8"), "utf-8")
        trusted = home / "config.toml"
        trusted.write_text(trusted.read_text("utf-8") +
                           f'\n[projects.{json.dumps(str(spec_checkout))}]\ntrust_level = "trusted"\n',
                           "utf-8")
        spec_doc = spec_checkout / "docs/specs/read-scope.md"
        spec_doc.parent.mkdir(parents=True)
        spec_doc.write_text("# Saved baskets\n\nOnly their shopper can open them.\n", "utf-8")
        spec_offer = repo.forge("read", "read-scope", cwd=spec_checkout)
        assert spec_offer.returncode == 0, spec_offer.stdout + spec_offer.stderr
        assert Path(json.loads(spec_offer.stdout)["checkout"]).resolve() == spec_checkout.resolve()
        spec_result = repo.forge("handback", "read-scope", "--round",
                                 str(json.loads(spec_offer.stdout)["round"]), "--text", "No findings.",
                                 "--subagent", "spec-reader", cwd=repo.path)
        assert spec_result.returncode == 0, spec_result.stdout + spec_result.stderr
        spec_notes = spec_doc.with_name("read-scope.read.md")
        assert "passed: yes\n" in spec_notes.read_text("utf-8")
        assert repo.git("show", "HEAD:docs/specs/read-scope.read.md", cwd=spec_checkout) == (
            spec_notes.read_text("utf-8").strip())
        assert main_docs() == before_docs
        unchanged_notes = spec_notes.read_bytes()
        spec_doc.write_text(spec_doc.read_text("utf-8") + "\nSaved baskets expire after thirty days.\n",
                            "utf-8")
        deleted_offer = repo.forge("read", "read-scope", cwd=spec_checkout)
        assert deleted_offer.returncode == 0, deleted_offer.stdout + deleted_offer.stderr
        spec_doc.unlink()
        deleted_result = repo.forge("handback", "read-scope", "--round",
                                    str(json.loads(deleted_offer.stdout)["round"]), "--text", "No findings.",
                                    "--subagent", "spec-reader", cwd=repo.path)
        assert deleted_result.returncode == 1
        assert "A file changed during the cold read" in deleted_result.stderr
        assert spec_notes.read_bytes() == unchanged_notes
        assert main_docs() == before_docs

        # A one-tool choice replaces the recorded other-tool reader, starting fresh.
        config.write_text(config.read_text("utf-8").replace('tools = "codex"', 'tools = "claude"'),
                          "utf-8")
        doc.write_text(doc.read_text("utf-8") + "\nThe save action retries a connection failure.\n", "utf-8")
        switched = repo.forge("read", "SHOP")
        assert switched.returncode == 0, switched.stdout + switched.stderr
        [call] = calls(repo.bin / "claude-calls.jsonl")
        assert Path(call["cwd"]).resolve() == shop.resolve()
        assert "forge.toml's tools is now claude" in switched.stdout
        assert "reader: claude (opus)" in notes.read_text("utf-8")

    if tool == "claude":
        # Claude-only settings under Codex still use the external Claude kit.
        monkeypatch.delenv("CLAUDECODE")
        monkeypatch.setenv("CODEX_THREAD_ID", "different-tool-session")
        (wish / "plans/WISH.md").write_text(DOC + "\nSaved baskets expire after thirty days.\n", "utf-8")
        (wish / "forge.toml").write_text(config.read_text("utf-8"), "utf-8")
        external = repo.forge("read", "WISH")
        assert external.returncode == 0, external.stdout + external.stderr
        [call] = calls(repo.bin / "claude-calls.jsonl")
        assert Path(call["cwd"]).resolve() == wish.resolve()
        assert "reader: claude (opus)" in (wish / "plans/WISH.read.md").read_text("utf-8")
