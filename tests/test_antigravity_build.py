"""Run Forge against Antigravity's process boundary."""
import json
import os
from pathlib import Path
import shutil
import sys

import pytest

from conftest import ROOT
from test_close import blocked, env as close_env, finding
from test_story import worktree
from test_task import story
from test_worker import calls

STORY = "FORGE-ANTIGRAVITY-1"
pytestmark = pytest.mark.platform


def install_agy(repo, monkeypatch):
    home = repo.bin / "agy-home"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    stub = repo.bin / "agy"
    shutil.copyfile(ROOT / "tests/stubs/agy", stub)
    stub.chmod(0o755)
    if os.name == "nt":
        shim = stub.with_suffix(".cmd")
        shim.write_text(f'@"{sys.executable}" "%~dp0agy" %*\n', encoding="utf-8")
        stub = shim
    monkeypatch.setenv("AGY_BIN", str(stub))
    return repo.bin / "agy-calls.jsonl"


def setup(repo, gh, monkeypatch, *, local=False, tools=None, workers="antigravity"):
    log = install_agy(repo, monkeypatch)
    version = repo.forge("--version").stdout.split()[-1]
    settings = (f'version = "{version}"\nrepo = "forge-source"\n'
                + (f'tools = "{tools}"\n' if tools else "") +
                'test = "git status --porcelain"\n')
    models = (f'workers = "{workers}"\n'
              '[models.build.antigravity]\nmodel = "gemini-4-neon"\neffort = "low"\n'
              '[models.lite.antigravity]\nmodel = "gemini-3.8-flash"\neffort = "medium"\n')
    repo.write("forge.toml", settings if local else settings + models)
    repo.git("add", "forge.toml")
    repo.git("commit", "-qm", "Set up worker")
    repo.git("push", "-q", "origin", "main")
    story(repo)
    for part in ("HELP", "API"):
        started = repo.forge("task", "start", f"BOARD/{part}")
        assert started.returncode == 0, started.stdout + started.stderr
    if local:
        repo.write("forge.local.toml", models)
    return log


def test_8_direct_antigravity_setting_builds_standalone_over_saved_claude(
        repo, gh, monkeypatch):
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    log = setup(repo, gh, monkeypatch, tools="antigravity", workers="claude")
    monkeypatch.setenv("STUB_AGY_COMMIT", "1")
    folder = worktree(repo, "task/BOARD-HELP")

    output = work(repo, "BOARD/HELP")

    assert "Building BOARD/HELP with Antigravity (gemini-4-neon, low)" in output
    assert "because tools = antigravity" in output
    launch = next(request for request in calls(log) if "argv" in request)
    assert Path(launch["cwd"]).resolve() == folder.resolve()
    assert launch["argv"][0:2] == ["acp", "--gemini-dir"]


def work(repo, item, *args):
    result = repo.forge("work", item, *args)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_1_builds_and_fixes_run_on_antigravity_with_their_model_and_effort(repo, gh, monkeypatch):
    log = setup(repo, gh, monkeypatch)
    monkeypatch.setenv("STUB_AGY_COMMIT", "1")
    folder = worktree(repo, "task/BOARD-HELP")
    second_folder = worktree(repo, "task/BOARD-API")
    output = work(repo, "BOARD/HELP")
    assert "Building BOARD/HELP with Antigravity (gemini-4-neon, low)" in output
    assert "Antigravity runs gemini-4-neon at low." in output
    first, *requests = calls(log)
    assert Path(first["cwd"]).resolve() == folder.resolve()
    assert first["argv"][0:2] == ["acp", "--gemini-dir"]
    assert first["argv"][-1] == "--dangerously-skip-permissions"
    profile = Path(first["argv"][2])
    assert any(r.get("method") == "session/new" and Path(r["params"]["cwd"]) == folder for r in requests)
    assert [(r["params"]["configId"], r["params"]["value"]) for r in requests
            if r.get("method") == "session/set_config_option"] == [
                ("model", "gemini-4-neon"), ("thought_level", "low"),
            ]
    assert "# Worker brief" in next(r["params"]["prompt"][0]["text"] for r in requests
                                    if r.get("method") == "session/prompt")
    assert repo.git("log", "-1", "--format=%s", cwd=folder) == "Build with Antigravity"
    repo.git("mv", "antigravity.txt", "help.txt", cwd=folder)
    repo.git("commit", "-qm", "Keep HELP output distinct", cwd=folder)
    def events(item):
        return [event for path in (repo.path / ".git/forge").rglob("*.jsonl")
                for event in calls(path) if event.get("item") == item
                and event.get("kind") == "worker"]

    assert any(e["event"] == "run start" and e["family"] == "antigravity" for e in events("BOARD/HELP"))
    assert any(e["event"] == "run end" and (e["family"], e["model"], e["effort"], e["input_tokens"])
               == ("antigravity", "gemini-4-neon", "low", 1200) for e in events("BOARD/HELP"))
    from test_round_usage_totals import TOKEN_FIELDS, has_usage, usage_attempts

    help_receipts = usage_attempts(repo, "BOARD/HELP")
    assert len(help_receipts) == 1
    hr = help_receipts[0]
    assert (hr["activity"], hr["family"], hr["model"], hr["role"], hr["billing"], hr["status"]) == (
        "build", "antigravity", "gemini-4-neon", "primary", "unknown", "completed")
    assert hr["starter"] and hr["duration_seconds"] is not None and hr["thread_id"]
    assert {k: hr[k] for k in TOKEN_FIELDS} == {
        "uncached_input_tokens": 200, "cache_read_tokens": 1000,
        "cache_write_5m_tokens": None, "cache_write_1h_tokens": None, "cache_write_tokens": None,
        "output_tokens": 300, "reasoning_tokens": 120,
    }
    monkeypatch.setenv("STUB_AGY_NO_CACHE", "1")
    work(repo, "BOARD/API")
    repo.git("mv", "antigravity.txt", "api.txt", cwd=second_folder)
    repo.git("commit", "-qm", "Keep API output distinct", cwd=second_folder)
    assert any(e["event"] == "run end" and e["input_tokens"] == 200 for e in events("BOARD/API"))
    api_receipts = usage_attempts(repo, "BOARD/API")
    assert len(api_receipts) == 1 and api_receipts[0]["cache_read_tokens"] is None
    assert api_receipts[0]["uncached_input_tokens"] == 200
    second = [r for r in calls(log) if "argv" in r][-1]
    assert Path(second["cwd"]).resolve() == second_folder.resolve()
    other_profile = Path(second["argv"][2])
    assert other_profile != profile
    skills = json.loads((other_profile / "config/skills.json").read_text(encoding="utf-8"))
    assert Path(skills["entries"][0]["path"]) == Path(second["cwd"]) / ".codex/skills"
    started = repo.forge("fix", "start", "Build a spare part", "--done", "The spare part is ready")
    assert started.returncode == 0, started.stdout + started.stderr
    fix_folder = worktree(repo, "fix/build-a-spare-part")
    # Declare a disjoint scope so file-queue ordering lets this fix run alongside BOARD/HELP and BOARD/API.
    fix_rel = ".factory/fixes/build-a-spare-part.json"
    fix_record = fix_folder / fix_rel
    fix_record.write_text(json.dumps({**json.loads(fix_record.read_text("utf-8")), "scope": ["spare-part.txt"]}),
                          encoding="utf-8")
    repo.git("add", fix_rel, cwd=fix_folder)
    repo.git("commit", "-qm", "Declare scope for build-a-spare-part", cwd=fix_folder)
    assert "Antigravity runs gemini-3.8-flash at medium." in work(repo, "build-a-spare-part")
    fix_launch = [r for r in calls(log) if "argv" in r][-1]
    assert Path(fix_launch["cwd"]).resolve() == fix_folder.resolve()
    assert repo.git("log", "-1", "--format=%s", cwd=fix_folder) == "Build with Antigravity"
    assert (fix_folder / "antigravity.txt").is_file()
    repo.write("forge.local.toml", '[models.build.codex]\nmodel="gpt-6.2-sol"\neffort="low"\n')
    settings = Path.home() / ".gemini/antigravity-cli/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"gcp":{"project":"test-project"},"permissions":{"allow":["command(*)"]}}',
                        encoding="utf-8-sig")
    monkeypatch.setenv("STUB_AGY_PLAN", "plus")
    monkeypatch.setenv("STUB_AGY_ASK", "1")
    output = work(repo, "BOARD/API")
    assert "Antigravity runs gemini-helium at low." in output
    assert "Next: forge work BOARD/API --note" in output
    last = calls(log)
    turn = last[max(i for i, request in enumerate(last) if "argv" in request):]
    saved_settings = Path(turn[0]["argv"][2]) / "antigravity-cli/settings.json"
    assert json.loads(saved_settings.read_text(encoding="utf-8")) == {"gcp": {"project": "test-project"}}
    assert any(request.get("params", {}).get("configId") == "model"
               and request.get("params", {}).get("value") == "gemini-helium" for request in turn)
    assert any(e["event"] == "run end" and e["model"] == "gemini-helium" for e in events("BOARD/API"))
    monkeypatch.delenv("STUB_AGY_ASK")
    repo.write("forge.local.toml", '[models.build.antigravity]\nmodel="gemini-9"\neffort="low"\n')
    refused = repo.forge("work", "BOARD/HELP")
    assert "Antigravity offers no model gemini-9 on this account; it offers gemini-4-argon, gemini-3.8-flash, gemini-helium." in refused.stderr
    assert [e for e in events("BOARD/HELP") if e["event"] == "run end"][-1]["outcome"] == "failed"
    failed_help = usage_attempts(repo, "BOARD/HELP")[-1]
    assert failed_help["status"] == "failed" and failed_help["model"] is None
    assert not has_usage(failed_help)
    assert sum(1 for r in usage_attempts(repo, "BOARD/HELP") if not has_usage(r)) == 1
    head = repo.git("rev-parse", "HEAD", cwd=folder)
    monkeypatch.setenv("STUB_AGY_VERSION", "1.5.11")
    refused = repo.forge("work", "BOARD/HELP")
    assert "Antigravity 1.5.11 is installed, and Forge needs 1.5.12 or newer." in refused.stderr
    monkeypatch.setenv("AGY_BIN", str(repo.bin / "missing-agy"))
    refused = repo.forge("work", "BOARD/HELP")
    assert "Forge cannot run the Antigravity CLI (agy)." in refused.stderr
    assert repo.git("rev-parse", "HEAD", cwd=folder) == head


def test_2_a_repair_round_continues_the_session_with_a_higher_effort(repo, gh, tmp_path, monkeypatch):
    review = close_env.__wrapped__(repo, gh, tmp_path, monkeypatch)
    log = setup(repo, gh, monkeypatch)
    monkeypatch.setenv("STUB_AGY_COMMIT", "1")
    work(repo, "BOARD/HELP")
    initial = calls(log)
    folder = worktree(repo, "task/BOARD-HELP")
    original = next(r["params"]["sessionId"] for r in initial if r.get("method") == "session/prompt")
    review.reviews(blocked(finding("P1", "Missing help", "antigravity.txt")))
    repo.git("commit", "--allow-empty", "-qm", "Record worker proof", "-m",
             "Proof list:\n- 1: check: stub worker wrote the change", cwd=folder)
    closed = review.close("BOARD/HELP")
    assert "Missing help" in closed.stdout + closed.stderr
    output = work(repo, "BOARD/HELP")
    assert "Antigravity runs gemini-4-neon at high." in output
    repair = calls(log)[len(initial):]
    assert [r["params"]["sessionId"] for r in repair if r.get("method") == "session/resume"] == [original]
    assert not any(r.get("method") == "session/new" for r in repair)
    assert "Missing help" in next(r["params"]["prompt"][0]["text"] for r in repair
                                  if r.get("method") == "session/prompt")
    monkeypatch.setenv("STUB_AGY_SIGNED_OUT", "1")
    monkeypatch.setenv("SSH_CONNECTION", "127.0.0.1 1234 127.0.0.1 22")
    refused = repo.forge("work", "BOARD/HELP")
    assert "Antigravity is not signed in." in refused.stderr
    assert "agy acp --gemini-dir " in refused.stderr and "--login" in refused.stderr
    assert refused.stderr.rstrip().endswith("then forge work BOARD/HELP")
    monkeypatch.delenv("SSH_CONNECTION")
    monkeypatch.delenv("STUB_AGY_SIGNED_OUT")
    monkeypatch.delenv("STUB_AGY_COMMIT")
    monkeypatch.setenv("STUB_AGY_DIRTY", "1")
    before_nudge = len(calls(log))
    work(repo, "BOARD/HELP")
    nudge = calls(log)[before_nudge:]
    assert [r["params"]["sessionId"] for r in nudge if r.get("method") == "session/resume"] == [original, original]
    assert "commit" in [r["params"]["prompt"][0]["text"] for r in nudge
                        if r.get("method") == "session/prompt"][-1].lower()
    from test_round_usage_totals import TOKEN_FIELDS, has_usage, usage_attempts

    expected_tokens = {
        "uncached_input_tokens": 200, "cache_read_tokens": 1000,
        "cache_write_5m_tokens": None, "cache_write_1h_tokens": None, "cache_write_tokens": None,
        "output_tokens": 300, "reasoning_tokens": 120,
    }
    empty_tokens = dict.fromkeys(TOKEN_FIELDS)
    help_receipts = [r for r in usage_attempts(repo, "BOARD/HELP") if r["activity"] == "build"]
    assert [r["role"] for r in help_receipts] == ["primary", "primary", "primary", "primary", "nudge"]
    monkeypatch.delenv("STUB_AGY_DIRTY")
    monkeypatch.setenv("STUB_AGY_COMMIT", "1")
    monkeypatch.setenv("STUB_AGY_FORGET", "1")
    assert f"Antigravity no longer has session {original}." in work(repo, "BOARD/HELP")
    all_calls = calls(log)
    launches = [r for r in all_calls if "argv" in r and Path(r["cwd"]).resolve() == folder.resolve()]
    prompts = [r["params"]["prompt"][0]["text"] for r in all_calls if r.get("method") == "session/prompt"]
    assert "# Worker brief" in prompts[-1]
    replacement = [r["params"]["sessionId"] for r in all_calls if r.get("method") == "session/prompt"][-1]
    assert replacement != original
    help_receipts = [r for r in usage_attempts(repo, "BOARD/HELP") if r["activity"] == "build"]
    assert len(help_receipts) == len(launches) == 7
    assert len({r["attempt_id"] for r in help_receipts}) == 7
    assert all(r["item"] == "BOARD/HELP" and r["activity"] == "build"
               and r["family"] == "antigravity" and r["billing"] == "unknown"
               and r["starter"] for r in help_receipts)
    assert [
        (r["role"], r["status"], r["model"], r["thread_id"], {k: r[k] for k in TOKEN_FIELDS})
        for r in help_receipts
    ] == [
        ("primary", "completed", "gemini-4-neon", original, expected_tokens),
        ("primary", "completed", "gemini-4-neon", original, expected_tokens),
        ("primary", "failed", None, None, empty_tokens),
        ("primary", "completed", "gemini-4-neon", original, expected_tokens),
        ("nudge", "completed", "gemini-4-neon", original, expected_tokens),
        ("primary", "failed", None, None, empty_tokens),
        ("primary", "completed", "gemini-4-neon", replacement, expected_tokens),
    ]
    assert sum(1 for r in help_receipts if has_usage(r)) == 5
    assert sum(1 for r in help_receipts if not has_usage(r)) == 2
    assert {
        field: (sum(r[field] for r in help_receipts if type(r[field]) is int)
                if any(type(r[field]) is int for r in help_receipts) else None)
        for field in TOKEN_FIELDS
    } == {
        "uncached_input_tokens": 1000,
        "cache_read_tokens": 5000,
        "cache_write_5m_tokens": None,
        "cache_write_1h_tokens": None,
        "cache_write_tokens": None,
        "output_tokens": 1500,
        "reasoning_tokens": 600,
    }
