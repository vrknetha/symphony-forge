"""Save and remove a started story part so it can start again."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from forge import antigravity, machine, stops, story
from forge.workflows import repo_runtime as repo

from forge.workflows import task_records as task
from forge.adapters.process_control import _alive
from forge.git.item_records import _item_file
from forge.state.run_files import read_record
from forge.workflows import board_reads as board
from forge.workflows import land
from forge.workflows.close_remote import gh


def _stacked_parts(top: Path, main: str, item: str) -> list[str]:
    refs = repo.git("for-each-ref", "--format=%(refname)", "refs/heads/task/",
                    "refs/remotes/origin/task/", cwd=top).splitlines()
    dependents = set()
    for branch in {ref.split("/task/", 1)[1] for ref in refs}:
        for index, char in enumerate(branch):
            if char != "-":
                continue
            other = f"{branch[:index]}/{branch[index + 1:]}"
            if other == item or not repo.ITEM.fullmatch(other):
                continue
            rel = repo.state_path(other)
            state = story.json_of(story.show(top, f"origin/task/{branch}", rel)
                                  or story.show(top, f"task/{branch}", rel))
            if (state.get("branch") == f"task/{branch}" and state.get("stacked_on") == item
                    and not task._merged(main, other, top)):
                dependents.add(other)
    return sorted(dependents)


def _save(top: Path, path: Path | None, tip: str, name: str) -> str:
    with TemporaryDirectory() as folder:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(folder) / "index")}
        where = path or top
        repo.git("read-tree", tip, cwd=where, env=env)
        if path and (files := task.worktree_files(path)):
            added = repo.run("git", "--literal-pathspecs", "add", "-A", "-f",
                             "--pathspec-from-file=-", "--pathspec-file-nul",
                             cwd=path, env=env, input="\0".join(files) + "\0")
            added.check_returncode()
            staged = repo.git("ls-files", "--stage", "-z", cwd=path, env=env)
            gitlinks = [entry.partition("\t")[2] for entry in staged.split("\0")
                        if entry.startswith("160000 ")]
            if any(link == file.rstrip("/") or file.endswith("/") and link.startswith(file)
                   for link in gitlinks for file in files):
                raise ValueError("The worktree has a changed nested Git checkout. Save it separately first.")
        tree = repo.git("write-tree", cwd=where, env=env)
        commit = repo.git("commit-tree", tree, "-p", tip, "-m", f"Save work before withdrawing {name}", cwd=where)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    ref = f"refs/forge/withdrawn/{name}/{stamp}"
    repo.git("update-ref", ref, commit, "", cwd=top)
    return ref


def withdraw(args: argparse.Namespace) -> None:
    if "FORGE_WORKER" in os.environ:
        raise repo.Refused("Only a person can run forge stop; ask the person to stop the run.", "")
    item = args.item
    match = repo.ITEM.fullmatch(item)
    if not match or not match["task"]:
        raise repo.Refused("Give a story key and part as KEY/TASK.", "forge task withdraw --help")
    top = repo.root()
    retry = f"forge task withdraw {item}"
    name = item.replace("/", "-")
    branch = f"task/{name}"
    head = f"refs/heads/{branch}"
    tags = [f"refs/tags/forge-{kind}/{branch}" for kind in ("start", "plan")]
    done = []
    step = "fetch origin"
    guards = ExitStack()
    try:
        repo.git("fetch", "-q", "--prune", "origin", cwd=top)
        step = "check the part"
        local = repo.run("git", "rev-parse", "-q", "--verify", head, cwd=top).stdout.strip()
        published = {}
        for line in repo.git("ls-remote", "--refs", "origin", head, *tags, cwd=top).splitlines():
            oid, ref = line.split("\t")
            published[ref] = oid
        remote = published.get(head)
        tip = local or remote
        if not tip:
            raise repo.Refused(f"{item} has not started.", "forge next")
        main = story.landed_ref(top)
        merged = f"{item} is already merged. Start a new part instead."
        if task._merged(main, item, top):
            raise repo.Refused(merged, "forge next")
        prs = json.loads(gh(top, "pr", "list", "--head", branch, "--state", "all", "--json", "number,state"))
        if any(pr["state"] == "MERGED" for pr in prs):
            raise repo.Refused(merged, "forge next")
        root = machine.main_checkout(top)
        held = any(entry.get("item") == item and entry.get("repo_root") == root.as_posix()
                   for entry in machine.entries())
        lock = _item_file(top, item, ".lock", "Build", create=False)
        if (held or lock.exists() and _alive(read_record(lock)) is not False
                or not guards.enter_context(land.worktree_cleanup(root, item))
                or any(run.get("kind") == "ci" and run.get("process")
                       and _alive(run["process"]) is not False
                       for run in board.active_runs(root, item))):
            raise repo.Refused(f"A Forge run on this machine holds {item}.", f"forge stop {item}")
        if remote and local and repo.run("git", "merge-base", "--is-ancestor", remote, local,
                                         cwd=top).returncode:
            raise repo.Refused(f"The local branch for {item} is behind or differs from origin. "
                               "Update the local branch first.", retry)
        if dependents := _stacked_parts(top, main, item):
            raise repo.Refused(f"Open parts stacked on {item}: {', '.join(dependents)}. "
                               "Withdraw or finish them first.", "forge next")
        path = story.worktrees(top).get(branch)
        if path and path.resolve() in (top.resolve(), root.resolve()):
            advice = ("Run the command from another checkout." if path.resolve() != root.resolve()
                      else "Switch the main checkout to another branch first.")
            raise repo.Refused(f"{item} is checked out here. {advice}", retry)

        step = "save the part's work"
        saved = _save(top, path, tip, name)
        print(f"Saved work as {saved}.")
        print(f"Recover it with: git branch {saved.removeprefix('refs/forge/')} {saved}")
        done.append(f"saved work as {saved}")

        for pr in prs:
            if pr["state"] == "OPEN":
                number = str(pr["number"])
                step = f"close pull request {number}"
                gh(top, "pr", "close", number, "--comment", "The owner withdrew this part.")
                done.append(f"closed pull request {number}")
        if remove := {ref: published[ref] for ref in (head, *tags) if ref in published}:
            step = "remove the branch and start tags from origin"
            if not local:
                retry = f"git branch {branch} {tip} && {retry}"
            leases = [f"--force-with-lease={ref}:{oid}" for ref, oid in remove.items()]
            repo.git("push", "-q", "--atomic", *leases, "origin",
                     *(f":{ref}" for ref in remove), cwd=top)
            done.append("removed the published branch and start tags")
        for tag in tags:
            step = f"remove local tag {tag}"
            repo.git("update-ref", "-d", tag, cwd=top)
        done.append("cleared the local start tags")
        if folder := path or story.missing_worktree(top, branch):
            step = "remove the worktree"
            repo.git("worktree", "remove", "--force", str(folder), cwd=root)
            done.append("removed the worktree")
        if local:
            step = "remove the local branch"
            repo.git("branch", "-D", branch, cwd=root)
            done.append("removed the local branch")
            retry = f"git branch {branch} {tip} && {retry}"
        step = "clear the part's old run records"
        antigravity.clean_item(top, item, path)
        records = _item_file(top, item, ".*", "Build", create=False)
        for record in records.parent.glob(records.name):
            record.unlink()
        stops.lift(top, item)
        (repo.forge_dir(root) / "prs-cache.json").unlink(missing_ok=True)
    except (OSError, ValueError, subprocess.CalledProcessError, repo.Refused) as exc:
        if isinstance(exc, repo.Refused) and not done:
            raise
        detail = ((exc.stderr or exc.stdout or str(exc)).strip()
                  if isinstance(exc, subprocess.CalledProcessError) else str(exc).partition("\nNext: ")[0])
        progress = f"Forge {', '.join(done)}. " if done else "Work stays in place. "
        raise repo.Refused(f"{progress}Could not {step}. {detail}", retry) from exc
    finally:
        guards.close()
    print(f"Withdrew {item}.")


COMMANDS = [
    {"words": "task withdraw", "run": "withdraw", "changes_state": True,
     "help": "Save a started part and remove its branch and worktree",
     "args": [(("item",), {"metavar": "KEY/TASK"})],
     "position": 101,
     "listing": "| `forge task withdraw <KEY>/<TASK>` | Saves a started part locally and removes its branch and worktree |"},
]
