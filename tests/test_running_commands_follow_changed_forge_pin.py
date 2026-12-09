"""An in-flight command hands off before an old release parses upgraded settings."""
STORY = "repin-mid-run"

import json
import re
import shutil
import sys
import tomllib
from pathlib import Path

import pytest

from conftest import FORGE_SHIM, IDLE_MACHINE, REAL_UV, ROOT, _install
from test_close import body, env, run  # noqa: F401
from test_close_waits_for_review_loop_choice import stopped
from test_land import ITEM, URL, _fix, _red_checks, _workers, land  # noqa: F401


def _earlier_release(env, *, real_uv=False):
    # Keep the command under test, but reproduce an earlier release's version and settings
    # vocabulary. Removing fast_test's accepted key makes continuing in the old process fail.
    source = env.tmp / "earlier-source"
    shutil.copytree(ROOT / "src" / "forge", source / "forge",
                    ignore=shutil.ignore_patterns("__pycache__"))
    packaging = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    bundled = packaging["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    for original, packaged in bundled.items():
        target = source / packaged
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / original, target)
    version = source / "forge" / "__init__.py"
    version.write_text(re.sub(r'__version__ = "[^"]+"', '__version__ = "1.2.2"',
                             version.read_text("utf-8")), "utf-8")
    config = source / "forge" / "state" / "settings.py"
    config.write_text(config.read_text("utf-8").replace(', "fast_test": str', ''), "utf-8")
    # The earlier release also ran its full test command locally during close.
    review = source / "forge" / "review.py"
    review.write_text(review.read_text("utf-8").replace(
        "closing: bool = True", "closing: bool = False"), "utf-8")
    _install(env.repo.bin, "forge", FORGE_SHIM.format(python=sys.executable,
                                                     src=source.as_posix()))
    selected_bin = env.tmp / "current-bin"
    selected_bin.mkdir()
    _install(selected_bin, "forge", FORGE_SHIM.format(python=sys.executable,
                                                     src=(ROOT / "src").as_posix()))
    # Only uv's package acquisition is faked: the selected release runs the real CLI and
    # its actual close, tests, review and GitHub checks decide whether this command succeeds.
    _install(env.repo.bin, "uv", f'''#!{sys.executable}
import json, os, pathlib, subprocess, sys
# Match FORGE_SHIM's idle machine when the selected release runs in this process.
if hasattr(os, "getloadavg"):
    os.getloadavg = lambda: (0.0, 0.0, 0.0)
args = sys.argv[1:]
here = pathlib.Path(__file__).resolve().parent
with open(here / "uv-calls.jsonl", "a", encoding="utf-8") as log:
    log.write(json.dumps({{"args": args, "cwd": os.getcwd()}}) + "\\n")
os.environ["PATH"] = {json.dumps(selected_bin.as_posix())} + os.pathsep + os.environ["PATH"]
sys.path.insert(0, {json.dumps((ROOT / 'src').as_posix())})
{IDLE_MACHINE}
if args[:4] == ["run", "--isolated", "--no-project", "--with"]:
    program = args.index("python")
    assert args[program:program + 3] == ["python", "-I", "-c"], args
    if {real_uv!r}:
        # Substitute package acquisition only; uv still selects and launches Python.
        bootstrap = "import sys; sys.path.insert(0, " + repr({json.dumps((ROOT / 'src').as_posix())}) + "); "
        command = [{json.dumps(REAL_UV)}, *args[:3], "--offline", "--no-python-downloads",
                   *args[5:program], *args[program:program + 3], bootstrap + args[program + 3]]
        sys.exit(subprocess.run(command, timeout=180).returncode)
    exec(args[program + 3])
    sys.exit(0)
assert args[:3] == ["tool", "run", "--from"], args
assert args[4] == "forge", args
from forge.cli import main
sys.argv = ["forge", *args[5:]]
sys.exit(main())
''')


def _upgrade_default(env, upgraded):
    env.commit(env.repo.path, "forge.toml", upgraded, "Upgrade Forge")
    env.repo.git("push", "-q", "origin", "main")


def _worker_merges_upgrade(env, upgraded):
    # The model edits and merges git; Forge decides whether and how its command continues.
    env.repo.enable_claude_sdk()
    module = env.repo.bin / "claude_agent_sdk" / "__init__.py"
    worker = module.read_text("utf-8")
    upgrade = f'''import subprocess
root = Path({json.dumps(env.repo.path.as_posix())})
if (root / "forge.toml").read_text("utf-8") != {json.dumps(upgraded)}:
    (root / "forge.toml").write_text({json.dumps(upgraded)}, encoding="utf-8")
    for args in (["add", "forge.toml"], ["commit", "--allow-empty", "-q", "-m", "Upgrade Forge"],
                 ["push", "-q", "origin", "main"]):
        subprocess.run(["git", "-C", str(root), *args], check=True,
                       stdin=subprocess.DEVNULL, timeout=60)
subprocess.run(["git", "fetch", "-q", "origin"], check=True,
               stdin=subprocess.DEVNULL, timeout=60)
subprocess.run(["git", "merge", "-q", "--no-edit", "origin/main"], check=True,
               stdin=subprocess.DEVNULL, timeout=60)
'''
    upgrade = "".join("    " + line + "\n" for line in upgrade.splitlines())
    # Attach the model's edit to the SDK message boundary, independently of the
    # land fixture's separate commit behavior.
    marker = '    yield AssistantMessage([TextBlock("SDK worker output")], options.model)'
    module.write_text(worker.replace(marker, upgrade + marker, 1), "utf-8")


@pytest.mark.parametrize("adoption", ["fresh", "earlier-adopted"])
@pytest.mark.parametrize("stage", ["land-build", "land-fix", "close-merge", "land-merge",
                                   "land-guide-conflict", "close-guide-conflict"])
@pytest.mark.platform
def test_1_running_command_continues_under_the_pin_merged_from_upgraded_default(
        land, adoption, stage, monkeypatch):
    env = land
    current = env.repo.forge("--version").stdout.split()[-1]
    if adoption == "earlier-adopted":
        fixture = ROOT / "tests" / "fixtures" / "adopted-v1.2.2" / "client"
        for path in fixture.rglob("*"):
            if path.is_file():
                target = env.repo.path / path.relative_to(fixture)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
        env.repo.git("add", "-A")
        env.repo.git("commit", "--allow-empty", "-q", "-m", "Repo adopted on the earlier release")
    original = (env.repo.path / "forge.toml").read_text("utf-8")
    original = re.sub(r'version = "[^"]+"', 'version = "v1.2.2"', original)
    original = original.replace('workers = "codex"', 'workers = "claude"')
    original = original.replace('model = "gpt-6.1-sol"', 'model = "opus"')
    original = re.sub(r'^subagents = .*\n|^subagent_effort = .*\n', '', original, flags=re.M)
    if stage == "land-fix":
        # A fix's first P1 is now a follow-up. A real failed test still needs a repair round.
        suite = env.tmp / "suite.py"
        suite.write_text('import pathlib, sys\nsys.exit(not pathlib.Path("work-1.txt").exists())\n',
                         "utf-8")
        original = re.sub(r'^test_place = .*\n', '', original, flags=re.M)
        original = 'test_place = "local"\n' + original
        original = ("test = " + json.dumps(f'"{sys.executable}" "{suite}"') + "\n"
                    + re.sub(r'^test = .*\n', '', original, flags=re.M))
    env.commit(env.repo.path, "forge.toml", original, "Run the pinned earlier release")
    guide_conflict = stage.endswith("guide-conflict")
    guide = ".codex/skills/forge/SKILL.md"
    if guide_conflict:
        baseline = ((env.repo.path / guide).read_text("utf-8")
                    if (env.repo.path / guide).exists() else
                    (ROOT / "src" / "forge" / "templates" / "skill.md").read_text("utf-8"))
        env.commit(env.repo.path, guide, baseline.replace("# Forge", "# Earlier Forge", 1),
                   "Keep the earlier generated guide")
    env.repo.git("push", "-q", "origin", "main")
    where = _fix(env, "started" if stage == "land-build" else "working",
                 worked=stage != "land-build")
    upgraded = original.replace('version = "v1.2.2"',
                                f'version = "{current}"\nfast_test = ""')
    if guide_conflict:
        env.commit(where, guide, baseline.replace("# Forge", "# Worker Forge", 1),
                   "Refresh the worker's generated guide")
        env.commit(env.repo.path, guide, baseline.replace("# Forge", "# Default Forge", 1),
                   "Refresh the default branch's generated guide")
    if stage in ("close-merge", "land-merge") or guide_conflict:
        _upgrade_default(env, upgraded)
        if not guide_conflict:
            # Preserve the pin-handoff rule for a refresh GitHub requires.
            env.gh.respond("pr", "list", "--head", stdout='[{"number":7,"state":"OPEN",'
                           '"body":"","isDraft":true,"mergeStateStatus":"BEHIND"}]')
    else:
        _worker_merges_upgrade(env, upgraded)
    _earlier_release(env)
    monkeypatch.setenv("FORGE_PINNED_RUN", "v1.2.2")
    command = "close" if stage.startswith("close-") else "land"
    done = env.repo.forge(command, ITEM, cwd=where)
    assert done.returncode == 0, done.stdout + done.stderr
    notice = (f"Forge pin changed from v1.2.2 to {current}; "
              f"continuing forge {command} with {current}.")
    assert (done.stdout + done.stderr).splitlines().count(notice) == 1
    assert "Ready:" in done.stdout
    if command == "land":
        assert f"a human merges its pull request: {URL}" in done.stdout
    assert len(_workers(env)) == (1 if stage in ("land-build", "land-fix") else 0)
    assert len(env.review_calls()) == (2 if stage == "land-fix" else 1)
    assert env.gh_calls("pr", "ready")
    assert bool(env.gh_calls("api", "--paginate", "--jq", ".check_runs[]")) == (stage != "land-fix")
    env.repo.git("merge-base", "--is-ancestor", "origin/main", "HEAD", cwd=where)
    assert env.repo.git("diff", "--name-only", "--diff-filter=U", cwd=where) == ""
    assert not Path(env.repo.git("rev-parse", "--path-format=absolute", "--git-path",
                                 "MERGE_HEAD", cwd=where)).exists()
    dispatches = [json.loads(line) for line in
                  (env.repo.bin / "uv-calls.jsonl").read_text("utf-8").splitlines()]
    if guide_conflict:
        sync_dispatch, dispatch = dispatches
        # Conflict regeneration uses the new release's files, keeping the repo's hooks.
        assert sync_dispatch["args"][:10] == ["run", "--isolated", "--no-project", "--with",
            f"symphony-forge=={current.removeprefix('v')}",
            "--python", sys.executable, "python", "-I", "-c"]
        assert Path(sync_dispatch["cwd"]) == where
        # Full sync used to install hooks here. File-only regeneration must leave this
        # unsynced fixture's local hooks absent, as well as preserve hooks that already exist.
        hooks = Path(env.repo.git("rev-parse", "--path-format=absolute", "--git-path",
                                  "hooks", cwd=where))
        assert not (hooks / "pre-commit").exists()
        assert not (hooks / "pre-push").exists()
        template = (ROOT / "src" / "forge" / "templates" / "skill.md").read_text("utf-8").rstrip("\n")
        committed = (ROOT / ".claude/skills/forge/SKILL.md").read_text("utf-8")  # plus known issues
        assert (where / guide).read_text("utf-8") == template + committed[len(template):]
    else:
        [dispatch] = dispatches
    assert dispatch["args"] == ["tool", "run", "--from",
        f"symphony-forge=={current.removeprefix('v')}", "forge", command, ITEM]
    assert Path(dispatch["cwd"]) == where


def test_2_land_keeps_its_one_fix_round_limit_after_the_worker_changes_the_pin(
        land, monkeypatch):
    env = land
    current = env.repo.forge("--version").stdout.split()[-1]
    original = re.sub(r'version = "[^"]+"', 'version = "v1.2.2"',
                      (env.repo.path / "forge.toml").read_text("utf-8"))
    env.commit(env.repo.path, "forge.toml", original, "Run the pinned earlier release")
    env.repo.git("push", "-q", "origin", "main")
    where = _fix(env, "working", worked=True)
    # Persistent CI failures still need repair rounds. P1s no longer block a fix, and P0s
    # stop for the owner; clean reviews leave land's own one-round budget in charge.
    env.checks([run("tests", "failure"), run("forge-pr-check")])
    _red_checks(env)
    upgraded = original.replace('version = "v1.2.2"',
        f'version = "{current}"\nfast_test = ""')
    _worker_merges_upgrade(env, upgraded)
    _earlier_release(env)
    monkeypatch.setenv("FORGE_PINNED_RUN", "v1.2.2")
    done = env.repo.forge("land", ITEM, cwd=where)
    assert done.returncode == 1, done.stdout + done.stderr
    assert len(_workers(env)) == 1, done.stdout + done.stderr
    assert all("no greeting in README" in worker["brief"] for worker in _workers(env))
    assert f"Stopped after one fix round: {ITEM} still has the failing checks." in done.stdout
    notice = (f"Forge pin changed from v1.2.2 to {current}; "
              f"continuing forge land with {current}.")
    assert (done.stdout + done.stderr).splitlines().count(notice) == 1
    assert "Ready:" not in done.stdout
    assert "Checks failed on the pull request: tests." in done.stderr
    assert not env.gh_calls("pr", "merge")
    [dispatch] = [json.loads(line) for line in
                  (env.repo.bin / "uv-calls.jsonl").read_text("utf-8").splitlines()]
    assert dispatch["args"] == ["tool", "run", "--from",
        f"symphony-forge=={current.removeprefix('v')}", "forge", "land", ITEM]
    assert Path(dispatch["cwd"]) == where


def test_3_close_resumes_the_saved_human_accept_choice_under_changed_pin(
        land, monkeypatch):
    env = land
    current = env.repo.forge("--version").stdout.split()[-1]
    original = re.sub(r'version = "[^"]+"', 'version = "v1.2.2"',
                      (env.repo.path / "forge.toml").read_text("utf-8"))
    env.commit(env.repo.path, "forge.toml", original, "Run the pinned earlier release")
    env.repo.git("push", "-q", "origin", "main")
    _earlier_release(env)
    monkeypatch.setenv("FORGE_PINNED_RUN", "v1.2.2")
    item, where = stopped(env)
    reviewed = len(env.review_calls())
    upgraded = original.replace('version = "v1.2.2"',
                                f'version = "{current}"\nfast_test = ""')
    _upgrade_default(env, upgraded)
    reason = "The human accepts the remaining greeting defect for this version"
    env.gh.respond("pr", "list", "--head", stdout='[{"number":7,"state":"OPEN",'
                   '"body":"","isDraft":true,"mergeStateStatus":"BEHIND"}]')
    args = ["close", item, "--resolve", "accept", "--reason", reason]
    saved = env.repo.forge(*args, cwd=where)
    assert saved.returncode == 0, saved.stdout + saved.stderr
    done = env.repo.forge("close", item, cwd=where)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Ready:" in done.stdout
    notice = (f"Forge pin changed from v1.2.2 to {current}; "
              f"continuing forge close with {current}.")
    assert (done.stdout + done.stderr).splitlines().count(notice) == 1
    assert len(env.review_calls()) == reviewed
    assert reason in body(env.gh_calls("pr", "edit")[-1])
    # The held pull request is already open, so continuing close only needs its checks.
    assert env.gh_calls("api", "--paginate", "--jq", ".check_runs[]")
    [dispatch] = [json.loads(line) for line in
                  (env.repo.bin / "uv-calls.jsonl").read_text("utf-8").splitlines()]
    assert dispatch["args"] == ["tool", "run", "--from",
        f"symphony-forge=={current.removeprefix('v')}", "forge", "close", item]
    assert Path(dispatch["cwd"]) == where

    _install(env.repo.bin, "forge", FORGE_SHIM.format(python=sys.executable,
                                                     src=(ROOT / "src").as_posix()))
    replayed = env.repo.forge(*args, cwd=where)
    assert replayed.returncode == 1
    assert "already recorded" in replayed.stderr
