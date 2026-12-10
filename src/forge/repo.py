"""Shared seams: git, forge.toml, the roadmap, the version pin, refusals and `.factory` state.

Refusal convention: every module declares one REFUSALS table of (problem, next command)
templates and raises its entries with refuse(). The CLI prints the problem, then a
`Next:` line, and exits non-zero.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any, NoReturn

from forge import __version__

# Every Forge command loads this shared runtime; child processes consume the recorded lock.
os.environ["UV_FROZEN"] = "1"
# Where a repo keeps its tests: a test folder anywhere, or a test file next to its code.
TEST_PATHS = [":(glob)**/test*/**", ":(glob)**/*.test.*", ":(glob)**/*.spec.*",
              ":(glob)**/test_*.py", ":(glob)**/*_test.py"]
CACHES = {".venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
WORK_BRANCH_REFS = ("refs/heads/task/", "refs/heads/fix/", "refs/heads/story/", "refs/heads/forge/")

REFUSALS = {
    "land_fetch_failed": ("git fetch failed: {problem}", "{land_command}"),
    "tool_missing": ("forge.toml's tools is {tool}, so this runs on {name}, which isn't installed. Forge won't use the other tool instead.", "forge doctor --fix"),
    "no_repo": ("This folder is not inside a git repository.", "cd <your repo>"),
    "missing_tool": ("{tool} is not installed or not on PATH.", "forge doctor"),
    "no_session": ("Forge runs this repo's work inside a Claude Code or Codex session, and none is "
                   "open here, so nothing ran.",
                   "open one in this repo and run forge {command} {item} there"),
    "no_github": ("GitHub did not answer. Rerun the command.", ""),
    "no_config": ("This repo has no forge.toml.", "forge init"),
    "bad_config": ("forge.toml is not usable: {problem}.", "forge doctor"),
    "added_work_min_gain": ("forge.toml is not usable: added_work_min_gain must be 3, 4 or 5.", "forge doctor"),
    "models": ("forge.toml's [models] table is not usable: {problem}.",
               "ask your agent to fix forge.toml's [models] table"),
    "bad_local": ("forge.local.toml is not usable: {problem}.", "ask your agent to fix forge.local.toml"),
    "local_key": ("forge.local.toml can't set {key}: it holds only tools, workers, reviews and [models] tables, "
                  "so settings the team shares stay in forge.toml.",
                  "move {key} to forge.toml in a fix, or take it out of forge.local.toml"),
    "pin": (
        "Forge {installed} is installed, but this repo pins {pinned}.",
        "uv tool install symphony-forge=={package_version}",
    ),
    "pin_elsewhere": ("{item} is checked out in {folder}, which pins Forge {installed}; "
                      "this folder pins {pinned}.", "cd {folder}, then forge {words} {item}"),
    "bad_roadmap": ("plans/roadmap.json is not usable: {problem}.", "git checkout -- plans/roadmap.json"),
    "bad_item": ("{item!r} is not a story key, a KEY/TASK task or a fix name.", "forge next"),
    "bad_state": ("{path} is not usable: {problem}.", "git checkout -- {path}"),
    "default_branch": (
        "Forge changes nothing on {branch}; work happens on a story, task or fix branch.",
        'forge fix start "<why>" --done "<done when>"',
    ),
}


class Refused(Exception):
    """A refusal: the problem in one sentence, then the next command, unless the sentence ends
    with it."""

    def __init__(self, problem: str, next_step: str, code: int = 1,
                 entry: tuple[str, str] | None = None):  # the REFUSALS entry refuse() raised
        super().__init__(f"{problem}\nNext: {next_step}" if next_step else problem)
        self.code, self.entry = code, entry


def refuse(entry: tuple[str, str], code: int = 1, **values: Any) -> NoReturn:
    """Raise one entry of a module's REFUSALS table, filled in with values."""
    problem, next_step = entry
    def fill(text: str) -> str:
        # Findings and engine errors are literal text, not format templates.
        return re.sub(r"(?<!\{)\{(\w+)(![rsa])?(:[^{}]*)?\}(?!\})",
                      lambda m: m[0].format(**values) if m[1] in values else m[0], text)
    raise Refused(fill(problem), fill(next_step), code, entry)


def __getattr__(name: str) -> Any:
    # Keep the repo entry points without loading history or run logging in Git hooks.
    if name in ("blob_hash", "commit_log"):
        from forge import git_objects
        return getattr(git_objects, name)
    if name in ("work_log", "record_timing", "record_event", "record_progress", "record_run"):
        from forge import event_log
        return getattr(event_log, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# --- git -------------------------------------------------------------------------------


_command_cache: dict[tuple, Any] | None = None
_blob_lock = RLock()
_land_command: ContextVar[str] = ContextVar("land_command", default="")


@contextmanager
def land_fetch_recovery(command: str):
    token = _land_command.set(command)
    try:
        yield
    finally:
        _land_command.reset(token)


@contextmanager
def command_cache(*, snapshot: bool = False):
    """Repository facts and worker history live only for this command, never the next one."""
    global _command_cache
    previous = _command_cache
    if snapshot and previous is not None:
        nested = ("read snapshot",) in previous
        previous.setdefault(("read snapshot",), {})
        try:
            yield
        finally:
            if not nested:
                previous.pop(("read snapshot",), None)
        return
    try:
        with ExitStack() as resources:
            _command_cache = {("resources",): resources}
            if snapshot:
                _command_cache[("read snapshot",)] = {}
            yield
    finally:
        _command_cache = previous


def _common_path(cwd: str | os.PathLike[str] | None) -> Path:
    """Identify linked worktrees without another git process."""
    top = Path(cwd or Path.cwd()).absolute()
    key = ("common path", top)
    if _command_cache is not None and key in _command_cache:
        return _command_cache[key]
    top = top.resolve()
    for folder in (top, *top.parents):
        dot = folder / ".git"
        if dot.is_file():
            dot = (folder / dot.read_text(encoding="utf-8").strip().removeprefix("gitdir: ")).resolve()
        if dot.is_dir():
            common = dot / "commondir"
            found = (dot / common.read_text(encoding="utf-8").strip()).resolve() if common.is_file() else dot.resolve()
            if _command_cache is not None:
                _command_cache[key] = found
            return found
    return top


def command_fact(kind: Any, cwd: str | os.PathLike[str] | None, read):
    key = (kind, _common_path(cwd))
    if _command_cache is None:
        return read()
    if key not in _command_cache:
        _command_cache[key] = read()
    return _command_cache[key]


def read_blob(top: Path, name: str) -> str | None:
    """A blob's text or None; only object IDs can reuse text after a ref moves."""
    def read() -> str | None:
        if ":" in name and not re.fullmatch(r"[\w./-]+(?:[~^]\d*)*", name.partition(":")[0]):
            done = run("git", "show", name, cwd=top)
        elif _command_cache is not None and "\n" not in name and "\r" not in name:
            return blob_texts(top, [name]).get(name)
        else:
            done = run("git", "cat-file", "blob", name, cwd=top)
        return done.stdout if done.returncode == 0 else None
    return command_fact(("read blob", name), top, read) if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", name) else read()


def blob_texts(top: Path, specs: list[str]) -> dict[str, str]:
    return {spec: data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
            for spec, data in blob_bytes(top, specs).items()}


def blob_bytes(top: Path, specs: list[str]) -> dict[str, bytes]:
    """Share one byte-framed Git reader across this command's file and history reads."""
    if not specs:
        return {}
    if _command_cache is None:
        with command_cache():
            return blob_bytes(top, specs)

    def start():
        process = _command_cache[("resources",)].enter_context(subprocess.Popen(
            [shutil.which("git") or "git", "cat-file", "--batch"], cwd=top,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE))
        _command_cache[("resources",)].callback(process.communicate)
        return process

    texts = {}
    with _blob_lock:
        process = command_fact("blob reader", top, start)
        assert process.stdin is not None and process.stdout is not None and process.stderr is not None
        for spec in dict.fromkeys(specs):
            if "\n" in spec or "\r" in spec:
                continue  # These paths use the original Git command, outside the line protocol.
            request = spec
            if re.match(r"HEAD(?:[:~^]|$)", spec):
                # HEAD belongs to a checkout, while this process serves all linked worktrees.
                dot = root(top) / ".git"
                if dot.is_file():
                    gitdir = (dot.parent / dot.read_text(encoding="utf-8").strip().removeprefix("gitdir: ")).resolve()
                    prefix = f"worktrees/{gitdir.name}"
                else:
                    prefix = "main-worktree"
                request = prefix + "/" + spec
            process.stdin.write((request + "\n").encode("utf-8"))
            process.stdin.flush()
            header = process.stdout.readline()
            if header.endswith((b" missing\n", b" ambiguous\n")):
                continue
            if not header:
                process.wait()
                raise subprocess.CalledProcessError(process.returncode or 1, process.args,
                                                    stderr=process.stderr.read().decode("utf-8", errors="replace"))
            _, kind, size = header.split()
            data = process.stdout.read(int(size))
            process.stdout.read(1)
            if kind == b"blob":
                texts[spec] = data
    return texts


def run(*args: str, cwd: str | os.PathLike[str] | None = None,
        input: str | None = None, env: dict[str, str] | None = None,
        timeout: float | None = None, retry_github: bool = True) -> subprocess.CompletedProcess[str]:
    """Run a program without a shell. It is looked up on PATH, so .cmd shims work on Windows."""
    exe = shutil.which(args[0])
    if exe is None:
        refuse(REFUSALS["missing_tool"], tool=args[0])
    if _command_cache is not None and env is None and input is None:
        spec = (args[2] if len(args) == 3 and args[:2] == ("git", "show")
                and ":" in args[2] and not args[2].startswith("-")
                and re.fullmatch(r"[\w./-]+(?:[~^]\d*)*", args[2].split(":", 1)[0])
                else args[3] if len(args) == 4 and args[:3] == ("git", "cat-file", "blob") else None)
        if spec is not None:
            text = blob_texts(Path(cwd or Path.cwd()), [spec]).get(spec)
            if text is not None:
                return subprocess.CompletedProcess([exe, *args[1:]], 0, text, "")
            # Keep Git's exact diagnostics for a missing object, non-blob, or unusual path.
    # An empty stdin, never the terminal: a prompt would hang instead of failing.
    # Bytes, not text mode: Windows text-mode stdin turns each "\n" into "\r\n", which pushes a
    # bounded pull request body past GitHub's limit and changes messages and hashes.
    def execute():
        snapshots = (_command_cache.get(("read snapshot",)) if _command_cache is not None
                     and env is None and input is None else None)
        # Board/next read one snapshot. Normal commands still resolve mutable refs
        # on every read, and a fetch below invalidates the snapshot's Git answers.
        key = (args, Path(cwd or Path.cwd()).absolute())
        reading = args[0] == "git" and args[1] in ("merge-base", "rev-parse", "ls-tree", "log", "diff")
        if reading and snapshots is not None and key in snapshots:
            return snapshots[key]
        try:
            done = subprocess.run([exe, *args[1:]], cwd=cwd, input=(input or "").encode("utf-8"),
                                  capture_output=True, timeout=timeout,
                                  # Git hooks need the caller's worker identity.
                                  env=(os.environ if env is None else env) if args[0] == "git"
                                  else {**(os.environ if env is None else env), "FORGE_WORKER": "1"})
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess([exe, *args[1:]], 1, "",
                                               f"{args[0]} did not answer within {timeout:g} seconds.\n")
        # Text mode's universal newlines, the same on every OS.
        done.stdout, done.stderr = (data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
                                    for data in (done.stdout, done.stderr))
        if reading and snapshots is not None:
            snapshots[key] = done
        elif snapshots is not None and args[:2] == ("git", "fetch"):
            snapshots.clear()
        return done
    if args == ("git", "rev-parse", "--path-format=absolute", "--git-common-dir"):
        return command_fact("common directory", cwd, execute)
    if args == ("git", "worktree", "list", "--porcelain", "-z") and env is None and input is None:
        return command_fact("worktree listing", cwd, execute)
    if args == ("git", "rev-parse", "--show-toplevel") and env is None and _command_cache is not None:
        # A linked worktree has its own root, even though command_fact shares its git directory.
        key = ("checkout root", Path(cwd or Path.cwd()).absolute())
        if key not in _command_cache:
            done = execute()
            if done.returncode == 0:
                _command_cache[key] = done
            return done
        return _command_cache[key]
    if env is None and input is None and _immutable_git_read(args):
        snapshots = command_fact(("git snapshots", Path(cwd or Path.cwd()).resolve()), cwd, dict)
        if args not in snapshots:
            done = execute()
            # Missing objects can arrive in a later fetch; a negative ancestry answer is a fact.
            if done.returncode == 0 or ("--is-ancestor" in args and done.returncode == 1):
                snapshots[args] = done
            return done
        return snapshots[args]
    if args[0] == "gh":
        from forge import github
        done = (github.request(args, lambda: github.run(args, execute, cwd))
                if retry_github else github.run(args, execute, cwd))
    elif args[0] == "git" and args[1] in ("fetch", "ls-remote"):
        for pause in (2, 4, 8, None):
            done = execute()
            if (done.returncode and args[1] == "fetch" and (land_command := _land_command.get())
                    and "cannot lock ref 'refs/remotes/" in done.stderr):
                time.sleep(1)
                done = execute()
                if done.returncode:
                    refuse(REFUSALS["land_fetch_failed"], land_command=land_command,
                           problem=(done.stderr or done.stdout or f"exit code {done.returncode}").strip())
                break
            if pause is None or not done.returncode or not any(
                    marker in done.stderr for marker in NETWORK):
                break
            time.sleep(pause)
    else:
        done = execute()
    if args[:3] == ("gh", "pr", "merge") and not done.returncode:
        # Merges must show at once; other pull request changes wait for the minute cache.
        (forge_dir(cwd) / "prs-cache.json").unlink(missing_ok=True)
    if _command_cache is not None and done.returncode == 0 and args[:2] == ("git", "fetch"):
        if args[-1] == "origin" and run("git", "config", "--get-all", "remote.origin.fetch", cwd=cwd).stdout.strip() == (
                "+refs/heads/*:refs/remotes/origin/*"):
            command_fact("fetched origin", cwd, dict)["all"] = True
        key = ("landed ref", _common_path(cwd))
        if key in _command_cache and not _command_cache[key].startswith("origin/"):
            del _command_cache[key]  # A first fetch can create the previously absent remote ref.
    if _command_cache is not None and done.returncode == 0 and args[:3] == ("git", "remote", "set-head"):
        for kind in ("default branch", "landed ref"):
            _command_cache.pop((kind, _common_path(cwd)), None)
    if (_command_cache is not None and done.returncode == 0 and args[0] == "git"
            and (args[1] in ("switch", "checkout", "worktree", "branch"))):
        _command_cache.pop(("worktrees", _common_path(cwd)), None)  # a checkout's branch or folder changed
        _command_cache.pop(("worktree listing", _common_path(cwd)), None)
    if (_command_cache is not None and done.returncode == 0 and args[0] == "git"
            and args[1] in ("fetch", "merge", "switch", "checkout")):
        common = _common_path(cwd)
        for key in list(_command_cache):
            if isinstance(key[0], tuple) and key[0][0] == "commits" and key[1] == common:
                del _command_cache[key]
    return done


def _immutable_git_read(args: tuple[str, ...]) -> bool:
    """Only explicit object IDs: never a ref name, index or working-tree comparison."""
    words = list(args[1:]) if args[:1] == ("git",) else []
    if words[:1] == ["--literal-pathspecs"]:
        words.pop(0)
    if not words or words[0] not in ("merge-base", "diff", "ls-tree"):
        return False
    command, *words = words
    words = words[:words.index("--")] if "--" in words else words
    flags = {"merge-base": {"--is-ancestor", "--all"},
             "ls-tree": {"-r", "-z", "--name-only", "--full-tree"},
             "diff": {"--name-only", "--no-renames", "-z", "--raw", "--no-abbrev",
                      "--no-ext-diff", "--no-color", "--numstat", "--summary",
                      "--ignore-cr-at-eol", "-U0", "-M"}}
    if any(word.startswith("-") and word not in flags[command] for word in words):
        return False
    refs = [word for word in words if not word.startswith("-")]
    count = 1 if command == "ls-tree" else 2
    return len(refs) == count and all(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", ref) for ref in refs)


def resolve_commit(top: Path, ref: str) -> str:
    """Resolve names on every ask; callers can reuse the resulting immutable commit ID."""
    return ref if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", ref) else git(
        "rev-parse", "--verify", f"{ref}~0", cwd=top)


# Short network outages, as git and gh print them; the queue (land.py) starts a change again on them too.
NETWORK = ("Could not resolve host", "i/o timeout", "Connection timed out", "Connection reset",
           "Failed to connect to", "error connecting to")


def quote(argument: object) -> str:
    """One path or argument quoted for the user's shell, so a printed command runs as shown."""
    text = str(argument)
    if re.fullmatch(r"[a-zA-Z0-9_@%+=:,./-]+", text):  # shlex.quote's safe set
        return text
    return '"' + text.replace('"', '""') + '"' if os.name == "nt" else shlex.quote(text)


def git(*args: str, cwd: str | os.PathLike[str] | None = None,
        env: dict[str, str] | None = None) -> str:
    """Run git and return its trimmed output. A failure raises CalledProcessError."""
    done = run("git", *args, cwd=cwd, env=env)
    if done.returncode:
        raise subprocess.CalledProcessError(done.returncode, ["git", *args], done.stdout, done.stderr)
    return done.stdout.strip()


def generated_files(top: Path, paths: list[str], head: str = "") -> set[str]:
    """Read generated marks from the staged index, or a committed head without checking it out."""
    if not paths:
        return set()
    with tempfile.TemporaryDirectory() as folder:
        env, cached = None, ("--cached",)
        if head:
            # Git 2.39 has no check-attr --source. Give its parser only the attributes,
            # with an empty index so missing attributes cannot fall back to this checkout.
            attributes = {(parent / ".gitattributes").as_posix()
                          for path in paths for parent in Path(path).parents}
            for spec, data in blob_bytes(top, [f"{head}:{path}" for path in attributes]).items():
                target = Path(folder) / spec.partition(":")[2]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            dot = top / ".git"
            gitdir = (top / dot.read_text(encoding="utf-8").strip().removeprefix("gitdir: ")
                      if dot.is_file() else dot).resolve()
            env = {**os.environ, "GIT_DIR": str(gitdir), "GIT_WORK_TREE": folder,
                   "GIT_INDEX_FILE": str(Path(folder) / "index")}
            cached = ()
        attrs = run("git", "check-attr", *cached, "--stdin", "-z", "linguist-generated",
                    cwd=top, env=env, input="\0".join(paths))
    attrs.check_returncode()
    values = attrs.stdout.split("\0")
    return {path for path, value in zip(values[::3], values[2::3]) if value in ("set", "true")}


def root(cwd: str | os.PathLike[str] | None = None) -> Path:
    """The top of the current checkout (a worktree's own folder inside a worktree)."""
    done = run("git", "rev-parse", "--show-toplevel", cwd=cwd)
    if done.returncode:
        refuse(REFUSALS["no_repo"])
    return Path(done.stdout.strip())


def current_branch(cwd: str | os.PathLike[str] | None = None) -> str:
    """The item branch in a remote worktree, the checked-out branch otherwise."""
    branch = git("branch", "--show-current", cwd=cwd)
    if os.environ.get("FORGE_BOX_GUEST") == "1" and branch.startswith("forge-round/"):
        return branch.split("/", 2)[-1]
    return branch


def replayed_tags(branch: str) -> str:
    """The refspec for the pre-replay heads that earlier reviews of `branch` cite."""
    return f"+refs/tags/forge-replayed/{branch}/*:refs/tags/forge-replayed/{branch}/*"


def default_branch(cwd: str | os.PathLike[str] | None = None) -> str:
    # ponytail: origin/HEAD, else "main". A remote-less repo on another name needs origin/HEAD set.
    done = command_fact("default branch", cwd, lambda: run(
        "git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD", cwd=cwd))
    return done.stdout.strip().removeprefix("origin/") if done.returncode == 0 else "main"


def forge_dir(cwd: str | os.PathLike[str] | None = None) -> Path:
    """`.git/forge/`, shared by every worktree, for logs and the board. Never committed."""
    common = git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=cwd)
    path = Path(common) / "forge"
    path.mkdir(exist_ok=True)
    return path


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


def claude_output(top: Path, item: str, ran: dict[str, Any], event: dict[str, Any]) -> str:
    """Read the same tool actions and result diagnostics for Claude workers and readers, and keep
    the model, effort, session and token use for the run's end."""
    from forge.event_log import record_progress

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
    if event.get("type") == "result":
        ran.update(chat=event.get("session_id"), **claude_tokens(event.get("usage") or {}))
    content = (event.get("message") or {}).get("content", [])
    for tool in content:
        if isinstance(tool, dict) and tool.get("type") == "tool_use":
            record_progress(top, item, run_id,
                            step=worker_step(tool.get("name", "tool"), tool.get("input") or {}))
    if event.get("type") == "result":
        return str(event.get("result") or "\n".join(
            [str(event.get("subtype", "")), *event.get("errors", [])])) + "\n"
    return "".join(c.get("text", "") + "\n" for c in content
                   if isinstance(c, dict) and c.get("type") == "text")


def claude_tokens(usage: dict[str, Any]) -> dict[str, Any]:
    """Claude's token use in Codex's terms: input counts cached input too; Claude has no
    reasoning count."""
    if not isinstance(usage.get("input_tokens"), int):
        return {}
    return {"input_tokens": sum(usage.get(key) or 0 for key in (
                "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")),
            "cached_input_tokens": usage.get("cache_read_input_tokens") or 0,
            "output_tokens": usage.get("output_tokens"), "reasoning_output_tokens": None}


# --- forge.toml, the pin and the roadmap -----------------------------------------------

# ponytail: stop_default only loads settings from earlier releases; it no longer chooses a stop action.
KEYS = {"version": str, "repo": str, "stage": str, "workers": str, "reviews": str, "tools": str, "test": str, "fast_test": str,
        "review_backup": str, "signoff": str, "sample_data": bool, "runner": str, "test_runner": str, "codex_fast": str, "stop_default": str,
        "merge": str, "stack": str, "auto_more_round": bool, "test_place": str, "checks": list, "interfaces": list,
        "always_test": list, "groups": int, "models": dict, "full_suite_workflow": str, "test_select": str, "release_branch": str,
        "added_work_min_gain": int, "always_block": list, "cold_read_rounds": int, "task_review_rounds": int, "boxes": str, "runners": str, "aws_account": str, "aws_spend_stop": int}
# A client repo without a stage counts as live: prototype rules never reach an app by default.
DEFAULTS = {"repo": "client", "stage": "live", "workers": "codex", "tools": "both", "test": "", "fast_test": "",
            "signoff": "", "runner": "ubuntu-24.04", "test_runner": "", "codex_fast": "off",
            "stop_default": "narrow", "merge": "human", "stack": "on", "checks": [], "interfaces": [], "always_test": [],
            "models": {}, "cold_read_rounds": 2, "task_review_rounds": 2, "auto_more_round": False, "boxes": "off", "runners": "off", "aws_account": ""}
# ponytail: retain stop_default's old values so existing forge.toml files still load.
FAMILIES = ("codex", "claude", "antigravity")
CHOICES = {"repo": ("client", "forge-source"), "stage": ("live", "prototype"),
           "workers": (*FAMILIES, "split"), "reviews": FAMILIES, "review_backup": FAMILIES,
           "tools": ("both", "claude", "codex"), "merge": ("agent", "human"),
           "codex_fast": ("needed", "off", "always"), "stop_default": ("narrow", "off"), "stack": ("on", "off"),
           "test_place": ("ci", "local"), "test_select": ("related", "small")}
# signoff pins the client's sign-off record: a decision directly under docs/decisions whose slug
# ends in client-signoff, as `forge decision new` names it and the old Forge accepted it.
SIGNOFF = re.compile(r"docs/decisions/[0-9]{4,}-[a-z0-9-]*client-signoff\.md")
# A release, and nothing else: sync writes the pin into the hooks' shell launcher.
VERSION = re.compile(r"v?[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z.]+)?")
# The kinds of work in forge.toml's [models] table. Each has a model and an effort (a review's
# effort is optional); build, fix, lite and explore may add their subagents' model and effort,
# as a pair.
# The cold read and design work have one entry per family.
KINDS = ("build", "fix", "lite", "explore", "grill", "design", "review", "light_review", "ask")
SUBAGENTS = ("subagents", "subagent_effort")
# A worker's models when forge.toml has no entry for its family, so Forge always names them.
WORKER_DEFAULTS = {"claude": {"model": "claude-sonnet-5-5", "effort": "low"},
                   "codex": {"model": "gpt-6.2-sol", "effort": "low"},
                   "antigravity": {"model": "default", "effort": "low"}}
DESIGN_DEFAULTS = {"claude": {"model": "claude-sonnet-5-5", "effort": "xhigh"},
                   "codex": {"model": "gpt-6.2-sol", "effort": "high"},
                   "antigravity": {"model": "default", "effort": "high"}}
EXPLORE_DEFAULTS = {"claude": {"model": "claude-haiku-5-5", "effort": "high"},
                    "codex": {"model": "gpt-6.1-terra", "effort": "medium"},
                    "antigravity": {"model": "gemini-4-neon", "effort": "low"}}
CLAUDE_GRILL_DEFAULT = {"model": "claude-sonnet-5-5", "effort": "high"}
SUBAGENT_DEFAULT = {"model": "claude-haiku-5-5", "effort": "high"}


def config(top: Path | None = None) -> dict[str, Any]:
    """Read and check forge.toml at the top of the checkout; missing keys get their defaults."""
    path = (top or root()) / "forge.toml"
    if not path.is_file():
        refuse(REFUSALS["no_config"])
    try:
        return _sample_settings(path.parent, _config_text(path.read_text(encoding="utf-8"), path.parent))
    except UnicodeDecodeError as exc:
        refuse(REFUSALS["bad_config"], problem=exc)


def test_place(cfg: dict[str, Any]) -> str:
    """Use CI by default only when a required check can run app tests."""
    return cfg.get("test_place", "ci" if any(
        check != "forge-pr-check" for check in cfg.get("checks", [])) else "local")


def sample_data(top: Path, cfg: dict[str, Any] | None = None, ref: str | None = None) -> bool:
    """Only the current setting enables sample mode in a client prototype."""
    if cfg is None:
        text = read_blob(top, f"{ref}:forge.toml") if ref else (top / "forge.toml").read_text("utf-8")
        if text is None:
            return False
        # A past release can have settings that this release no longer accepts.
        cfg = {**DEFAULTS, **tomllib.loads(text)} if ref else _config_text(text)
    if cfg.get("repo") != "client" or cfg.get("stage") != "prototype":
        return False
    return cfg.get("sample_data") is True


def _sample_settings(top: Path, cfg: dict[str, Any], ref: str | None = None) -> dict[str, Any]:
    """Leave files and branch protection intact while sample prototypes use browser proof."""
    return ({**cfg, "test": "", "fast_test": "", "checks": [], "test_place": "local"}
            if sample_data(top, cfg, ref) else cfg)


def pytest_split(top: Path, command: str) -> bool:
    """Only direct pytest commands in repos listing pytest-split can split automatically."""
    # ponytail: wrappers such as `make pytest` keep their own command semantics.
    direct = r"(?:(?:uv|poetry|pipenv) run(?: -\S+| [\d.]+)* |python3? -m )?pytest\b"
    return bool(re.match(direct, command) and not re.search(r"[;&|]", command)
                and any(path.is_file() and "pytest-split" in path.read_text(encoding="utf-8")
                        for path in [top / "pyproject.toml", *top.glob("requirements*.txt")]))


def grouped(top: Path, command: str) -> str:
    """Fill the CI group's numbers; local runs default to group 1 of 1."""
    if (int(os.environ.get("FORGE_GROUPS", "1")) > 1 and "{group}" not in command
            and pytest_split(top, command)):
        command += " --splits {groups} --group {group} --splitting-algorithm least_duration"
    return command.replace("{group}", os.environ.get("FORGE_GROUP", "1")).replace(
        "{groups}", os.environ.get("FORGE_GROUPS", "1"))


LOCAL = "forge.local.toml"


def _with_local(cfg: dict[str, Any], top: Path) -> dict[str, Any]:
    """forge.toml's settings with this clone's forge.local.toml laid over them. The file sits in the
    main checkout, so every worktree of the clone shares it, and sets only tools, workers, reviews and
    [models] kinds. "local" holds what it set; "shared" is forge.toml alone, for committed files."""
    path = _common_path(top).parent / LOCAL
    if not path.is_file():
        return cfg
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        refuse(REFUSALS["bad_local"], problem=exc)
    for key in data:
        if key not in ("tools", "workers", "reviews", "models"):
            refuse(REFUSALS["local_key"], key=key)
    problem = (_config_problem({"version": cfg["version"], **{k: v for k, v in data.items() if k != "models"}})
               or _models_problem(data.get("models", {})))
    if problem:
        refuse(REFUSALS["bad_local"], problem=problem)
    return {**cfg, **data, "models": {**cfg["models"], **data.get("models", {})}, "local": data, "shared": cfg}


def default_config(top: Path, at: str | None = None) -> dict[str, Any]:
    """Fetch, then read the default branch's config; `at` (a fetched ref) makes no network call."""
    default = default_branch(top)
    if not at and not command_fact("fetched origin", top, dict).get("all"):
        command_fact(("fetch default", default), top, lambda: git("fetch", "-q", "origin", default, cwd=top))
    ref = at or f"origin/{default}"
    found = run("git", "show", f"{ref}:forge.toml", cwd=top)
    if found.returncode:
        refuse(REFUSALS["no_config"])
    return _sample_settings(top, _config_text(found.stdout), ref)


def review_settings(top: Path) -> dict[str, Any]:
    """Review settings from the same landed branch as the repository's review rules."""
    from forge import story

    text = story.show(top, story.landed_ref(top), "forge.toml")
    return _config_text(text) if text is not None else {}


def merge_setting(top: Path) -> str:
    """Use agent merges for client prototypes until the fetched default branch signs off."""
    cfg = default_config(top)
    return "agent" if is_prototype(top, cfg, (f"origin/{default_branch(top)}",)) else cfg["merge"]


def is_prototype(top: Path, cfg: dict[str, Any] | None = None, refs: tuple[str, ...] = ()) -> bool:
    """Prototype rules apply only to a client repo whose stage is prototype and whose sign-off
    record isn't accepted: exactly the record forge.toml's signoff pins, or, with none pinned, a
    decision whose slug ends in client-signoff. The record is looked for in these refs, or with none
    given, in this checkout and on the default branch."""
    cfg = cfg if cfg is not None else config(top)
    if cfg["repo"] != "client" or cfg["stage"] != "prototype":
        return False
    from forge import story

    return not any(re.search(r"^status:\s*[\"']?accepted\b", text.split("---")[1], re.M)
                   for _, text in _signoff_texts(top, cfg, refs or ("", story.landed_ref(top))) if text.startswith("---"))


def _signoff_texts(top: Path, cfg: dict[str, Any], refs: tuple[str, ...]):
    """Read the pinned sign-off, or matching decisions, from the requested trees or checkout."""
    for ref in refs:
        names = (git("ls-tree", "-r", "--name-only", ref, "--", "docs/decisions", cwd=top).splitlines()
                 if ref else [path.relative_to(top).as_posix() for path in top.glob("docs/decisions/*.md")])
        for name in names:
            if name == cfg["signoff"] or not cfg["signoff"] and name.endswith("client-signoff.md"):
                yield name, (read_blob(top, f"{ref}:{name}") or "" if ref
                             else (top / name).read_text(encoding="utf-8"))


def _config_text(text: str, top: Path | None = None) -> dict[str, Any]:
    """forge.toml's text, checked; given its checkout, with that clone's forge.local.toml over it."""
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        refuse(REFUSALS["bad_config"], problem=exc)
    if "added_work_min_gain" in data and (type(data["added_work_min_gain"]) is not int
                                         or data["added_work_min_gain"] not in (3, 4, 5)):
        refuse(REFUSALS["added_work_min_gain"])
    problem = _config_problem(data)
    if problem:
        refuse(REFUSALS["bad_config"], problem=problem)
    problem = _models_problem(data.get("models", {}))
    if problem:
        refuse(REFUSALS["models"], problem=problem)
    config = {**DEFAULTS, **data}
    config["test_place"] = test_place(config)
    return _with_local(config, top) if top else config


def ready_path(item: str, top: Path) -> Path:
    """An item's uncommitted ready receipt in the shared git directory."""
    state_path(item)  # Validate before using the item in a path.
    return forge_dir(top) / "ready" / f"{item}.json"


def models(cfg: dict[str, Any], kind: str, family: str) -> dict[str, str]:
    """One kind's entry for a family from forge.toml's [models] table: its own entry or a single
    entry for that family. Explore and Claude plan reads have their own defaults."""
    chosen = cfg.get("models", {}).get(kind) or {}
    fallback = EXPLORE_DEFAULTS[family] if kind == "explore" else {}
    if "model" not in chosen:
        return chosen.get(family) or (CLAUDE_GRILL_DEFAULT
                                     if kind == "grill" and family == "claude" else fallback)
    model = chosen["model"]
    owner = "codex" if model.startswith("gpt") else "antigravity" if model.startswith("gemini") else "claude"
    return chosen if owner == family else fallback


def user_facing(cfg: dict[str, Any], row: dict[str, str]) -> bool:
    """A User-facing row is design work in clients, with one tool, or when workers use Claude."""
    return (cfg["repo"] == "client" or cfg["tools"] != "both"
            or cfg["workers"] in ("split", "claude")) and row.get("User-facing", "").lower() in ("yes", "true")


def worker_models(cfg: dict[str, Any], kind: str, family: str) -> dict[str, str]:
    """A worker's models for this kind: forge.toml's entry for the family, else Forge's default."""
    return models(cfg, kind, family) or WORKER_DEFAULTS[family]


def subagent_budget(cfg: dict[str, Any], kind: str) -> dict[str, str]:
    """A Claude worker kind's helper pair, or the default when that kind has no pair."""
    entry = models(cfg, kind, "claude")
    return ({"model": entry["subagents"], "effort": entry["subagent_effort"]}
            if "subagents" in entry else SUBAGENT_DEFAULT)


def worker(cfg: dict[str, Any], kind: str, design: bool,
           tool: str | None = None) -> tuple[str, dict[str, str], str]:
    """One tool overrides workers; both keeps workers' tool or split's design routing, unless the
    owner chose a tool for this item. Design work uses the family's design model. forge work and
    forge next both ask this."""
    family = tool or worker_family(cfg, design)
    chosen = design_models(cfg, family) if design else worker_models(cfg, kind, family)
    why = ("the owner chose it for this item" if tool else f"tools = {family}"
           + (", with the design model as it is user-facing" if design else "")
           if cfg["tools"] != "both" and family != "antigravity" else
           ("it is user-facing" if design else "it isn't user-facing") + " (workers = split)"
           if cfg["workers"] == "split" else f"workers = {family}"
           + (", with the design model as it is user-facing" if design else ""))
    return family, chosen, why + (f"; {sources}" if (sources := setting_sources(cfg, kind, design, family)) else "")


def worker_family(cfg: dict[str, Any], design: bool) -> str:
    """Which tool runs work: one tool overrides workers; split sends design work to Claude."""
    if cfg["workers"] == "antigravity":
        return "antigravity"
    return (cfg["tools"] if cfg["tools"] != "both" else
            cfg["workers"] if cfg["workers"] != "split" else "claude" if design else "codex")


def setting_sources(cfg: dict[str, Any], kind: str, design: bool, family: str | None = None) -> str:
    """With a forge.local.toml, which file set tools, workers and this work's models, such as
    "forge.local.toml: tools = both; forge.toml: workers = codex, models.build"; else ""."""
    local = cfg.get("local")
    if local is None:
        return ""  # ponytail: no local file means forge.toml set them all, so output stays as it was
    kind = "design" if design else kind
    files: dict[str, list[str]] = {LOCAL: [], "forge.toml": [], "built-in default": []}
    for key in ("tools", "workers"):
        files[LOCAL if key in local else "forge.toml"].append(f"{key} = {cfg[key]}")
    files[model_source(cfg, kind, family or worker_family(cfg, design))].append(f"models.{kind}")
    return "; ".join(f"{name}: {', '.join(keys)}" for name, keys in files.items() if keys)


def model_source(cfg: dict[str, Any], kind: str, family: str) -> str:
    """Where a worker's models for this kind come from. A local [models.<kind>] replaces the whole
    kind, so without an entry for this worker Forge's built-in default applies, as forge work does."""
    entry = models(cfg, kind, family)
    if not entry or (kind == "explore" and entry is EXPLORE_DEFAULTS[family]):
        return "built-in default"
    return LOCAL if kind in cfg.get("local", {}).get("models", {}) else "forge.toml"


def coordinator() -> str | None:
    """The coordinating app, if one can be identified."""
    from forge.agychat import coordinator_app

    return coordinator_app()


def route(cfg: dict[str, Any], tool: str, *, command: str, item: str) -> str:
    """A round runs natively in its coordinating app, otherwise through the tool's kit."""
    if os.environ.get("FORGE_RUNNER") == "1":
        return "kit"
    here = coordinator()
    if cfg["tools"] != "both" and here is None:
        refuse(REFUSALS["no_session"], command=command, item=item)
    return "native" if tool == here and here != "antigravity" else "kit"


def design_models(cfg: dict[str, Any], family: str) -> dict[str, str]:
    """The design model for a family, including the default in older repos."""
    return cfg.get("models", {}).get("design", {}).get(family, DESIGN_DEFAULTS[family])


def _models_problem(table: Any) -> str:
    if not isinstance(table, dict):
        return "models must be a table"
    for kind, chosen in table.items():
        if kind not in KINDS:
            return f"{kind} is not a kind of work; the kinds are {', '.join(KINDS[:-1])} and {KINDS[-1]}"
        if not isinstance(chosen, dict):
            return f"models.{kind} must be a table"
        per_family = kind in ("grill", "design") or any(family in chosen for family in FAMILIES)
        wrong = [key for key in chosen if key not in FAMILIES] if per_family else []
        if wrong:
            return (f"models.{kind} has one entry per family, codex, claude and antigravity, "
                    f"so it can't set {wrong[0]}")
        entries = ({f"{kind}.{family}": entry for family, entry in chosen.items()}
                   if per_family else {kind: chosen})
        for name, entry in entries.items():
            if not isinstance(entry, dict):
                return f"models.{name} must be a table"
            for key, value in entry.items():
                helpers = SUBAGENTS if kind in ("build", "fix", "lite", "explore") and not name.endswith(".antigravity") else ()
                if key not in ("model", "effort", *helpers):
                    return f"models.{name} can't set {key}"
                if not isinstance(value, str):
                    return f"models.{name}.{key} must be a string"
            required = ("model",) if kind in ("review", "light_review") else ("model", "effort")
            if name in ("review.antigravity", "light_review.antigravity") and "effort" in entry:
                required = ()
            for key in required:
                if key not in entry:
                    return f"models.{name} has no {key}"
            if (SUBAGENTS[0] in entry) != (SUBAGENTS[1] in entry):
                return f"models.{name} sets only one of subagents and subagent_effort; set both or neither"
    return ""


def _config_problem(data: dict[str, Any]) -> str:
    if "version" not in data:
        return "it has no version"
    for key, value in data.items():
        if key in ("boxes", "runners", "aws_runners"):
            from forge import box

            if issue := box.config_problem(key, value):
                return issue
        kind = KEYS.get(key)
        if kind is None:
            return f"{key!r} is not a forge.toml key"
        if key == "added_work_min_gain" and (type(value) is not int or value not in (3, 4, 5)):
            return "added_work_min_gain must be 3, 4 or 5"
        if kind is str and not isinstance(value, str):
            return f"{key} must be a string"
        if kind is bool and type(value) is not bool:
            return f"{key} must be true or false"
        if key in ("cold_read_rounds", "task_review_rounds") and (type(value) is not int or value not in (1, 2)):
            return f"{key} must be 1 or 2"
        if kind is int and not (type(value) is int and value >= 1):
            return f"{key} must be a whole number of 1 or more"
        if kind is list and not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
            return f"{key} must be a list of strings"
        if key in CHOICES and value not in CHOICES[key]:
            return f"{key} must be one of {', '.join(CHOICES[key])}"
        if key == "version" and not VERSION.fullmatch(value):
            return "version must be a Forge release, such as v1.2.1"
        flag = next((entry for entry in value if entry.startswith("-")), None) if key == "always_test" else None
        if flag:
            return (f"always_test lists {flag}, which is not a test path or node ID; "
                    "list only tests, such as tests/test_rules.py")
        if key == "runner" and not value.strip():
            return "runner must name a GitHub Actions runner label"
        if key == "signoff" and value and not SIGNOFF.fullmatch(value):
            return ("signoff must name the client's sign-off record, "
                    "docs/decisions/NNNN-client-signoff.md")
    return ""


def start_base(top: Path) -> str:
    """Keep runtime selection and branch creation on the same fetched commit."""
    def fetch() -> str:
        if base := os.environ.pop("FORGE_START_BASE", ""):
            return resolve_commit(top, base)
        from forge import task

        return resolve_commit(top, task.main_ref())

    return command_fact("start base", top, fetch)


def _starts_work(words: str, item: str, top: Path) -> bool:
    if words == "fix start":
        return not any(arg.partition("=")[0] == "--parent" for arg in sys.argv[3:])
    if words == "handback" and re.fullmatch(r"intake-[0-9a-f]{64}", item):
        from forge import codex

        pending = codex._json(codex._item_file(top, item, ".json", "Grill")).get("pending") or {}  # pyright: ignore[reportPrivateUsage]
        return "intake" in pending.get("result", {})
    return words in ("story new", "start")


def _start_pin(top: Path) -> bool:
    if run("git", "remote", "get-url", "origin", cwd=top).returncode:
        return False
    forwarded = "FORGE_START_BASE" in os.environ
    base = start_base(top)
    if (text := read_blob(top, f"{base}:forge.toml")) is None:
        return False
    pin = _pin(text)
    if not forwarded and _older(pin) and pin == _pin((top / "forge.toml").read_text("utf-8")):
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
            refuse(REFUSALS["pin"], installed=f"v{__version__}", pinned=f"v{pin}", package_version=pin)
        sys.exit(run_release(f"v{pin}", sys.argv[1:], top, start_base=base))
    from forge import land

    sys.exit(land.run_start_checkout(top, base, sys.argv[1:]))


def check_pin(cwd: str | os.PathLike[str] | None = None, item: str = "", words: str = "",
              tool: str | None = None) -> None:
    """Run the release forge.toml pins through uv when the installed Forge isn't it, else refuse.

    A folder outside git, or a repo with no forge.toml yet (before init or migrate), has no pin.
    On the default branch a newer Forge runs while an upgrade fix waits: the default branch as last
    fetched still pins an older one, and a fix worktree pins the installed one.
    """
    from forge import github
    github.wait_for_reset = words in ("close", "merge", "land")
    if words == "work":
        from forge.worker import prepare
        _, top, _, _ = prepare(item, tool)
        cwd = top  # Select the release in the refreshed item, even from another checkout.
    else:
        done = run("git", "rev-parse", "--show-toplevel", cwd=cwd)
        if done.returncode:
            return
        top = Path(done.stdout.strip())
    if not (top / "forge.toml").is_file():
        return
    try:
        if _starts_work(words, item, top) and _start_pin(top):
            return
    except subprocess.CalledProcessError as exc:
        from forge.cli import REFUSALS as CLI_REFUSALS

        refuse(CLI_REFUSALS["failed"], command=" ".join(map(str, exc.cmd[:2])),
               problem=(exc.stderr or exc.stdout or f"exit code {exc.returncode}").strip())
    if words == "land" or (words != "handback" and (top / "src/forge/cli.py").is_file()):
        from forge import land
        if (status := land.checkout_pin(top, item if words == "land" else "", sys.argv[1:])) is not None:
            sys.exit(status)
    opening = ""
    if words == "handback" and ITEM.fullmatch(item):
        from forge.native import opening_pin
        opening = opening_pin(top, item)
    older, retired = _pin(text := (top / "forge.toml").read_text(encoding="utf-8")), re.search(r"^\s*aws_runners\s*=", text, re.M)
    pinned = opening or (older if retired and VERSION.fullmatch(older) and _older(older) else config(top)["version"].removeprefix("v"))  # only an older pin reads aws_runners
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
            and landed_ref == f"origin/{default_branch(top)}" and _older(pinned, landed)):
        return
    branch = current_branch(top)
    if not opening and branch == default_branch(top) and _older(pinned) and _older(landed):
        upgrade = next((branch[4:] for branch, path in trees.items()
                        if branch.startswith("fix/") and here.get(path) == __version__), "")
        if upgrade and not retired:  # else the old pin reads it
            print(f"Forge v{__version__} runs here while the upgrade in fix {upgrade} waits for its "
                  "merge.", file=sys.stderr)
            return
    branches = (f"fix/{item}", f"forge/{item}", f"task/{item.replace('/', '-')}", f"story/{item}")
    folder = next((trees[branch] for branch in branches if item and branch in trees), None)
    if not opening and folder is not None and folder != top and here.get(folder) == __version__:
        refuse(REFUSALS["pin_elsewhere"], item=item, folder=folder, installed=f"v{__version__}",
               pinned=f"v{pinned}", words=words)
    # Run the pinned release through uv instead, unless this already is that run (no loop).
    if shutil.which("uv") and os.environ.get("FORGE_PINNED_RUN") != f"v{pinned}":
        advice = (f" Merge origin/{default_branch(top)} into this branch to use Forge v{__version__} "
                  "and its rules." if _older(pinned) and landed == __version__
                  and landed_ref == f"origin/{default_branch(top)}"
                  and branch and branch != default_branch(top) else "")
        print(f"Forge v{__version__} is installed, but this repo pins v{pinned}, so v{pinned} runs "
              f"through uv.{advice}", file=sys.stderr)
        sys.exit(run_release(f"v{pinned}", sys.argv[1:], cwd))
    refuse(REFUSALS["pin"], installed=f"v{__version__}", pinned=f"v{pinned}", package_version=pinned)


def resume_pin(top: Path, previous: str, rounds: int | None = None, *, accepted: bool = False,
               before: list[str] | None = None) -> None:
    """Hand a running command to a changed pin, finishing its nested close when needed."""
    release = "v" + _pin((top / "forge.toml").read_text(encoding="utf-8"))
    if release == previous or release == f"v{__version__}" or not VERSION.fullmatch(release):
        return
    print(f"Forge pin changed from {previous} to {release}; "
          f"continuing forge {sys.argv[1]} with {release}.", flush=True)
    if rounds is not None:
        os.environ["FORGE_LAND_ROUNDS"] = str(rounds)
    if accepted:
        os.environ["FORGE_CLOSE_ACCEPTED"] = "1"
    from forge import land
    # The selected release can remove this checkout. A waiting parent must not
    # hold its current directory open on Windows; children still start in top.
    os.chdir(forge_dir(top).parent.parent)
    land.release_for_handoff()
    if before and (status := run_release(release, before, top)):
        sys.exit(status)
    sys.exit(run_release(release, sys.argv[1:], top))


def run_release(release: str, args: list[str], cwd: str | os.PathLike[str] | None,
                *, start_base: str = "") -> int:
    """Run through uv. A pending handback uses the package for its opening release."""
    from forge import land
    handback = args[:1] == ["handback"]
    land._release_lock()  # A note command may already hold the land lock before pin selection.
    source = None if handback or start_base else land.checkout_command(Path(cwd or ".").resolve())
    env = {**uv_env(), "FORGE_PINNED_RUN": release}
    if start_base:
        env["FORGE_START_BASE"] = start_base
    if handback or start_base:
        env.pop("PYTHONPATH", None)  # Keep the invoking checkout out of the released package's imports.
    return subprocess.run(
        [*(source or [shutil.which("uv") or "uv", "tool", "run", "--from",
                      f"symphony-forge=={release.removeprefix('v')}", "forge"]), *args],
        cwd=cwd, env=env).returncode


def uv_env() -> dict[str, str]:
    """Keep a git hook's repository variables out of uv and the Forge it starts."""
    return {key: value for key, value in os.environ.items()
            if key not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE")}


def set_version(text: str, release: str) -> str:
    """forge.toml's text with its version string set to the release, every other byte kept.

    One blunt rule, failing closed: exactly one line in the whole file starts `version =` (lines
    inside strings count), it is a plain `version = "..."` before the first table, and the edit
    parses to the same settings with only the version changed. Otherwise it refuses.
    """
    lines = re.findall(r"^[ \t]*version[ \t]*=", text, re.M)
    plain = re.search(r'^(version[ \t]*=[ \t]*)"[^"\\\r\n]*"([ \t]*(?:#[^\r\n]*)?\r?)$', text, re.M)
    new = ""
    if len(lines) == 1 and plain and not re.search(r"^[ \t]*\[", text[:plain.start()], re.M):
        new = f'{text[:plain.start()]}{plain[1]}"{release}"{plain[2]}{text[plain.end():]}'
        try:
            if tomllib.loads(new) != {**tomllib.loads(text), "version": release}:
                new = ""
        except tomllib.TOMLDecodeError:
            new = ""
    if not new:
        refuse(REFUSALS["bad_config"], problem=f'Forge could not set version = "{release}" in it, '
               "so it left it alone")
    return new


def _pin(text: str) -> str:
    """The version a forge.toml's text pins, without the v, or "" when it can't be read."""
    try:
        version = tomllib.loads(text).get("version")
    except tomllib.TOMLDecodeError:
        return ""
    return version.removeprefix("v") if isinstance(version, str) else ""


def _older(version: str, target: str = __version__) -> bool:
    """The version is a release older than the target (the installed Forge by default)."""
    release, installed = (re.match(r"(\d+)\.(\d+)\.(\d+)", v) for v in (version, target))
    return bool(release and installed and
                tuple(map(int, release.groups())) < tuple(map(int, installed.groups())))


def roadmap(top: Path | None = None) -> list[dict[str, Any]]:
    """The items of plans/roadmap.json (each has a key), or [] when there is no roadmap yet."""
    path = (top or root()) / "plans" / "roadmap.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        refuse(REFUSALS["bad_roadmap"], problem=exc)
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list) or not all(
            isinstance(item, dict) and isinstance(item.get("key"), str) for item in items):
        refuse(REFUSALS["bad_roadmap"], problem="it needs an items list where every item has a key")
    return items


# --- .factory state: one file per story, task or fix -----------------------------------

ITEM = re.compile(r"(?P<key>[A-Z][A-Z0-9-]*)(?:/(?P<task>[A-Z0-9][A-Z0-9-]*))?|(?P<fix>[a-z0-9][a-z0-9-]*)")


def state_path(item: str) -> str:
    """The repo-relative state file of a story (KEY), a task (KEY/TASK) or a fix (its name)."""
    match = ITEM.fullmatch(item)
    if not match:
        refuse(REFUSALS["bad_item"], item=item)
    if match["fix"]:
        return f".factory/fixes/{item}.json"
    if match["task"]:
        # Tasks sit in tasks/ so a task named STORY can't collide with story.json on a
        # case-insensitive disk (macOS, Windows).
        return f".factory/stories/{match['key']}/tasks/{match['task']}.json"
    return f".factory/stories/{item}/story.json"


def without_size_stop(data: dict[str, Any]) -> dict[str, Any]:
    """Ignore obsolete size questions without migrating saved state."""
    if (data.get("stop") or {}).get("size"):
        data = {key: value for key, value in data.items() if key != "stop"}
        if data.get("status") == "hotspot":
            data["status"] = "working"
    return data


def read_state(item: str, top: Path | None = None) -> dict[str, Any] | None:
    """An item's state in this checkout, or None when Forge never started it here."""
    rel = state_path(item)
    path = (top or root()) / rel
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        refuse(REFUSALS["bad_state"], path=rel, problem=exc)
    if not isinstance(data, dict):
        refuse(REFUSALS["bad_state"], path=rel, problem="it is not a JSON object")
    return without_size_stop(data)


def write_state(item: str, data: dict[str, Any], top: Path | None = None) -> str:
    """Write an item's state in a checkout on a work branch. Returns the repo-relative path."""
    top = top or root()
    _work_branch(top)
    from forge import time_records
    time_records.date_transitions(data, read_state(item, top) or {})
    rel = state_path(item)
    path = top / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    # Bytes, so Windows writes the same LF file as everyone else.
    tmp.write_bytes((json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    os.replace(tmp, path)
    return rel


def now() -> str:
    """The current UTC time. FORGE_NOW overrides it, so tests can drive dated steps."""
    return os.environ.get("FORGE_NOW") or datetime.now(timezone.utc).isoformat()


def add_step(data: dict[str, Any], step: str) -> dict[str, Any]:
    """Add a dated step (start, review, ci-green, ready, merged) to an item's state."""
    data.setdefault("steps", []).append({"step": step, "at": now()})
    return data


def commit_state(message: str, *paths: str, top: Path | None = None) -> bool:
    """Commit these repo-relative paths (state and the docs that go with it) on the work branch.

    The git hooks run as usual. Returns False when nothing changed.
    """
    top = top or root()
    _work_branch(top)
    git("add", "--", *paths, cwd=top)
    if run("git", "diff", "--cached", "--quiet", "--", *paths, cwd=top).returncode == 0:
        return False
    git("commit", "-q", "-m", message, "--", *paths, cwd=top)
    return True


def _work_branch(top: Path) -> str:
    """The checkout's branch. Refuses the default branch (once it has a commit) and a detached HEAD."""
    branch = current_branch(top)
    born = run("git", "rev-parse", "--verify", "-q", "HEAD", cwd=top).returncode == 0
    if not branch or (born and branch == default_branch(top)):
        refuse(REFUSALS["default_branch"], branch=branch or "a detached HEAD")
    return branch
