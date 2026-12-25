"""Command execution, Git reads and per-command caches."""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from pathlib import Path
from threading import RLock
from typing import Any


# Every Forge command loads this shared runtime; child processes consume the recorded lock.
os.environ["UV_FROZEN"] = "1"
# Where a repo keeps its tests: a test folder anywhere, or a test file next to its code.
TEST_PATHS = [":(glob)**/test*/**", ":(glob)**/*.test.*", ":(glob)**/*.spec.*",
              ":(glob)**/test_*.py", ":(glob)**/*_test.py"]
CACHES = {".venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
WORK_BRANCH_REFS = ("refs/heads/task/", "refs/heads/fix/", "refs/heads/story/", "refs/heads/forge/")


_command_cache: dict[tuple, Any] | None = None
_blob_lock = RLock()
_land_command: ContextVar[str] = ContextVar("land_command", default="")
_SNAPSHOT_PREFIXES = (
    "story/", "origin/story/", "task/", "origin/task/",
    "fix/", "origin/fix/", "forge/", "origin/forge/",
)
_SNAPSHOT_STATE = re.compile(
    r"\.factory/(?:stories/[A-Z][A-Z0-9-]*/(?:story|tasks/[A-Z0-9][A-Z0-9-]*)|fixes/[a-z0-9][a-z0-9-]*)\.json"
)
_SNAPSHOT_DOC = re.compile(r"forge\.toml|plans/[A-Z0-9][A-Z0-9-]*(?:\.read)?\.md")
_SNAPSHOT_MISS = object()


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


def seed_history(top: Path, history: dict[str, Any]) -> None:
    """Expose a bulk history snapshot to this command's Git readers until a mutating Git command runs."""
    if _command_cache is None:
        return
    common = _common_path(top)
    _command_cache[("history snapshot", common)] = history
    for blob, text in history.get("past notes", {}).items():
        _command_cache[(("read blob", blob), common)] = text


def history_snapshot(top: Path) -> dict[str, Any] | None:
    if _command_cache is None:
        return None
    return _command_cache.get(("history snapshot", _common_path(top)))


def snapshot_blob(top: Path, spec: str) -> Any:
    """Resolve `ref_or_oid:rel` from the active bulk history snapshot, or _SNAPSHOT_MISS if outside it."""
    if ":" not in spec or (snapshot := history_snapshot(top)) is None:
        return _SNAPSHOT_MISS
    docs = snapshot.get("docs")
    if docs is not None and spec in docs:
        return docs[spec]
    ref, _, rel = spec.partition(":")
    doc_refs = snapshot.get("doc_refs", ())
    if ref.startswith(_SNAPSHOT_PREFIXES) and ref not in doc_refs:
        return None
    tree_oid = snapshot.get("ref_trees", {}).get(ref) or snapshot.get("tip_trees", {}).get(ref)
    if tree_oid is None:
        return _SNAPSHOT_MISS
    # The document index contains branch names. A commit ID still needs a Git read.
    if ref in doc_refs and _SNAPSHOT_DOC.fullmatch(rel):
        return None
    if _SNAPSHOT_STATE.fullmatch(rel):
        if rel in snapshot.get("omitted_fixes", ()):
            return _SNAPSHOT_MISS
        blob = snapshot.get("state_files", {}).get(tree_oid, {}).get(rel)
        if blob is None:
            return None
        return snapshot.get("texts", {}).get(blob, _SNAPSHOT_MISS)
    return _SNAPSHOT_MISS


def read_blob(top: Path, name: str) -> str | None:
    """A blob's text or None; only object IDs can reuse text after a ref moves."""
    found = snapshot_blob(top, name)
    if found is not _SNAPSHOT_MISS:
        return found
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
    found: dict[str, str] = {}
    remaining: list[str] = []
    for spec in specs:
        cached = snapshot_blob(top, spec)
        if cached is _SNAPSHOT_MISS:
            remaining.append(spec)
        elif isinstance(cached, str):
            found[spec] = cached
    if remaining:
        found.update({spec: data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
                      for spec, data in blob_bytes(top, remaining).items()})
    return found


def blob_bytes(top: Path, specs: list[str]) -> dict[str, bytes]:
    """Share one byte-framed Git reader across this command's file and history reads."""
    if not specs:
        return {}
    if _command_cache is None:
        with command_cache():
            return blob_bytes(top, specs)

    def start():
        # Run from the main checkout (or bare gitdir) so a linked worktree is never pinned on Windows.
        common = _common_path(top)
        reader_cwd = common.parent if common.name == ".git" and common.parent.is_dir() else common
        process = _command_cache[("resources",)].enter_context(subprocess.Popen(
            [shutil.which("git") or "git", "cat-file", "--batch"], cwd=reader_cwd,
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
        timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    """Run a program without a shell. It is looked up on PATH, so .cmd shims work on Windows."""
    exe = shutil.which(args[0])
    if exe is None:
        from forge.state.settings import REFUSALS, refuse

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
            # Read-only Git inspection (status/diff) must not take optional index locks
            # while concurrent workers run git add, commit, or merge in the same worktree.
            # Git hooks still keep the caller's worker identity.
            base_env = os.environ if env is None else env
            call_env = ({**base_env, "GIT_OPTIONAL_LOCKS": "0"} if args[0] == "git"
                        else {**base_env, "FORGE_WORKER": "1"})
            done = subprocess.run([exe, *args[1:]], cwd=cwd, input=(input or "").encode("utf-8"),
                                  capture_output=True, timeout=timeout, env=call_env)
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
    if args[0] == "git" and args[1] in ("fetch", "ls-remote"):
        for pause in (2, 4, 8, None):
            done = execute()
            if (done.returncode and args[1] == "fetch" and (land_command := _land_command.get())
                    and "cannot lock ref 'refs/remotes/" in done.stderr):
                time.sleep(1)
                done = execute()
                if done.returncode:
                    from forge.state.settings import REFUSALS, refuse
                    refuse(REFUSALS["land_fetch_failed"], land_command=land_command,
                           problem=(done.stderr or done.stdout or f"exit code {done.returncode}").strip())
                break
            if pause is None or not done.returncode or not any(
                    marker in done.stderr for marker in NETWORK):
                break
            time.sleep(pause)
    else:
        done = execute()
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
            and args[1] in ("fetch", "merge", "switch", "checkout", "worktree", "branch", "commit", "reset", "update-ref")):
        _command_cache.pop(("history snapshot", _common_path(cwd)), None)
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


def fetch_tags(
    *, cwd: Path | None = None, prune: bool = False,
    execute: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Update moved Forge tags with Git's usual protection for other tags."""
    execute = execute or run
    options = ("--prune",) if prune else ()
    fetched = execute("git", "fetch", "-q", *options, "--tags", "origin", cwd=cwd)
    if fetched.returncode != 1:
        return fetched
    # An explicit tag refspec with --prune would delete unpublished local claims.
    refs = tuple(f"+refs/tags/{name}/*:refs/tags/{name}/*" for name in ("forge-start", "forge-plan"))
    return execute("git", "fetch", "-q", "--no-prune", "--tags", "origin", *refs, cwd=cwd)


def checkout_changes(top: Path, start: str) -> str:
    """List file changes including untracked files without changing the real index."""
    with tempfile.TemporaryDirectory() as folder:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(folder) / "index")}
        shutil.copy(git("rev-parse", "--path-format=absolute", "--git-path", "index", cwd=top),
                    env["GIT_INDEX_FILE"])

        def cached(*args: str) -> str:
            return subprocess.run(["git", *args], cwd=top, env=env, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", check=True).stdout

        cached("add", "-A")
        return cached("diff", "--cached", "--name-status", start)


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
        from forge.state.settings import REFUSALS, refuse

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


def landed_ref(top: Path) -> str:
    """Where merged work lands: origin/<default> as last fetched; the local default with no remote."""
    def read():
        default = default_branch(top)
        fetched = f"origin/{default}"
        found = run("git", "rev-parse", "-q", "--verify", f"{fetched}^{{commit}}", cwd=top).returncode
        return default if found else fetched
    return command_fact("landed ref", top, read)


def merge_open(top: Path) -> bool:
    return run("git", "rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=top).returncode == 0


def require_finished_merge(top: Path, item: str) -> None:
    from forge.state.settings import Refused

    if merge_open(top):
        files = git("diff", "--name-only", "--diff-filter=U", cwd=top).splitlines()
        detail = (" Files with conflicts: " + ", ".join(files) + "." if files
                  else " The merge still needs a commit.")
        raise Refused(f"The merge is still open in {top}.{detail}",
                      f"forge work {quote(item)}" if item else "Resolve and commit the merge in this checkout.")
