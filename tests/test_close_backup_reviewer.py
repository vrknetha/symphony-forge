"""Close uses the repository's backup only after two unreadable primary replies."""
import json
import sys

import pytest

from conftest import _install
from test_antigravity_build import install_agy
from test_close import CLEAN, CODEX_STUB, blocked, env, finding  # noqa: F401
from test_readloop_rounds import _no_claude

STORY = "FORGE-REVIEWBACKUP-1"
UNREADABLE = {"exit": 3, "report": None, "say": "autoreview: invalid body"}
FAILED = {"exit": 3, "report": None, "say": "output could not be read"}
CAPACITY = {"exit": 3, "report": {"failure": "Codex is at capacity"}, "say": "Codex is at capacity"}


def _settings(env, text):
    env.commit(env.repo.path, "forge.toml", text, "Set reviewers")
    env.repo.git("push", "-q", "origin", "main")


def _config(env):
    return (env.repo.path / "forge.toml").read_text("utf-8")


def _claude(env, signed_in):
    status = json.dumps({"loggedIn": signed_in})
    _install(env.repo.bin, "claude", f"#!{sys.executable}\nprint({status!r})\n")


def _engines(env):
    return [args[args.index("--engine") + 1] for args in (call["args"] for call in env.review_calls())]


def test_4_close_resumes_with_the_selected_backup_after_its_outage(env, fake_clock):
    # Existing capacity coverage recovers inside one close. This case protects the saved
    # backup choice when its own outage lasts through the retry limit.
    _claude(env, True)
    _settings(env, _config(env) + 'reviews = "codex"\nreview_backup = "claude"\n')
    item, _ = env.start_fix()
    unavailable = {"exit": 3, "report": None, "say": "connection reset by peer"}
    env.reviews(UNREADABLE, UNREADABLE, *([unavailable] * 4))

    pending = env.close(item)

    assert pending.returncode == 1, pending.stdout + pending.stderr
    assert "Evidence is pending:" in pending.stderr and f"Next: forge close {item}" in pending.stderr
    assert _engines(env) == ["codex", "codex", "claude", "claude", "claude", "claude"]
    head = {call["head"] for call in env.review_calls()}
    assert len(head) == 1
    env.reviews(CLEAN)

    resumed = env.close(item)

    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert "Ready:" in resumed.stdout
    assert _engines(env)[6:] == ["claude"]
    assert {call["head"] for call in env.review_calls()} == head


@pytest.mark.parametrize("case", ["repository", "item", "capacity", "finding", "backup-finding", "mixed"])
def test_1_close_uses_the_named_backup_once(env, monkeypatch, fake_clock, case):
    _claude(env, True)
    primary, backup = ("claude", "codex") if case == "capacity" else ("codex", "claude")
    if case == "capacity":
        _install(env.repo.bin, "review-codex", CODEX_STUB.format(python=sys.executable).replace(
            "args = sys.argv[1:]", "args = sys.argv[1:]\nif args == ['login', 'status']:\n    sys.exit(0)"))
        monkeypatch.setenv("CODEX_BIN", "review-codex")
    settings = _config(env) + f'review_backup = "{backup}"\n'
    if case not in ("item", "backup-finding"):
        settings += f'reviews = "{primary}"\n'
    _settings(env, settings)
    item, where = env.start_task() if case == "repository" else env.start_fix()
    env.reviews(*{
        "capacity": (UNREADABLE, UNREADABLE, CAPACITY, CLEAN),
        "finding": (UNREADABLE, blocked(finding("P0", "The greeting crashes")), CLEAN),
        "backup-finding": (UNREADABLE, UNREADABLE, blocked(finding("P0", "The greeting crashes"))),
        "mixed": (FAILED, UNREADABLE, CLEAN),
    }.get(case, (UNREADABLE, UNREADABLE, CLEAN)))

    result = env.close(item, *(("--reviewer", primary) if case == "item" else ()))
    backups = [] if case in ("finding", "mixed") else [backup] * (2 if case == "capacity" else 1)
    assert _engines(env) == [primary, primary] + backups, result.stderr
    assert len({call["head"] for call in env.review_calls()}) == 1
    if case in ("repository", "item", "capacity"):
        assert result.returncode == 0, result.stderr
        assert f"Ready: {item}" in result.stdout
    else:
        assert result.returncode == 1, result.stdout
        assert {"finding": "The greeting crashes",
                "backup-finding": "The greeting crashes",
                "mixed": "did not finish a review twice"}[case] in result.stdout + result.stderr
    if case == "item":
        env.commit(where, "app.py", "print('hello again')\n")
        env.reviews(UNREADABLE, UNREADABLE, CLEAN)
        result = env.close(item)
        assert result.returncode == 0, result.stderr
        assert _engines(env) == [primary, primary, backup] * 2


@pytest.mark.parametrize(("case", "reason", "action"), [
    ("same", "already the primary reviewer", "change review_backup"),
    ("missing", "not installed", "install Claude Code"),
    ("signed-out", "is signed out", "sign in"),
    ("unknown", "could not check its sign-in", "check sign-in"),
    ("earlier-builder", "built an earlier round", "change review_backup"),
    ("tools", 'tools = "claude"', "change review_backup"),
])
def test_2_close_explains_why_the_backup_cannot_review(env, monkeypatch, case, reason, action):
    primary = "claude" if case == "tools" else "codex"
    backup = {"same": "codex", "tools": "antigravity"}.get(case, "claude")
    _claude(env, {"signed-out": False, "unknown": None}.get(case, True))
    if case == "missing":
        _no_claude(env.repo, monkeypatch, env.tmp)
    settings = _config(env) + f'reviews = "{primary}"\nreview_backup = "{backup}"\n'
    if case == "tools":
        settings += 'tools = "claude"\n'
        install_agy(env.repo, monkeypatch)
    _settings(env, settings)
    item, where = env.start_fix(worker="claude" if case == "earlier-builder" else "")
    if case == "earlier-builder":
        record = ".factory/fixes/tidy-readme.json"
        state = json.loads((where / record).read_text("utf-8"))
        env.commit(where, record, json.dumps({**state, "worker": "antigravity"}))
    env.reviews(UNREADABLE, UNREADABLE, CLEAN)

    result = env.close(item)

    assert result.returncode == 1, result.stdout
    assert _engines(env) == [primary, primary]
    assert f"Backup reviewer {dict(codex='Codex', claude='Claude Code', antigravity='Antigravity')[backup]}" in result.stderr
    assert reason in result.stderr and action in result.stderr and f"forge close {item}" in result.stderr


@pytest.mark.parametrize("case", ["landed", "invalid", "implicit", "explicit", "branch"])
def test_3_close_uses_the_repository_backup_setting(env, case):
    _claude(env, True)
    settings = _config(env)
    if case in ("landed", "explicit", "branch"):
        env.repo.write("forge.local.toml", 'reviews = "codex"\n')
    item, where = env.start_fix(**({"done_when": "Set review_backup in forge.toml"} if case == "branch" else {}))
    if case == "invalid":
        _settings(env, settings + 'review_backup = "other"\n')
    elif case in ("landed", "branch"):
        _settings(env, 'review_backup = "claude"\n' + settings)
    if case == "branch":
        env.commit(where, "forge.toml", settings + 'review_backup = "codex"\n',
                   "Set the branch backup\n\nProof list:\n- Done when: check: Set review_backup in forge.toml")
    env.reviews(UNREADABLE, UNREADABLE, CLEAN)

    result = env.close(item)

    if case == "invalid":
        assert result.returncode == 1
        assert "review_backup must be one of codex, claude, antigravity" in result.stderr
        assert not _engines(env)
    elif case in ("explicit", "branch"):
        assert result.returncode == 1, result.stdout
        assert _engines(env) == ["codex", "codex"], result.stderr
        if case == "branch":
            assert "already the primary reviewer" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        assert _engines(env) == ["codex", "codex", "claude"]
    if case == "landed":
        _settings(env, settings)
        env.commit(where, "app.py", "print('hello after main changed')\n")
        env.reviews(UNREADABLE, UNREADABLE, CLEAN)
        result = env.close(item)
        assert result.returncode == 1 and "did not finish a review twice" in result.stderr
        assert _engines(env)[3:] == ["codex", "codex"]
