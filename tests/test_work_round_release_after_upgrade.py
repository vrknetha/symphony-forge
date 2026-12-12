"""The pending report and the next work round use the right Forge after an upgrade."""
import re
import sys
import tomllib

from conftest import ROOT, _install
from test_close import env  # noqa: F401
from test_conflicting_pull_requests_stop_check_waits import client  # noqa: F401
from test_running_commands_follow_changed_forge_pin import _earlier_release
from test_work_rounds_merge_default import ITEM, _advance, _handout, rounds  # noqa: F401

STORY = "handback-can-select-the-release-that-ope"
OLD = "v1.2.2"


def _old_pin(config):
    return re.sub(r'^version = ".*"$', f'version = "{OLD}"', config, flags=re.M)


def test_1_pending_handback_runs_the_release_that_opened_the_round(rounds, monkeypatch):
    environment, remote, where, host = rounds
    repo = environment.repo
    launcher = repo.bin / "forge"
    installed = launcher.read_text("utf-8")
    config = (where / "forge.toml").read_text("utf-8")
    _advance(environment, remote, "forge.toml", _old_pin(config))
    _earlier_release(environment)
    # Supply the current release to Git hooks even before it is published.
    version = tomllib.loads(config)["version"].removeprefix("v")
    current = (environment.tmp / "current-bin" / "forge").as_posix()
    _install(repo.bin, "uvx", f"""#!{sys.executable}
import subprocess, sys
assert sys.argv[1:5] == ["-q", "--from", "symphony-forge=={version}", "forge"], sys.argv
sys.exit(subprocess.call([sys.executable, {current!r}, *sys.argv[5:]], timeout=60))
""")
    number, _ = _handout(host)
    launcher.write_text(installed, "utf-8")
    _advance(environment, remote, "forge.toml", 'repo = "forge-source"\n' + config)
    repo.write("src/forge/cli.py", "")
    repo.write("uv.lock", "")
    monkeypatch.setenv("PYTHONPATH", (ROOT / "src").as_posix())
    # Supply the package at uv's boundary. Python's normal import order can still shadow it.
    source = (environment.tmp / "earlier-source").as_posix()
    script = f"""
import sys
sys.path.append({source!r})
from forge import __version__
from forge.cli import main
result = main()
print(f"Handback ran with Forge v{{__version__}}", file=sys.stderr)
raise SystemExit(result)
"""
    _install(repo.bin, "uv", f"""#!{sys.executable}
import subprocess, sys
assert sys.argv[1:6] == ["tool", "run", "--from", "symphony-forge=={OLD[1:]}", "forge"], sys.argv
sys.exit(subprocess.call([sys.executable, "-S", "-c", {script!r}, *sys.argv[6:]], timeout=60))
""")
    handed = host.forge("handback", ITEM, "--round", number, "--subagent", "w1",
                        input="Report: The earlier round is complete.")
    assert handed.returncode == 0, handed.stdout + handed.stderr
    assert f"Handback ran with Forge {OLD}" in handed.stderr


def test_2_work_uses_the_refreshed_items_pin_and_shared_reviews(rounds):
    environment, remote, where, host = rounds
    repo = environment.repo
    config = (where / "forge.toml").read_text("utf-8")
    old = _advance(environment, remote, "forge.toml", _old_pin(config))
    repo.git("fetch", "-q", "origin", "main", cwd=where)
    repo.git("merge", "--no-edit", "origin/main", cwd=where)
    incoming = config + 'reviews = "codex"\n'
    upgraded = _advance(environment, remote, "forge.toml", incoming)
    repo.git("switch", "--detach", old)
    number, _ = _handout(host)
    assert repo.git("merge-base", upgraded, "HEAD", cwd=where) == upgraded
    assert (where / "forge.toml").read_text("utf-8") == incoming
    handed = host.forge("handback", ITEM, "--round", number, "--subagent", "w1",
                        input="Report: The new round is complete.", cwd=where)
    assert handed.returncode == 0, handed.stdout + handed.stderr
