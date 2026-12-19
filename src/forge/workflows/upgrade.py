"""forge upgrade: move a repo to a newer Forge release in one fix, from the install to the close.

It skips the pin check (the command changes the pin), and runs the new release's own sync and
close through uv, so neither an old cached build nor an older forge on PATH writes the files.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import urlopen

from forge import __version__, event_log, land, machine, native, repo, runner, story, task
from forge.workflows import close
from forge.adapters import process_control
from forge.state import locks
from forge.workflows import pins, quicktest
from forge.release_notes import version_order as _numbers

COMMANDS = [{
    "words": "upgrade", "run": "upgrade", "changes_state": False,
    "help": "Upgrade Forge in this repo to a release, or the newest, through one fix",
    "args": [(('release',), {"nargs": "?", "help": "such as v1.3.0; the newest when left out"})],
    "position": 45,
    "listing": "| `forge upgrade [release]` | Upgrades Forge to the release, or the newest: installs it, has it refresh Forge's files in a fix, and closes that fix |",
}]

PYPI = "https://pypi.org/pypi/symphony-forge/json"
LEGACY_SOURCE = "git+https://github.com/knacklabs/symphony-forge@"
RECOVERY = ("https://github.com/vrknetha/symphony-forge/blob/main/docs/guide.md"
            "#recovering-upgrades-from-the-retired-github-repository")
INSTALL = ("uv tool install --force --reinstall --no-cache --python 3.11 "
           "symphony-forge=={version}")
PREFIX = "upgrade-forge-to-"
WHY, DONE = "Upgrade Forge to {release}.", "This repo pins and runs Forge {release}."
RELEASE = re.compile(r"v(\d+)\.(\d+)\.(\d+)")

REFUSALS = {
    "own_repo": ("This is Forge's own repo, which moves its version by releasing a new Forge.",
                 "forge next"),
    "not_default": ("forge upgrade runs from the main checkout on the default branch.",
                    "Move to the main checkout. Drop this fix only if Forge started it and the owner agrees.\n"
                    "Then switch to the default branch and run forge upgrade <release>."),
    "dirty": ("This checkout has changes you haven't committed: {files}.",
              "commit or undo them, then {again}"),
    "wait_end": ("Forge could not end the {command} CI wait for {item} in {repo}.",
                 "Wait for that command to finish, then {again}"),
    "bad_release": ("{release!r} is not a Forge release; a release is v and three numbers, such "
                    "as v1.3.0.", "forge upgrade <release>"),
    "not_newer": ("{default} already pins Forge {pinned}, so {release} would not be an upgrade.",
                  "forge upgrade <a release newer than {pinned}>"),
    "no_newest": ("Forge could not find its newest release: {reason}.",
                  "forge upgrade <release>, naming the release"),
    "other_open": ("The upgrade to Forge {other} is still open in fix {fix}.",
                   "forge upgrade {other} to finish it, or remove it: git worktree remove --force "
                   "{path} && git branch -D fix/{fix}"),
    "leftover": ("Fix {fix} was interrupted as it started, and its folder {path} holds work, so "
                 "Forge left it alone.", "check that folder, then git worktree remove --force "
                 "{path} && git branch -D fix/{fix}, then forge upgrade {release}"),
    "taken": ("Fix {fix} already exists {how}, so Forge left it alone.",
              "{next_command}"),
    "install": ("Installing Forge {release} failed: {reason}",
                "run {install} in your own terminal, then forge upgrade {release}"),
    "stale": ("After the install, your PATH finds {found} instead of Forge {release}.",
              "remove that forge or put uv's tool folder ahead of it on PATH, then "
              "forge upgrade {release}"),
}


def made(item: str, state: dict[str, Any], release: str) -> bool:
    """The fix that forge upgrade makes for this release: its name and its record both say so."""
    return (item == PREFIX + release.replace(".", "-") and state.get("kind") == "fix"
            and state.get("why") == WHY.format(release=release)
            and state.get("done_when") == DONE.format(release=release))


def upgrade(args: argparse.Namespace) -> int:
    with ExitStack() as checkout, ExitStack() as pause:
        return _upgrade(args, checkout, pause)


@contextmanager
def _install_pause(top: Path):
    with runner.install_lock().open("ab") as gate:
        announced = False
        while not locks._try_lock(gate):
            if not announced:
                print("Waiting for another Forge installation.", flush=True)
                announced = True
            time.sleep(0.25)
        runner.signal_wake()
        try:
            yield
        finally:
            locks._unlock(gate)
            gate.close()
            runner.signal_wake()
            runner.resume_after_install(top)


def _wait_to_install(top: Path, release: str) -> None:
    previous: set[str] = set()
    reviewing: dict[int, dict[str, Any]] = {}
    while True:
        background = runner.active()
        paused = background.get("paused") if background else []
        runs = machine.entries()
        if not runs and paused == []:
            # A close can leave the review lane before it records its CI wait.
            # Let it exit or reach that wait before deciding which processes to end.
            reviewing = {pid: who for pid, who in reviewing.items() if machine._running(who)}
            if not reviewing or reviewing.keys() <= {wait["process"]["pid"] for wait in _ci_waits(top)}:
                if background:
                    launchers = _launchers(background)
                    live = process_control._alive(background)
                    if live is None or (live and not process_control._stop(background, False)):
                        repo.refuse(REFUSALS["install"], release=release,
                                    reason="The background runner is still running.",
                                    install=INSTALL.format(version=release.removeprefix("v")))
                    _wait_gone(launchers)
                return
        waiting: dict[str, str | None] = dict.fromkeys(paused or ())
        for run in runs:
            item = run.get("item")
            if run.get("legacy") and not item:
                checkout = Path(run["repo"])
                found = task.branch_item(repo.current_branch(checkout), checkout)
                item = found[0] if found else None
            name = f"{run['repo_name']}: {item or 'command'}"
            waiting[name] = run["kind"]
            if run["kind"] == "review" and (who := run.get("forge")):
                reviewing[who["pid"]] = who
        for name in sorted(waiting.keys() - previous):
            kind = f" ({waiting[name]})" if waiting[name] else ""
            print(f"Waiting for {name}{kind} to finish before installing Forge.", flush=True)
        previous.update(waiting)
        time.sleep(0.25)


def _upgrade(args: argparse.Namespace, checkout: ExitStack, pause: ExitStack) -> int:
    top = repo.root()
    again = " ".join(["forge upgrade", *([args.release] if args.release else [])])
    if repo.config(top)["repo"] == "forge-source":
        repo.refuse(REFUSALS["own_repo"])
    default, branch = repo.default_branch(top), repo.current_branch(top)
    if branch != default:
        repo.refuse(REFUSALS["not_default"])
    # The index and the working tree both, so a staged change undone in the folder still counts;
    # untracked files don't.
    dirty = repo.run("git", "status", "--porcelain", "-z", "--no-renames", "--untracked-files=no",
                     cwd=top).stdout
    if dirty:
        repo.refuse(REFUSALS["dirty"], files=", ".join(entry[3:] for entry in dirty.split("\0") if entry),
                    again=again)
    release = args.release or _newest()
    if not RELEASE.fullmatch(release):
        repo.refuse(REFUSALS["bad_release"], release=release)
    needs_install = _on_path()[0] != release
    pinned = repo.default_config(top)["version"]  # fetches the default branch first
    if _numbers(release) <= _numbers(pinned):
        repo.refuse(REFUSALS["not_newer"], default=default, pinned=pinned, release=release)
    name, ref = PREFIX + release.replace(".", "-"), f"origin/{default}"
    lock = checkout.enter_context((repo.forge_dir(top) / f"land-{name}.lock").open("ab"))
    if not locks._try_lock(lock):
        repo.refuse(land.REFUSALS["item_locked"], item=name)
    checkout.callback(locks._unlock, lock)
    if needs_install:
        pause.enter_context(_install_pause(top))
        _wait_to_install(top, release)
    repo.set_version(story.show(top, ref, "forge.toml") or "", release)  # refuses before anything
    trees = story.worktrees(top)
    for other, path in trees.items():
        if other.startswith(f"fix/{PREFIX}") and other != f"fix/{name}":
            shown = repo.run("gh", "pr", "view", other, "--json",
                             "state,headRefOid,headRefName,baseRefName", cwd=top) if shutil.which("gh") else None
            try:
                pr = json.loads(shown.stdout) if shown and shown.returncode == 0 else {}
            except ValueError:
                pr = {}
            # Squash merges do not make the fix's commits ancestors of the default branch.
            if (isinstance(pr, dict) and pr.get("state") == "MERGED"
                    and pr.get("headRefName") == other and pr.get("baseRefName") == default
                    and pr.get("headRefOid") == repo.git("rev-parse", other, cwd=top)
                    and all(line[:2] == "!!" and line.endswith("/")
                            and Path(line[3:]).name in repo.CACHES for line in repo.git(
                                "status", "--porcelain", "--ignored", "--untracked-files=normal",
                                cwd=path).splitlines())):
                repo.git("worktree", "remove", str(path), cwd=top)
                repo.git("branch", "-D", other, cwd=top)
                print("Removed the finished upgrade's worktree and local branch.", flush=True)
                continue
            repo.refuse(REFUSALS["other_open"], fix=other[4:], path=path,
                        other=other[4 + len(PREFIX):].replace("-", "."))
    why, done = WHY.format(release=release), DONE.format(release=release)

    # 1. The fix, started like forge fix start's, or the one an earlier run left.
    path = trees.get(f"fix/{name}")
    state = {"kind": "fix", "why": why, "done_when": done}
    branch = f"fix/{name}"
    rel = repo.state_path(name)
    remote = repo.git("ls-remote", "--heads", "origin", branch, cwd=top)
    if remote:
        repo.git("fetch", "-q", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}", cwd=top)
    local = story.show(top, branch, rel)
    published = story.show(top, f"origin/{branch}", rel)
    existing = json.loads(local or published or "{}")
    if existing.get("kind") == "fix" and existing.get("branch") == branch and existing.get("drop"):
        source = branch if local else f"origin/{branch}"
        if path and repo.git("status", "--porcelain", "--untracked-files=all", cwd=path):
            repo.refuse(REFUSALS["taken"], fix=name, how="with uncommitted work",
                        next_command=f"git -C {repo.quote(path)} stash push --include-untracked")
        # Inspect every commit, so work that was later reverted still belongs to its fix.
        work = repo.git("log", "--format=", "--name-only", source,
                        *([f"origin/{branch}"] if published else []), "--not", ref,
                        "--", ".", f":(exclude){rel}", cwd=top)
        next_command = (f"forge fix drop {name} --undo" if existing.get("status") == "dropped"
                        else f"forge close {name}")
        if work:
            repo.refuse(REFUSALS["taken"], fix=name, how="for other work",
                        next_command=next_command)
        if existing.get("status") == "dropped":
            task.fix_drop(argparse.Namespace(item=name, undo=True, because=None))
            path = story.worktrees(top)[branch]
        elif path is None:
            path = task._folder(f"fix-{name}")
            if source != branch:
                repo.git("branch", branch, source, cwd=top)
            repo.git("worktree", "add", "-q", str(path), branch, cwd=top)
        # Restore fetches and reconciles again; check the commits it actually restored.
        if repo.git("log", "--format=", "--name-only", f"{ref}..HEAD",
                    "--", ".", f":(exclude){rel}", cwd=path):
            repo.refuse(REFUSALS["taken"], fix=name, how="for other work",
                        next_command=f"forge close {name}")
        existing = repo.read_state(name, path) or {}
        existing.pop("drop", None)
        existing.update(state)
        repo.commit_state(f"Use the unused fix for Forge {release}",
                          repo.write_state(name, existing, path), top=path)
    if path is None:
        if repo.run("git", "rev-parse", "-q", "--verify", f"refs/heads/fix/{name}", cwd=top
                    ).returncode == 0 or remote:
            repo.refuse(REFUSALS["taken"], fix=name, how="as a branch without its folder",
                        next_command=f"git branch -d fix/{name}")
        path = task._new_checkout(name, f"fix/{name}", f"fix-{name}", ref,
                                  {**state, "base": repo.git("rev-parse", ref, cwd=top)},
                                  f"Start the fix: {why}")
        print(f"Started fix {name} in {path}.", flush=True)
    else:
        found = repo.read_state(name, path) if path.is_dir() else {}
        if found is None:  # interrupted right after the folder was made: take it up only when clean
            if repo.git("rev-list", "HEAD", "--not", ref, cwd=path) or repo.git(
                    "status", "--porcelain", "--untracked-files=all", cwd=path):
                repo.refuse(REFUSALS["leftover"], fix=name, path=path, release=release)
            rel = repo.write_state(name, repo.add_step(
                {**state, "base": repo.git("rev-parse", "HEAD", cwd=path), "status": "started",
                 "branch": f"fix/{name}"}, "start"), path)
            repo.commit_state(f"Start the fix: {why}", rel, top=path)
        elif found.get("why") != why:
            repo.refuse(REFUSALS["taken"], fix=name, next_command=f"forge work {name}",
                        how="for other work" if path.is_dir() else "as a branch without its folder")
        print(f"Continuing fix {name} in {path}.", flush=True)

    # 2. The version, and nothing else, in the fix's forge.toml.
    toml = path / "forge.toml"
    text = toml.read_bytes().decode("utf-8")  # bytes keep its line endings
    edited = repo.set_version(text, release)
    if edited != text:
        toml.write_bytes(edited.encode("utf-8"))
    print(f'Set version = "{release}" in the fix\'s forge.toml.', flush=True)
    quicktest.suggest(path, repo.config(path))

    # 3 and 4. The release installed, and the forge on PATH is it.
    if not needs_install:
        print(f"Forge {release} is already installed, so the install was skipped.", flush=True)
    else:
        for wait in _ci_waits(top):
            process = wait["process"]
            command = wait.get("command", "close")
            live = process_control._alive(process)
            if live is False:
                continue
            launchers = _launchers(process)
            if live is None or not process_control._stop(process, False):
                repo.refuse(REFUSALS["wait_end"], again=again, command=command,
                            item=wait["item"], repo=wait["repo_name"])
            _wait_gone(launchers)
            resume = "forge land --all" if command == "merge train" else f"forge {command} {wait['item']}"
            print(f"Ended {command} for {wait['item']} to install Forge. "
                  f"Run {resume} to resume the CI wait.", flush=True)
        install = INSTALL.format(version=release.removeprefix("v"))
        installed = repo.run(*install.split())
        if installed.returncode:
            reason = (installed.stderr or installed.stdout).strip().splitlines() or ["uv gave no reason"]
            repo.refuse(REFUSALS["install"], release=release, reason=reason[-1], install=install)
        print(f"Installed Forge {release}.", flush=True)
    found, where = _on_path()
    if found != release:
        repo.refuse(REFUSALS["stale"], release=release,
                    found=(f"Forge {found} at {where}" if found else f"a forge of unknown version at {where}")
                    if where else "no forge")
    print(f"The forge on your PATH is Forge {release}.", flush=True)
    pause.close()
    if needs_install:
        # This command still runs the old release. The installed Forge already woke its runner.
        os.environ["FORGE_NO_RUNNER"] = "1"
    _update_tools()

    # 5. The release's own sync refreshes Forge's files in the fix's folder.
    print(f"Running Forge {release}'s forge sync in the fix's folder.", flush=True)
    synced = pins.run_release(release, ["sync"], path)
    if synced:
        return synced

    # 6. One commit: forge.toml and everything sync changed, deletions included, never hook shims.
    changed = close.synced_changes(path)
    # A deletion already staged, such as a rename's old name, is in neither the folder nor the
    # index, so git add can't name it; the commit by path still takes it.
    listed = repo.git("ls-files", "-z", "--", *changed, cwd=path).split("\0") if changed else []
    adding = [rel for rel in changed if rel in listed or (path / rel).exists()]
    if adding:
        repo.git("add", "--", *adding, cwd=path)
    if changed and repo.run("git", "diff", "--cached", "--quiet", "--", *changed, cwd=path).returncode:
        proof = close.generated_fix_proof(done,
            f'forge.toml sets version = "{release}"; '
            f"Forge {release}'s forge sync completed successfully in this fix.", name)
        repo.git("commit", "-q", "-m", f"Upgrade Forge to {release}", "-m", proof,
                 "--", *changed, cwd=path)
        print(f"Committed the upgrade to Forge {release}.", flush=True)
    else:
        print("Nothing new to commit.", flush=True)

    # 7 and 8. The release's own close; its last line says who merges, and its exit code is ours.
    print(f"Running Forge {release}'s forge close {name}.", flush=True)
    status = pins.run_release(release, ["close", name], path)
    if status and LEGACY_SOURCE in (story.show(top, ref, ".github/workflows/forge.yml") or ""):
        print("The default branch still installs Forge from the retired GitHub repository. "
              "If that broke the upgrade's review check, ask the repository owner to follow "
              f"the recovery steps at {RECOVERY}", file=sys.stderr)
    return status


CODEX_INSTALL = ("irm https://chatgpt.com/codex/install.ps1 | iex" if os.name == "nt"
                 else "curl -fsSL https://chatgpt.com/codex/install.sh | sh")  # OpenAI's standalone installer


def _ci_waits(top: Path) -> list[dict[str, Any]]:
    waits = []
    for root in dict.fromkeys([top, *machine.remembered()]):
        activity = event_log.read(root)
        ended = {event.get("run_id") for event in activity if event.get("event") == "run end"}
        for event in activity:
            if (event.get("event") == "run start" and event.get("kind") == "ci"
                    and event.get("id") not in ended
                    and machine._running(event.get("process"))
                    and not any(wait["process"] == event["process"] for wait in waits)):
                waits.append({**event, "repo_name": root.name})
    return waits


def _launchers(process: dict[str, Any]) -> list[dict[str, Any]]:
    """The programs above a process that only start it and wait, such as a virtual environment's
    python.exe on Windows. Each holds the tool environment until it exits, which follows the end of
    its child. A parent counts when it runs the same program and has no other child."""
    def program(who: dict[str, Any]) -> str:
        command = who.get("command", "")
        return Path(command if os.name == "nt" else command.split()[0] if command else "").name.lower()

    try:
        parents = native.parent_ids()
    except (OSError, ValueError, subprocess.CalledProcessError):
        return []  # Nothing is known about the tree, so the install goes on as before.
    found, current = [], process
    for _ in range(len(parents)):
        parent = parents.get(current["pid"], 0)
        above = process_control.identity(parent) if parent > 1 else None
        if (not above or "command" not in above or program(above) != program(current)
                or [pid for pid, up in parents.items() if up == parent] != [current["pid"]]):
            break
        found.append(above)
        current = above
    return found


def _wait_gone(processes: list[dict[str, Any]], seconds: float = 10) -> None:
    """Wait for processes to exit. A program that stays holds no more than this long, and the
    install then says what it cannot replace."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and any(process_control._alive(who) is not False for who in processes):
        time.sleep(0.1)


def _codex_command() -> list[str] | None:
    """The update for the Codex on PATH, from where its real path says it was installed."""
    found = shutil.which("codex")
    if found is None:
        return None
    real = Path(os.path.realpath(found))
    parts = real.parts
    if "node_modules" in parts:  # npm's launcher: <prefix>[/lib]/node_modules/@openai/codex/...
        prefix = Path(*parts[:parts.index("node_modules")])
        prefix = prefix.parent if prefix.name == "lib" else prefix
    elif (real.parent / "node_modules/@openai/codex").is_dir():  # Windows: codex.cmd beside it
        prefix = real.parent
    elif {"Cellar", "Caskroom"} & set(parts):
        return ["brew", "upgrade", "codex"]
    elif "standalone" in parts:  # OpenAI's own installer; only newer Codex has `update`
        # --help starts no session; never pass `update` blind, an old Codex reads it as a prompt.
        helped = repo.run("codex", "--help", timeout=30)
        return ["codex", "update"] if re.search(r"^\s+update\b", helped.stdout, re.M) else None
    else:
        return None
    # --prefix updates the npm copy that is first on PATH, not npm's current global folder.
    return ["npm", "install", "-g", "--prefix", str(prefix), "@openai/codex@latest"]


def _update_tools() -> None:
    """Update Claude Code and the Codex CLI with the installer that installed each, one line
    each. A failure prints the line for the person to run; it never fails the upgrade."""
    codex = _codex_command()
    for name, exe, command in (("Claude Code", "claude", ["claude", "update"]),
                               ("Codex CLI", "codex", codex)):
        if shutil.which(exe) is None:
            continue
        reason = "Forge could not tell which installer put it there"
        where, lead = "run", ""
        if command:
            try:
                done = repo.run(*command, timeout=300)
                output = (done.stderr or done.stdout).strip()
                reason = (output.splitlines() or ["no reason given"])[-1]
                version = re.search(r"\d+\.\d+\.\d+", repo.run(exe, "--version").stdout)
            except (repo.Refused, OSError, subprocess.TimeoutExpired) as error:
                done, version, reason = None, None, str(error).splitlines()[0] or "it did not finish"
            if done and done.returncode == 0 and version:
                print(f"Installed {name} {version[0]}.", flush=True)
                continue
            if done and re.search(r"EACCES|permission denied|sudo|administrator|elevat", output, re.I):
                # Keep this PATH: sudo's own would not find claude or npm.
                where, lead = (("run this in an administrator terminal", "") if os.name == "nt"
                               else ("run", 'sudo env PATH="$PATH" '))
        text = lead + (" ".join(map(repo.quote, command)) if command else CODEX_INSTALL)
        print(f"{name} was not updated ({reason}). To update it, {where}: {text}", flush=True)


def release_notice(top: Path) -> list[str]:
    """Best-effort daily release check, shared by all of this repo's worktrees."""
    try:
        pinned = repo.config(top)["version"]
        cache = repo.forge_dir(top) / f"pypi-release-{repo.now()[:10]}.json"
        try:
            # Exclusive creation claims today's check before contacting PyPI. A failed or
            # interrupted check stays claimed, so other worktrees never retry it today.
            claimed = cache.open("x", encoding="utf-8")
        except FileExistsError:
            tag = json.loads(cache.read_text(encoding="utf-8"))
        else:
            with claimed:
                try:
                    tag = _newest(timeout=3)
                except repo.Refused:
                    tag = None
                json.dump(tag, claimed)
        if isinstance(tag, str) and RELEASE.fullmatch(tag) and _numbers(tag) > _numbers(pinned):
            if _numbers("v1.2.50") <= _numbers(pinned) < _numbers("v1.2.52") <= _numbers(tag):
                return [f"Forge {tag} is out (you pin {pinned}).",
                        "Next: If Forge on PATH is older than v1.2.52, set FORGE_NO_RUNNER=1 "
                        "and keep it set through the upgrade. Stop the background runner by hand. "
                        f"Wait until forge lanes shows no active work. Then run forge upgrade {tag}."]
            return [f"Forge {tag} is out (you pin {pinned}): forge upgrade {tag}",
                    f"Next: forge upgrade {tag}"]
    except (repo.Refused, OSError, ValueError):
        # No cache access or an in-flight writer: this optional notice must not block next.
        pass
    return []


def _newest(timeout: float = 10) -> str:
    """Read the release users can install. Retry one transient server error within the deadline."""
    try:
        end = time.monotonic() + timeout
        try:
            with urlopen(PYPI, timeout=timeout) as response:
                info = json.load(response)["info"]
        except HTTPError as error:
            remaining = end - time.monotonic()
            if not 500 <= error.code < 600 or remaining <= 0:
                raise
            with urlopen(PYPI, timeout=remaining) as response:
                info = json.load(response)["info"]
        tag = f"v{info['version']}"
        if info.get("yanked") or not RELEASE.fullmatch(tag):
            repo.refuse(REFUSALS["no_newest"], reason="PyPI did not report an installable Forge release")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        repo.refuse(REFUSALS["no_newest"], reason=str(error).strip().rstrip("."))
    return tag


def _on_path() -> tuple[str, str]:
    """The release the forge on PATH reports ("" when it can't say), and where it lives."""
    where = shutil.which("forge")
    if where is None:
        return "", ""
    words = repo.run("forge", "--version").stdout.split()
    return (words[-1] if words and RELEASE.fullmatch(words[-1]) else ""), where


def _start_pin(top: Path) -> bool:
    import tomllib

    from forge.git.settings import _config_text, _pin
    from forge.git.transport import read_blob, run
    from forge.state import Refused, refuse
    from forge.state.settings import REFUSALS as SETTINGS_REFUSALS, VERSION

    if run("git", "remote", "get-url", "origin", cwd=top).returncode:
        return False
    forwarded = "FORGE_START_BASE" in os.environ
    base = pins.start_base(top)
    if (text := read_blob(top, f"{base}:forge.toml")) is None:
        return False
    pin = _pin(text)
    if not forwarded and pins._older(pin) and pin == _pin((top / "forge.toml").read_text("utf-8")):
        return False  # Keep the existing pending-upgrade rule when both pins agree.
    if forwarded or not VERSION.fullmatch(pin):
        _config_text(text)
        return True
    source = tomllib.loads(text).get("repo") == "forge-source" and all(
        run("git", "cat-file", "-e", f"{base}:{name}", cwd=top).returncode == 0
        for name in ("src/forge/cli.py", "uv.lock"))
    if pin == __version__:
        try:
            _config_text(text)
            return True
        except Refused:
            if not source:
                raise
    if not source:
        if not shutil.which("uv"):
            refuse(SETTINGS_REFUSALS["pin"], installed=f"v{__version__}", pinned=f"v{pin}", package_version=pin)
        sys.exit(pins.run_release(f"v{pin}", sys.argv[1:], top, start_base=base))
    from forge.workflows import land

    sys.exit(land.run_start_checkout(top, base, sys.argv[1:]))


def check_pin(cwd: str | os.PathLike[str] | None = None, item: str = "", words: str = "",
              tool: str | None = None) -> None:
    """Run the release forge.toml pins through uv when the installed Forge isn't it, else refuse.

    A folder outside git, or a repo with no forge.toml yet (before init or migrate), has no pin.
    On the default branch a newer Forge runs while an upgrade fix waits: the default branch as last
    fetched still pins an older one, and a fix worktree pins the installed one.
    """
    from forge.git import github
    from forge.git.settings import _pin, config
    from forge.git.transport import (
        current_branch, default_branch, merge_open, require_finished_merge, run,
    )
    from forge.state import refuse
    from forge.state.item_records import ITEM
    from forge.state.settings import REFUSALS as SETTINGS_REFUSALS, VERSION

    github.wait_for_reset = words in ("close", "merge", "land")
    if words == "work":
        from forge.worker import prepare
        _, top, _, _ = prepare(item, tool)
        if merge_open(top):
            return  # The installed Forge must recover this merge before reading its pin.
        cwd = top  # Select the release in the refreshed item, even from another checkout.
    else:
        done = run("git", "rev-parse", "--show-toplevel", cwd=cwd)
        if done.returncode:
            return
        top = Path(done.stdout.strip())
    if words == "land":
        from forge import story

        if ITEM.fullmatch(item):
            branches = ((f"task/{item.replace('/', '-')}",) if "/" in item
                        else (f"fix/{item}", f"forge/{item}"))
            trees = story.worktrees(top)
            for branch in branches:
                if branch in trees:
                    require_finished_merge(trees[branch], item)
        require_finished_merge(top, item)
    if not (top / "forge.toml").is_file():
        return
    try:
        if pins._starts_work(words, item, top) and _start_pin(top):
            return
    except subprocess.CalledProcessError as exc:
        from forge.cli import REFUSALS as CLI_REFUSALS

        refuse(CLI_REFUSALS["failed"], command=" ".join(map(str, exc.cmd[:2])),
               problem=(exc.stderr or exc.stdout or f"exit code {exc.returncode}").strip())
    if words == "land" or (words != "handback" and (top / "src/forge/cli.py").is_file()):
        from forge.workflows import land
        if (status := land.checkout_pin(top, item if words == "land" else "", sys.argv[1:])) is not None:
            sys.exit(status)
    opening = ""
    if words == "handback" and ITEM.fullmatch(item):
        opening = pins.opening_pin(top, item)
    older, retired = _pin(text := (top / "forge.toml").read_text(encoding="utf-8")), re.search(r"^\s*aws_runners\s*=", text, re.M)
    pinned = opening or (older if retired and VERSION.fullmatch(older) and pins._older(older) else config(top)["version"].removeprefix("v"))  # only an older pin reads aws_runners
    if pinned == __version__:
        return
    from forge import story

    trees = story.worktrees(top)
    here = {path: _pin((path / "forge.toml").read_text(encoding="utf-8"))
            for path in trees.values() if (path / "forge.toml").is_file()}
    landed_ref = story.landed_ref(top)
    landed = _pin(story.show(top, landed_ref, "forge.toml") or "")
    # Task start must update its story before an old checkout can hand it to the old release.
    if (words == "task start" and (task := ITEM.fullmatch(item)) and task["task"]
            and landed_ref == f"origin/{default_branch(top)}" and pins._older(pinned, landed)):
        return
    branch = current_branch(top)
    if not opening and branch == default_branch(top) and pins._older(pinned) and pins._older(landed):
        upgrade = next((branch[4:] for branch, path in trees.items()
                        if branch.startswith("fix/") and here.get(path) == __version__), "")
        if upgrade and not retired:  # else the old pin reads it
            print(f"Forge v{__version__} runs here while the upgrade in fix {upgrade} waits for its "
                  "merge.", file=sys.stderr)
            return
    branches = (f"fix/{item}", f"forge/{item}", f"task/{item.replace('/', '-')}", f"story/{item}")
    folder = next((trees[branch] for branch in branches if item and branch in trees), None)
    if not opening and folder is not None and folder != top and here.get(folder) == __version__:
        refuse(SETTINGS_REFUSALS["pin_elsewhere"], item=item, folder=folder, installed=f"v{__version__}",
               pinned=f"v{pinned}", words=words)
    # Run the pinned release through uv instead, unless this already is that run (no loop).
    if shutil.which("uv") and os.environ.get("FORGE_PINNED_RUN") != f"v{pinned}":
        advice = (f" Merge origin/{default_branch(top)} into this branch to use Forge v{__version__} "
                  "and its rules." if pins._older(pinned) and landed == __version__
                  and landed_ref == f"origin/{default_branch(top)}"
                  and branch and branch != default_branch(top) else "")
        print(f"Forge v{__version__} is installed, but this repo pins v{pinned}, so v{pinned} runs "
              f"through uv.{advice}", file=sys.stderr)
        sys.exit(pins.run_release(f"v{pinned}", sys.argv[1:], cwd))
    refuse(SETTINGS_REFUSALS["pin"], installed=f"v{__version__}", pinned=f"v{pinned}", package_version=pinned)


def resume_pin(top: Path, previous: str, rounds: int | None = None, *, accepted: bool = False,
               before: list[str] | None = None) -> None:
    """Hand a running command to a changed pin, finishing its nested close when needed."""
    from forge.git.settings import _pin
    from forge.git.transport import forge_dir
    from forge.state.settings import VERSION

    release = "v" + _pin((top / "forge.toml").read_text(encoding="utf-8"))
    if release == previous or release == f"v{__version__}" or not VERSION.fullmatch(release):
        return
    print(f"Forge pin changed from {previous} to {release}; "
          f"continuing forge {sys.argv[1]} with {release}.", flush=True)
    if rounds is not None:
        os.environ["FORGE_LAND_ROUNDS"] = str(rounds)
    if accepted:
        os.environ["FORGE_CLOSE_ACCEPTED"] = "1"
    # The selected release can remove this checkout. A waiting parent must not
    # hold its current directory open on Windows; children still start in top.
    os.chdir(forge_dir(top).parent.parent)
    pins.release_for_handoff()
    if before and (status := pins.run_release(release, before, top)):
        sys.exit(status)
    sys.exit(pins.run_release(release, sys.argv[1:], top))
