"""Commands and installed git hooks load only the command they run."""
import json
from pathlib import Path

import pytest

from conftest import IDLE_MACHINE
from test_close import env  # noqa: F401
from test_fix_new_repos_get_claude_as_their_worker_by import _new_repo
from test_split_commands import HELP_GOLDEN
from test_upgrade_command import NAME, RELEASE, unsynced_up  # noqa: F401

STORY = "FIX-EVERY-FORGE-PROCESS-INCLUDING-EACH-GIT-H"
BOOTSTRAP_MODULES = {"forge", "forge.cli", "forge.state", "forge.git.transport"}
HOOK_MODULES = BOOTSTRAP_MODULES | {
    "forge.workflows.githooks", "forge.git.item_records", "forge.git.settings",
    "forge.state.item_records", "forge.state.settings",
}
EMPTY_PACKAGE_MODULES = {"forge.git", "forge.workflows"}
# The shared golden now includes fix drop; its help must keep the same lazy-owner contract.
HELP = {**HELP_GOLDEN,
        "task withdraw": "usage: forge task withdraw [-h] KEY/TASK\n\n"
                         "Save a started part and remove its branch and worktree\n\n"
                         "positional arguments:\n  KEY/TASK\n\n"
                         "options:\n  -h, --help  show this help message and exit\n",
        # The handback option moves --change to the next line at 80 columns.
        "test": "usage: forge test [-h] [--pytest BASE] [--round BASE] [--handback] [--full]\n"
                "                  [--change]\n\n"
                "Run tests in the machine test lane; --change selects related tests and checks\n\n"
                "options:\n  -h, --help     show this help message and exit\n"
                "  --pytest BASE\n  --round BASE\n  --handback\n  --full\n  --change\n",
        "land": "usage: forge land [-h] [--note TEXT] [--tool FAMILY] [--all] [item ...]\n\n"
                "Build, close, fix and merge a task or fix\n\n"
                "positional arguments:\n  item           the task or fix to land; name several to land only those\n\n"
                "options:\n  -h, --help     show this help message and exit\n"
                "  --note TEXT    guide the first round this run starts\n"
                "  --tool FAMILY  build this item with this tool, now and in later rounds\n"
                "  --all          close and merge every change in close, oldest first\n",
        "hook handoff": "usage: forge hook handoff [-h]\n\n"
                        "Before compaction: save forge next beside the agent's decisions and lessons\n\n"
                        "options:\n  -h, --help  show this help message and exit\n",
        "hook merge-roadmap": "usage: forge hook merge-roadmap [-h] base ours theirs\n\n"
                              "Merge the roadmap or spotted list for git\n\n"
                              "positional arguments:\n  base\n  ours\n  theirs\n\n"
                              "options:\n  -h, --help  show this help message and exit\n"}


def _trace(repo, log):
    # Observe the real entry point; neither parsing nor command results are replaced.
    shim = repo.bin / "forge"
    # Exercise the full-run startup path in a focused test run too.
    trace = log.parent / "release-trace"
    trace.mkdir()
    (trace / "run.json").write_text(
        json.dumps({"run": "startup", "commit": "startup", "group": 1, "sources": {}}), "utf-8")
    # Machine load is irrelevant here, and the fixture's stub would import an extra module.
    source = shim.read_text("utf-8").replace(IDLE_MACHINE, "")
    shim.write_text(source.replace("from forge.cli import main", f'''
import argparse, ast, atexit, json, os
os.environ.setdefault("_FORGE_MAP_TRACE", {json.dumps(trace.as_posix())})
parsers, sources = [], []
original_init, original_parse = argparse.ArgumentParser.__init__, ast.parse
def observe_init(self, *args, **kwargs):
    original_init(self, *args, **kwargs)
    parsers.append(self.prog)
def observe_parse(source, filename="<unknown>", *args, **kwargs):
    sources.append(filename)
    return original_parse(source, filename, *args, **kwargs)
argparse.ArgumentParser.__init__ = observe_init
ast.parse = observe_parse
def record():
    with open({json.dumps(str(log))}, "a", encoding="utf-8") as out:
        out.write(json.dumps({{"argv": sys.argv[1:], "parsers": parsers,
                              "sources": sources,
                              "modules": sorted(name for name in sys.modules
                                                if name == "forge" or name.startswith("forge."))}}) + "\\n")
atexit.register(record)
from forge.cli import main
'''), "utf-8")


def _counted_modules(run):
    return set(run["modules"]) - EMPTY_PACKAGE_MODULES


def _assert_hooks_are_small(repo, client, log, *, parent=None):
    parent_args = ("--parent", parent) if parent else ()
    started = repo.forge("fix", "start", "Small hook client", "--done", "A small commit",
                         "--kind", "mechanical", *parent_args, cwd=client)
    assert started.returncode == 0, started.stdout + started.stderr
    work = Path(started.stdout.splitlines()[0].split(" in ", 1)[1].removesuffix("."))
    _trace(repo, log)
    (work / "change.txt").write_text("small change\n", "utf-8")
    repo.git("add", "change.txt", cwd=work)
    repo.git("commit", "-qm", "Small change", cwd=work)
    repo.git("push", "-q", "-u", "origin", "HEAD", cwd=work)
    runs = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
    assert [run["argv"][:2] for run in runs] == [
        ["--version"], ["hook", "pre-commit"], ["--version"], ["hook", "pre-push"],
    ]
    for probe in runs[::2]:
        assert probe["parsers"] == ["forge"]
        assert probe["sources"] == []
        assert _counted_modules(probe) == BOOTSTRAP_MODULES
    for run in runs[1::2]:
        assert _counted_modules(run) == HOOK_MODULES
        assert run["parsers"] == ["forge", "forge hook", "forge " + " ".join(run["argv"][:2])]
        assert len(run["sources"]) == 1, run["sources"]


@pytest.mark.platform
def test_1_new_clients_git_commit_and_push_build_only_their_hook(repo, gh, tmp_path):
    client = _new_repo(repo, gh, tmp_path)
    initialized = repo.forge("init", "--actions", "yes", cwd=client)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    _assert_hooks_are_small(repo, client, tmp_path / "starts.jsonl")


@pytest.mark.platform
def test_2_upgraded_clients_get_small_hooks(unsynced_up):
    up = unsynced_up
    upgraded = up.run(RELEASE)
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    # Use the installed release launcher and its hook shims, not this checkout's launcher.
    up.repo.bin = up.tmp / "uvbin"
    _assert_hooks_are_small(up.repo, up.folder, up.tmp / "starts.jsonl", parent=f"fix/{NAME}")


@pytest.mark.parametrize("words,expected", HELP.items())
@pytest.mark.platform
def test_3_root_groups_and_commands_keep_their_help(repo, monkeypatch, tmp_path, words, expected):
    monkeypatch.setenv("COLUMNS", "80")
    log = tmp_path / "starts.jsonl"
    if not words:
        monkeypatch.setenv("_FORGE_MAP_TRACE", str(tmp_path / "release-trace"))
        _trace(repo, log)
    result = repo.forge(*words.split(), "--help")
    assert (result.returncode, result.stdout, result.stderr) == (0, expected, "")
    if not words:
        [run] = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
        assert run["parsers"] == ["forge"]
        assert _counted_modules(run) == BOOTSTRAP_MODULES
        assert {row[3] for shard in (tmp_path / "release-trace").glob("*.jsonl")
                for row in map(json.loads, shard.read_text("utf-8").splitlines())} == {"start", "finish"}


@pytest.mark.parametrize("words", [words for words, text in HELP.items()
                                   if words and "\ncommands:\n" not in text])
@pytest.mark.platform
def test_4_command_help_parses_only_its_owner_and_builds_only_its_command(repo, tmp_path, words):
    log = tmp_path / "starts.jsonl"
    _trace(repo, log)
    result = repo.forge(*words.split(), "--help")
    assert result.returncode == 0, result.stderr
    [run] = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
    assert len(run["sources"]) == 1, run["sources"]
    parts = words.split()
    assert run["parsers"] == ["forge", *["forge " + " ".join(parts[:n])
                                         for n in range(1, len(parts) + 1)]]
    assert _counted_modules(run) == BOOTSTRAP_MODULES
