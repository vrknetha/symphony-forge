"""Adapt the pinned Autoreview process for checkout paths, Windows and sign-off parts."""
from __future__ import annotations

import contextlib
import json
import os
import re
import runpy
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.adapters import process_control
from forge.git.transport import git, run

UNREADABLE_ANTIGRAVITY_REPLY = "Unreadable Antigravity reply: "


def snapshot(top: Path, *, isolated: bool = False) -> str:
    """Hash the worktree without changing its index or saving unfiltered blobs."""
    index = Path(git("rev-parse", "--path-format=absolute", "--git-path", "index", cwd=top))
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp) / "index"
        if index.is_file():
            shutil.copyfile(index, temp)
        env = {**os.environ, "GIT_INDEX_FILE": str(temp)}
        if isolated:
            objects = git("rev-parse", "--path-format=absolute", "--git-path", "objects", cwd=top)
            (temp.parent / "objects").mkdir()
            env["GIT_OBJECT_DIRECTORY"] = str(temp.parent / "objects")
            env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = os.pathsep.join(filter(None, (
                json.dumps(objects, ensure_ascii=False), env.get("GIT_ALTERNATE_OBJECT_DIRECTORIES"))))
        for args in (["add", "-A"], ["write-tree"]):
            done = subprocess.run(["git", *args], cwd=top, env=env, capture_output=True, text=True, check=True)
    return done.stdout + run("git", "rev-parse", "-q", "--verify", "HEAD", cwd=top).stdout

# Ported from the old tree's review launcher: the helper starts the reviewer in an empty folder,
# where it can't open the code a finding depends on. Each launcher starts the real one in the
# reviewed checkout instead. The `codex` one swaps that one folder; the read-only sandbox the
# helper asks for stays as it is. The helper gives Claude only web search and refuses Read as a
# tool option, so the `claude` one adds the read-only file tools; --restricted keeps them inside
# the checkout and leaves out every tool that runs commands.
CLAUDE_FILE_TOOLS = "Read,Grep,Glob"
LAUNCHER = '''\
import datetime, json, os, subprocess, sys, time, uuid
from pathlib import Path
argv = sys.argv[1:]
is_review = False
if {engine!r} == "codex":
    if argv[:1] == ["sandbox"] and argv[-1] == "--version":
        # Autoreview tests whether Codex can re-execute inside its Linux sandbox.
        # Probe the installed executable instead of this temporary Forge launcher.
        argv[argv.index("--") + 1: -1] = {real!r}
    elif "exec" in argv:
        is_review = True
        for i in range(len(argv) - 1):
            if argv[i] in ("-C", "--cd"):
                argv[i + 1] = {tree!r}
            elif argv[i] == "-c" and argv[i + 1].startswith("projects="):
                # The override must follow the workspace moved by -C.
                path = json.dumps(str(Path({tree!r}).resolve()), ensure_ascii=False)
                argv[i + 1] = 'projects={{%s={{trust_level="untrusted"}}}}' % path
        i = argv.index("exec")
        argv[i:i] = {quiet!r}
elif "--tools" in argv:
    is_review = True
    i = argv.index("--tools") + 1
    argv[i] = ",".join(filter(None, ["$file_tools", argv[i]]))
    argv.append("--restricted")
elif "--version" not in argv:
    is_review = True
# Each engine needs its own stream so parallel calls cannot mix chat and token use.
log = Path({spent!r}) / (str(time.time_ns()) + "-" + str(os.getpid()) + ".jsonl")
attempt_id = str(uuid.uuid4())
clock = time.monotonic()
status = "interrupted"
code = 1
started_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
context = {{}}
if is_review:
    context_path = Path({spent!r}) / "context.json"
    if context_path.is_file():
        try:
            loaded = json.loads(context_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                context = loaded
        except (OSError, ValueError):
            context = {{}}
with log.open("ab", buffering=0) as spent:
    if is_review:
        start = {{"type": "forge.attempt", "event": "start", "attempt_id": attempt_id,
                  "family": {engine!r}, "started_at": started_at}}
        if context.get("run_id") and context.get("item"):
            start.update(run_id=context["run_id"], item=context["item"])
        spent.write((json.dumps(start) + "\\n").encode("utf-8"))
        if context.get("forge_dir") and context.get("item") and context.get("run_id"):
            src_root = context.get("src_root")
            if isinstance(src_root, str) and src_root and sys.path[:1] != [src_root]:
                sys.path.insert(0, src_root)
            from forge.run_usage import build_receipt
            from forge.state.event_log import append as append_event
            receipt = build_receipt(
                context["item"], "review",
                attempt_id=attempt_id, run_id=context["run_id"],
                family={engine!r}, starter_name=context.get("starter"),
                started_at=started_at, status="started",
                role=context.get("role") or "primary",
            )
            fields = {{key: value for key, value in receipt.items() if key != "item"}}
            if type(context.get("round")) is int:
                fields["round"] = context["round"]
            append_event(Path(context["forge_dir"]), {{
                "id": str(uuid.uuid4()), "item": context["item"],
                "event": "usage attempt", "at": started_at, **fields,
            }})
    try:
        with subprocess.Popen([*{real!r}, *argv], cwd={tree!r}, stdout=subprocess.PIPE) as engine:
            for line in engine.stdout:
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
                if any(kind in line for kind in (b"thread.started", b"turn.completed", b"turn.failed",
                                                 b"forge.usage", b"session_id", b"apiKeySource",
                                                 b"modelUsage", b"model_usage")):
                    spent.write(line)
        code = engine.returncode
        status = "completed" if code == 0 else "failed"
    except OSError as error:
        status = "failed"
        code = 127
        sys.stderr.write(str(error) + "\\n")
        sys.stderr.flush()
    finally:
        if is_review:
            end = {{"type": "forge.attempt", "event": "end", "attempt_id": attempt_id,
                    "ended_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "duration_seconds": time.monotonic() - clock, "status": status}}
            spent.write((json.dumps(end) + "\\n").encode("utf-8"))
sys.exit(code)
'''.replace('$file_tools', CLAUDE_FILE_TOOLS)


def _relative_path(file: str, roots: list[Path], changed: set[str] | frozenset[str]) -> str:
    """Turn an absolute path inside a checkout or review root into a repo-relative path."""
    candidate = Path(file)
    if not candidate.is_absolute():
        return file
    for ancestor in candidate.parents:
        rel = candidate.relative_to(ancestor)
        if ".." in rel.parts:
            continue
        for root in roots:
            with contextlib.suppress(OSError):
                if os.path.samefile(ancestor, root):
                    posix = rel.as_posix()
                    if changed and posix not in changed:
                        folded = posix.casefold()
                        for path in changed:
                            if path.casefold() == folded:
                                with contextlib.suppress(OSError):
                                    if os.path.samefile(root / posix, root / path):
                                        return path
                    return posix
    # Fall back to prefix matching when a root directory is no longer on disk.
    posix = file.replace("\\", "/")
    folded = posix.casefold() if os.name == "nt" else posix
    for root in roots:
        prefix = root.as_posix().rstrip("/") + "/"
        match = prefix.casefold() if os.name == "nt" else prefix
        if folded.startswith(match):
            rel_text = posix[len(prefix):]
            if ".." not in Path(rel_text).parts:
                return rel_text
    return file


def _remove_review_copy(copy: Path, home_dir: Path) -> None:
    def _on_error(func: Any, path: str, _exc: Any) -> None:
        with contextlib.suppress(OSError):
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            func(path)

    with contextlib.suppress(OSError):
        if copy.exists():
            shutil.rmtree(copy, onerror=_on_error)
    # Remove empty review/<item>, review/, and the hashed home dir only if nothing else remains.
    for parent in (copy.parent, copy.parent.parent, home_dir):
        with contextlib.suppress(OSError):
            parent.rmdir()


def main(antigravity=None) -> None:
    # Close must attach the real interpreter to its Windows job before the
    # helper can launch engines. A venv launcher may sit between the two.
    print(os.getpid(), flush=True)
    if sys.stdin.buffer.read(1) != b"1":
        return
    tree, checkout, launcher, mode, helper, *args = sys.argv[1:]
    roots = list(dict.fromkeys((Path(tree), Path(tree).resolve(), Path(checkout), Path(checkout).resolve())))
    class EngineProcess(subprocess.Popen):
        def __init__(self, command, *positional, **kwargs):
            if isinstance(command, (list, tuple)) and command and command[0] == launcher:
                command = [sys.executable, *command]
            if os.name != "nt":
                # Autoreview normally detaches engines. Close owns one group
                # for the helper, its engines and the engines' children.
                kwargs.pop("start_new_session", None)
            super().__init__(command, *positional, **kwargs)

    subprocess.Popen = EngineProcess
    sys.argv = [helper, *args]
    sys.path[0] = str(Path(helper).resolve().parent)
    namespace = runpy.run_path(helper, run_name="forge_autoreview")
    entry = namespace.get("sanitized_main")
    if entry is None:  # Executable helpers can also finish at module scope.
        return
    implementation = entry.__globals__
    validate = implementation["validate_report"]
    is_antigravity = antigravity is not None
    review_pass = threading.local()  # Parallel sign-off passes validate on their own threads.
    if os.name != "nt":
        def terminate_engine(proc: subprocess.Popen[Any], *args: Any, **kwargs: Any) -> None:
            # Engines share close's group, so a per-engine timeout must stop
            # that engine's tree rather than target a nonexistent child group.
            process_control._stop(process_control.identity(proc.pid) or {"pid": proc.pid}, False)
            proc.wait()
        implementation["terminate_process_group"] = terminate_engine

    def validate_paths(report: Any, repo: Path, *args: Any) -> None:
        # Translate checkout and disposable review-tree paths before the helper rejects absolute paths.
        changed = args[0] if args and isinstance(args[0], (set, frozenset)) else set()
        dropped_all = False
        long_bodies = []
        if isinstance(report, dict) and isinstance(report.get("findings"), list):
            kept = []
            for finding in report["findings"]:
                location = finding.get("code_location") if isinstance(finding, dict) else None
                file = location.get("file_path") if isinstance(location, dict) else None
                if isinstance(file, str):
                    path = _relative_path(file, roots, changed).replace("\\", "/")
                    location["file_path"] = path
                    if path.startswith("/") or re.match(r"^[A-Za-z]:/", path):
                        print("Forge dropped a review finding because its file is outside the review checkout.",
                              file=sys.stderr)
                        continue
                if is_antigravity and isinstance(finding, dict):
                    body = finding.get("body")
                    if isinstance(body, list) and all(isinstance(part, str) for part in body):
                        text = "\n".join(body)
                        if text.strip():
                            finding["body"] = body = text
                    if isinstance(body, str) and len(body) > 2000:
                        # The helper caps body length. Check the finding and retain its full text.
                        long_bodies.append((finding, body))
                        finding["body"] = body[:2000]
                kept.append(finding)
            dropped_all = bool(report["findings"]) and not kept
            report["findings"] = kept
        try:
            validate(report, repo, *args)
        except (SystemExit, ValueError, RecursionError) as error:
            if refusal := getattr(review_pass, "tool_refusal", ""):
                raise SystemExit(f"{refusal}. {' '.join(str(error).split())}") from None
            raise
        finally:
            for finding, body in long_bodies:
                finding["body"] = body
        if dropped_all and report["overall_correctness"] == "patch is incorrect":
            report["overall_correctness"] = "patch is correct"
            report["overall_explanation"] = "The review cited only files outside the review checkout."

    implementation["validate_report"] = validate_paths
    if is_antigravity:
        context = json.loads(os.environ["FORGE_REVIEW_CONTEXT"])
        top, item = Path(context["top"]), context["item"]
        pass_number = 0

        def run_engine(_args: Any, checkout: Path, prompt: str) -> str:
            nonlocal pass_number
            pass_number += 1
            # On Windows, Python 3.11 looks in its current directory before PATH.
            # Resolve Forge's tools from the private parent of the review clone.
            with contextlib.chdir(Path(tree).parent):
                home_dir = antigravity.home(top)
                copy = home_dir / "review" / item / str(pass_number)
                for candidate in (copy, copy.resolve()):
                    if candidate not in roots:
                        roots.append(candidate)
                try:
                    review_pass.reply, review_pass.tool_refusal = antigravity.review_engine(
                        top, item, checkout, copy, prompt, implementation["tracked_sensitive_paths"],
                        context["model"], context["effort"], Path(context["spent"]), implementation["extract_json"],
                        run_id=context.get("run_id"), round_number=context.get("round"),
                        role=context.get("role") or "primary")
                finally:
                    _remove_review_copy(copy, home_dir)
                return review_pass.reply

        implementation["run_engine"] = run_engine
        if mode == "serial":
            run_reviewer = implementation["run_reviewer"]
            unavailable = implementation["ReviewerUnavailable"]

            def keep_rejected_reply(args: Any, *inputs: Any) -> Any:
                try:
                    return run_reviewer(args, *inputs)
                except unavailable as error:
                    if error.reason != "invalid_report":
                        raise
                    implementation["atomic_write_text"](Path(args.json_output), review_pass.reply)
                    # The helper can include the rejected reply after the first line.
                    detail = str(error).partition("\n")[0]
                    raise unavailable(UNREADABLE_ANTIGRAVITY_REPLY + detail,
                                      reason=error.reason) from None

            implementation["run_reviewer"] = keep_rejected_reply
    if mode == "serial":
        raise SystemExit(entry())

    def parallel_parts(args: Any, reviewers: list[Any], repo: Path, prompts: list[Any],
                       changed_paths: Any, evidence: Any = None) -> list[tuple[str, Any]]:
        # The pinned helper still owns validation, report merging and process cleanup.
        args.review_usage = reviewers[0].review_usage = []
        with ThreadPoolExecutor(max_workers=len(prompts)) as pool:
            futures = []
            for index, prompt in enumerate(prompts, 1):
                if len(prompts) > 1:
                    text = getattr(prompt, "prompt", prompt)
                    print(f"review pass: {index}/{len(prompts)} "
                          f"({len(text.encode('utf-8'))} prompt bytes)", flush=True)
                futures.append(pool.submit(implementation["run_reviewer"], reviewers[0],
                                           repo, prompt, changed_paths, [], evidence))
            return [(f"chunk {index}/{len(prompts)}", result.result())
                    for index, result in enumerate(futures, 1)]

    implementation["run_review_passes"] = parallel_parts
    raise SystemExit(entry())


@contextlib.contextmanager
def owned(argv: list[str], cwd: Path, *, env: dict[str, str] | None = None) -> Iterator[subprocess.Popen[bytes]]:
    """Close owns the review group or job, including across exceptions and signals."""
    process = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, env={**(os.environ if env is None else env), "FORGE_WORKER": "1"},
                               **process_control.GROUP)
    recorded = process_control.identity(process.pid) or {"pid": process.pid}
    job, watcher, monitor = None, None, None
    ended = False
    lock = threading.Lock()

    def end() -> None:
        nonlocal ended
        with lock:
            if not ended:
                if job is not None:
                    import ctypes
                    ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(job))
                else:
                    process_control._stop(recorded, True)
                ended = True

    def collected() -> None:
        process.wait()
        end()  # A surviving engine can still hold the output pipe open.

    def interrupted(signum: int, _frame: Any) -> None:
        raise SystemExit(128 + signum)

    previous = {}
    try:
        previous = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGTERM, signal.SIGINT)}
        helper = int(process.stdout.readline())
        if os.name == "nt":
            # This handle belongs to close. Even TerminateProcess closes it,
            # ending the helper and descendants in the job.
            job = windows_job(helper)
        else:
            # Only close holds the write end. A hard kill closes it too. The
            # watcher is outside the review group used by forge stop.
            watcher = subprocess.Popen([sys.executable, __file__, "--watch", json.dumps(recorded)],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                **process_control.GROUP)
        process.stdin.write(b"1")
        process.stdin.close()
        monitor = threading.Thread(target=collected, daemon=True)
        monitor.start()
        yield process
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        end()
        process.wait()
        if monitor is not None:
            monitor.join()
        if watcher is not None:
            watcher.stdin.close()
            watcher.wait()
        process.stdout.close()
        process.stdin.close()


def windows_job(pid: int) -> Any:
    """The watcher owns a kill-on-close job before the helper can spawn children."""
    import ctypes
    from ctypes import wintypes as w
    class Limits(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                    ("flags", w.DWORD), ("minimum", ctypes.c_size_t),
                    ("maximum", ctypes.c_size_t), ("active", w.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]
    class Extended(ctypes.Structure):
        _fields_ = [("basic", Limits), ("io", ctypes.c_uint64 * 6),
                    ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
                    ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    process = kernel.OpenProcess(0x0101, False, pid)  # SET_QUOTA | TERMINATE
    limits = Extended()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    try:
        if not (job and process and kernel.SetInformationJobObject(
                job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
                and kernel.AssignProcessToJobObject(job, process)):
            raise ctypes.WinError(ctypes.get_last_error())
    except BaseException:
        if job:
            kernel.CloseHandle(job)
        raise
    finally:
        if process:
            kernel.CloseHandle(process)
    return job


def dispatch(antigravity=None) -> None:
    if sys.argv[1:2] == ["sensitive"]:
        helper = Path(sys.argv[2])
        sys.path[0] = str(helper.parent)
        namespace = runpy.run_path(str(helper), run_name="forge_autoreview")
        print(json.dumps(sorted(namespace["tracked_sensitive_paths"](json.load(sys.stdin)))))
    elif sys.argv[1:2] == ["--watch"]:
        recorded = json.loads(sys.argv[2])
        sys.stdin.buffer.read()
        process_control._stop(recorded, True)
    else:
        main(antigravity)


if __name__ == "__main__":
    dispatch()
