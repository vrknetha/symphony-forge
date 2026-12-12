"""Exercise close across SSH with the real helper and a Codex process double."""
import os
import sys

import pytest

from conftest import _install
from ssh_host import setup_machine
from test_close import env

STORY = "codex-reviews-on-linux-ssh-machines-can"
pytestmark = [pytest.mark.platform, pytest.mark.skipif(os.name == "nt", reason="SSH fixture uses a POSIX shell")]


@pytest.fixture
def ssh_review(env, repo, monkeypatch, sdk_data):
    settings = (repo.path / "forge.toml").read_text("utf-8")
    env.commit(repo.path, "forge.toml", settings + 'boxes = "ssh"\nreviews = "codex"\n')
    env.commit(repo.path, "evidence.txt", "The total excludes shipping.\n")
    repo.git("push", "-q", "origin", "main")
    host, _ = setup_machine(repo, monkeypatch, sdk_data, name="review.box")
    item, _ = env.start_fix({"app.py": "print('New total')\n"}, worker="claude")
    env.open_pr("Review the new total")
    monkeypatch.setenv("CODEX_BIN", str(host.home / "no-local-codex"))
    return env, host, item


def install_codex(host, launch_failure=False):
    _install(host.home / ".local/bin", "codex", f'''#!{sys.executable}
import json, sys, tomllib
from pathlib import Path
args = sys.argv[1:]
if args == ["login", "status"]:
    raise SystemExit(0)
if args[0] == "sandbox":
    target = Path(args[args.index("--") + 1])
    if target.resolve() != Path(__file__).resolve():
        raise SystemExit("The Forge wrapper is outside the sandbox")
if "--version" in args:
    print("codex-cli 0.175.0")
    raise SystemExit(0)
configs = [args[i + 1] for i, arg in enumerate(args[:-1]) if arg == "-c"]
if {launch_failure!r} or any(config.startswith("projects.") for config in configs):
    print('Error: unknown configuration field `projects.*.box"` for -c/--config.', file=sys.stderr)
    raise SystemExit("Codex did not start")
tree = Path(args[args.index("-C") + 1])
projects = next(config for config in configs if config.startswith("projects="))
assert tomllib.loads(projects)["projects"][str(tree.resolve())]["trust_level"] == "untrusted"
policy = next(config for config in configs if config.startswith("permissions.autoreview.filesystem="))
assert tomllib.loads(policy)["permissions"]["autoreview"]["filesystem"][":workspace_roots"] == "read"
sys.stdin.read()
evidence = tree / "evidence.txt"
observed = evidence.read_text().strip()
report = {{"findings": [{{"title": observed.rstrip("."),
    "body": observed + "\\nGain 4, Work 1, Harm 5",
    "priority": "P0", "confidence": 0.99, "category": "bug",
    "code_location": {{"file_path": evidence.as_posix(), "line": 1}}}}],
    "review_completion": "complete", "overall_correctness": "patch is incorrect",
    "overall_explanation": "The total excludes shipping.", "overall_confidence": 0.99}}
Path(args[args.index("--output-last-message") + 1]).write_text(json.dumps(report), encoding="utf-8")
''')


def test_1_close_keeps_a_citation_to_unchanged_ssh_evidence(ssh_review):
    close, host, item = ssh_review
    install_codex(host)
    result = close.close(item)
    output = result.stdout + result.stderr
    assert "The total excludes shipping (evidence.txt:1)" in output, output
    assert not close.review_calls()


def test_2_close_names_the_verified_codex_launch_failure(ssh_review):
    close, host, item = ssh_review
    install_codex(host, launch_failure=True)
    result = close.close(item)
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert ("Codex rejected the review folder's trust setting because the folder path contains a dot"
            in output), output
    assert f"use a compatible Codex binary, then forge close {item}" in output, output
    assert not close.review_calls()
