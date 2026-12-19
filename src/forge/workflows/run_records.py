"""Workflow helpers for process execution, Claude output parsing, routing, and cwd safety."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from forge.git import github, transport
from forge.state import refuse
from forge.state.agychat import coordinator_app
from forge.state.settings import REFUSALS

COMMIT_NUDGE = ("Your turn ended with changes left uncommitted, so the review can't see them. "
                "Before you stop, $test_step "
                "End your turn only once nothing is left uncommitted.\n")


def _last(done: subprocess.CompletedProcess[str] | Exception) -> str:
    if not isinstance(done, (subprocess.CompletedProcess, subprocess.CalledProcessError)):
        return str(done).partition("\nNext: ")[0]
    return ((done.stderr or "").strip() or (done.stdout or "").strip() or f"exit code {done.returncode}").splitlines()[-1]


def saved_commit(top: Path, head: str) -> bool:
    """A matching tree alone cannot prove that a local commit was pushed."""
    from forge import repo
    from forge.workflows import story

    return bool(repo.git("for-each-ref", "--count=1", f"--contains={head}", "--format=%(refname)",
                         "refs/remotes/origin", cwd=top)) or repo.run(
        "git", "merge-base", "--is-ancestor", head, story.landed_ref(top), cwd=top).returncode == 0


def _removable(path: Path, ref: str, head: str) -> bool:
    from forge import repo
    from forge.workflows import task

    return (not (path / ".gitmodules").exists()
            and repo.git("rev-parse", "--symbolic-full-name", "HEAD", cwd=path) == ref
            and repo.git("show-ref", "--hash", "--verify", "HEAD", cwd=path) == head
            and not task.worktree_files(path))


def _ancestor_pids() -> set[int]:
    """Return this process and its direct ancestor PIDs (e.g. a pin-handoff parent waiting on merge)."""
    import sys

    pids = {os.getpid()}
    pid = os.getppid()
    for _ in range(32):
        if pid <= 1 or pid in pids:
            break
        pids.add(pid)
        if sys.platform == "linux":
            try:
                stat_text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
                pid = int(stat_text.rsplit(")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                break
        elif sys.platform == "darwin":
            done = subprocess.run(["/bin/ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True)
            if done.returncode or not done.stdout.strip().isdigit():
                break
            pid = int(done.stdout.strip())
        else:
            break
    return pids


def _is_ancestor_cat_file(pid: int, ancestors: set[int]) -> bool:
    """A parent forge process waiting on a pin handoff keeps a read-only git cat-file --batch open."""
    import sys

    if not ancestors:
        return False
    if sys.platform == "linux":
        try:
            stat_text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
            ppid = int(stat_text.rsplit(")", 1)[1].split()[1])
            if ppid not in ancestors:
                return False
            argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            return len(argv) >= 3 and Path(os.fsdecode(argv[0])).name == "git" and argv[1:3] == [b"cat-file", b"--batch"]
        except (OSError, ValueError, IndexError):
            return False
    if sys.platform == "darwin":
        done = subprocess.run(["/bin/ps", "-o", "ppid=,command=", "-p", str(pid)], capture_output=True, text=True)
        parts = done.stdout.strip().split(None, 1)
        if done.returncode or len(parts) < 2 or not parts[0].isdigit() or int(parts[0]) not in ancestors:
            return False
        argv = parts[1].split()
        return len(argv) >= 3 and Path(argv[0]).name == "git" and argv[1:3] == ["cat-file", "--batch"]
    return False


def _checkout_in_use(path: Path, *, ignore_ancestors: bool = False) -> bool:
    """A process with this working directory can still write after the worktree moves."""
    import sys
    from contextlib import suppress

    folder = path.resolve()
    ignored = _ancestor_pids() if ignore_ancestors else set()
    if sys.platform == "darwin":
        cwd = subprocess.run(["/usr/sbin/lsof", "-a", "-u", str(os.getuid()), "-d", "cwd", "-Fpn0"],
                             capture_output=True, timeout=5, check=True)
        current_pid = -1
        for raw_field in cwd.stdout.split(b"\0"):
            field = raw_field.lstrip(b"\r\n")
            if field.startswith(b"p") and field[1:].isdigit():
                current_pid = int(field[1:])
            elif field.startswith(b"n/"):
                if (current_pid not in ignored
                        and Path(os.fsdecode(field[1:])).is_relative_to(folder)
                        and not _is_ancestor_cat_file(current_pid, ignored)):
                    return True
        return False
    if sys.platform == "linux":
        proc = Path("/proc")
        if not (proc / "self/cwd").is_symlink(): return True
        for process in proc.iterdir():
            if not process.name.isdecimal(): continue
            pid = int(process.name)
            if pid in ignored: continue
            with suppress(OSError):
                if ((process / "cwd").readlink().is_relative_to(folder)
                        and not _is_ancestor_cat_file(pid, ignored)):
                    return True
        return False
    # Windows holds a process's current directory open so Git cannot move it.
    return os.name != "nt"


def _remove_finished(main: Path, path: Path, ref: str, head: str, report, *,
                     restore_lock: bool) -> subprocess.CompletedProcess[str] | None:
    import tempfile
    from contextlib import suppress
    from forge import repo
    from forge.workflows import githooks, sync

    if not restore_lock and repo.git("status", "--porcelain", "--", "uv.lock", cwd=path):
        return None
    # Git's removal check skips ignored files. Move away from the editor's path before checking them again.
    scratch = Path(tempfile.mkdtemp(prefix=".forge-tidy-", dir=path.parent))
    moved = scratch / "worktree"
    try:
        done = repo.run("git", "worktree", "move", str(path), str(moved), cwd=main)
        if done.returncode: return done
        if _checkout_in_use(moved) or not _removable(moved, ref, head): return None

        if restore_lock:
            if repo.run("git", "diff", "--cached", "--quiet", "--", "uv.lock", cwd=moved).returncode:
                return None  # Tests do not stage their lockfile changes.
            if repo.run("git", "diff", "--quiet", "--", "uv.lock", cwd=moved).returncode == 1:
                repo.git("checkout", "--", "uv.lock", cwd=moved)

        untracked = {moved / name for name in repo.git(
            "ls-files", "--others", "--exclude-standard", "-z", cwd=moved).split("\0")}
        for shim, expected in githooks.shims(moved, repo.config(moved)).items():
            if shim in untracked and not shim.is_symlink() and sync.read(shim) == expected:
                shim.unlink()
        if not _removable(moved, ref, head): return None
        return repo.run("git", "-c", "status.showUntrackedFiles=all", "worktree", "remove", str(moved), cwd=main)
    finally:
        if moved.exists():
            restored = repo.run("git", "worktree", "move", str(moved), str(path), cwd=main)
            if restored.returncode and report is not None:
                report(f"Forge kept the worktree at {moved}: {_last(restored)}",
                       f"git worktree move {repo.quote(str(moved))} {repo.quote(str(path))}")
        with suppress(OSError):
            scratch.rmdir()  # Never delete files if Git could not move the worktree back.


def questions(*answers: str) -> str:
    """The trailing Question: blocks of a round's last messages, each once."""
    return "\n\n".join(dict.fromkeys(match[1] for answer in answers
        if (match := re.search(r"(?:\A|\n\s*\n)(Question:.*)\Z", answer.strip(), re.S))))


def _git_status(top: Path, *args: str) -> str:
    from forge import repo

    # The owner can commit a stop while the worker checks its checkout.
    return repo.git("status", "--porcelain", *args, cwd=top, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})


def _restore_settings(item: str, top: Path, state: dict[str, Any]) -> None:
    from forge import repo
    from forge.workflows import task

    if _git_status(top, "--", "forge.toml") and not task.settings_allowed(item, top, state):
        merging = repo.merge_open(top)
        source, name = ("MERGE_HEAD", "the incoming merge") if merging else ("HEAD", "this branch")
        repo.git("restore", f"--source={source}", "--staged", "--worktree", "--", "forge.toml", cwd=top)
        print(f"Restored uncommitted forge.toml changes from {name}; settings change in their own fix.",
              flush=True)


def _test_place(top: Path) -> str:
    from forge import repo

    default = repo.default_branch(top)
    try:
        return repo.default_config(top, at=f"origin/{default}")["test_place"]
    except repo.Refused as exc:
        if exc.entry != repo.REFUSALS["no_config"]:
            raise
        return repo.config(top)["test_place"]


def sample_proof() -> str:
    """The same sample-data proof in the full brief and an unfinished-round reminder."""
    brief = Path(__file__).resolve().parents[1] / "templates" / "brief.md"
    return brief.read_text(encoding="utf-8").split("<!-- sample-data-proof -->\n", 1)[1].strip()


def commit_nudge(top: Path, base: str, incoming: str = "") -> str:
    """Ask the worker to finish the round using its repo's selected test place."""
    from string import Template
    from forge import repo
    from forge.workflows import roles

    merging = repo.merge_open(top)
    cfg = repo.config(top, ref="HEAD" if merging else None)
    sample = repo.sample_data(top, cfg)
    lead = ("Git has a merge open. Resolve the merge conflicts and stage the files. "
            "Keep the incoming forge.toml unless this change allows settings edits. "
            "Commit the merge with the Git hooks enabled. Follow these check instructions. $test_step\n"
            if merging else COMMIT_NUDGE)
    place = "sample" if sample else _test_place(top)
    prompt = Template(lead).substitute(test_step=roles.worker_test_step(place, base, incoming))
    return prompt + ("\n" + sample_proof() + "\n" if sample else "")


def run(*args: str, cwd: str | os.PathLike[str] | None = None,
        input: str | None = None, env: dict[str, str] | None = None,
        timeout: float | None = None, retry_github: bool = True) -> subprocess.CompletedProcess[str]:
    """Keep GitHub request policy above the shared process runner."""
    def execute():
        return transport.run(*args, cwd=cwd, input=input, env=env, timeout=timeout)

    if args[0] != "gh":
        return execute()
    done = (github.request(args, lambda: github.run(args, execute, cwd))
            if retry_github else github.run(args, execute, cwd))
    if args[:3] == ("gh", "pr", "merge") and not done.returncode:
        # Merges must show at once; other pull request changes wait for the minute cache.
        (transport.forge_dir(cwd) / "prs-cache.json").unlink(missing_ok=True)
    return done


def worker_step(name: str, inputs: dict[str, Any]) -> str:
    """Describe only the tool's action, never its output or message contents."""
    actions = {"webSearch": "searching the web", "imageGeneration": "generating an image",
               "sleep": "waiting", "subAgentActivity": "working with a helper",
               "enteredReviewMode": "reviewing", "exitedReviewMode": "finishing the review",
               "contextCompaction": "compacting context"}
    if name in actions:
        return actions[name]
    command = inputs.get("command")
    if isinstance(command, str):
        return "committing" if re.search(r"\bgit\s+commit\b", command) else "running " + " ".join(command.split())
    path = inputs.get("file_path") or inputs.get("path")
    return ("editing " if name in ("Edit", "Write", "fileChange") else "reading ") + " ".join(str(path).split()) if path else "using " + name


def claude_output(top: Path, item: str, ran: dict[str, Any], event: dict[str, Any], *,
                  tracker: Any = None) -> str:
    """Read the same tool actions and result diagnostics for Claude workers and readers, and keep
    the model, effort, session and token use for the run's end."""
    from forge.workflows.event_log import record_progress

    if tracker is not None:
        tracker.record_claude_event(event)
    run_id = ran["run_id"]
    if event.get("type") == "system" and event.get("subtype") == "init":
        chosen = {key: event[key] for key in ("model", "effort") if key in event}
        record_progress(top, item, run_id, **chosen)
        ran.update(chosen)
    response = event.get("response") or {}
    if event.get("type") == "control_response" and response.get("request_id") == "forge-live-settings":
        applied = (response.get("response") or {}).get("applied") or {}
        chosen = {key: applied[key] for key in ("model", "effort") if key in applied}
        record_progress(top, item, run_id, **chosen)
        ran.update(chosen)
    if event.get("type") == "result" and not event.get("parent_tool_use_id"):
        ran.update(chat=event.get("session_id"), **claude_tokens(event.get("usage") or {}))
    content = (event.get("message") or {}).get("content", [])
    for tool in content:
        if isinstance(tool, dict) and tool.get("type") == "tool_use":
            record_progress(top, item, run_id,
                            step=worker_step(tool.get("name", "tool"), tool.get("input") or {}))
    if event.get("type") == "result":
        if event.get("parent_tool_use_id"):
            return ""
        return str(event.get("result") or "\n".join(
            [str(event.get("subtype", "")), *event.get("errors", [])])) + "\n"
    return "".join(c.get("text", "") + "\n" for c in content
                   if isinstance(c, dict) and c.get("type") == "text")


def claude_tokens(usage: dict[str, Any]) -> dict[str, int | None]:
    """Claude's token use in Codex's terms: input counts cached input too; Claude has no
    reasoning count."""
    reported = {key: count for key, count in usage.items() if type(count) is int}
    total = reported.get("input_tokens")
    if total is not None:
        total += sum(reported.get(key, 0) for key in (
            "cache_read_input_tokens", "cache_creation_input_tokens"))
    return {"input_tokens": total, "cached_input_tokens": reported.get("cache_read_input_tokens"),
            "output_tokens": reported.get("output_tokens"), "reasoning_output_tokens": None}


def coordinator() -> str | None:
    """The coordinating app, if one can be identified."""
    return coordinator_app()


def route(cfg: dict[str, Any], tool: str, *, command: str, item: str) -> str:
    """A round runs natively in its coordinating app, otherwise through the tool's kit."""
    if os.environ.get("FORGE_RUNNER") == "1":
        return "kit"
    here = coordinator()
    if cfg["tools"] not in ("both", "antigravity") and here is None:
        refuse(REFUSALS["no_session"], command=command, item=item)
    return "native" if tool == here and here != "antigravity" else "kit"


def _is_same_or_inside(path: Path, folder: Path) -> bool:
    norm_path = Path(os.path.normcase(os.path.realpath(path)))
    norm_folder = Path(os.path.normcase(os.path.realpath(folder)))
    if norm_path.is_relative_to(norm_folder):
        return True
    try:
        if not folder.exists():
            return False
    except OSError:
        return False
    real_path = Path(os.path.realpath(path))
    for candidate in (real_path, *real_path.parents):
        try:
            if os.path.samefile(candidate, folder):
                return True
        except OSError:
            continue
    return False


def leave_folder(folder: Path, destination: Path) -> bool:
    """Move the current process to destination if its cwd is equal to or inside folder."""
    try:
        cwd = Path.cwd()
    except OSError:
        os.chdir(destination)
        return True
    if _is_same_or_inside(cwd, folder):
        os.chdir(destination)
        return True
    return False
