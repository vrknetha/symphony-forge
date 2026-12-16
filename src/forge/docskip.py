"""The docs-only rule, also copied into the self-contained client CI script."""
import ast
import fnmatch
import posixpath
import re
import shutil
import subprocess
from pathlib import Path

PATH_LITERALS = r'''(["'`])((?:\\.|(?!\1)[^\\\r\n])*)\1'''


def required_tests(top: Path) -> list[str]:
    """The repository-owned pytest list is shared by selection and CI's docs rule."""
    listing = top / ".forge" / "always-tests.txt"
    return [line.strip() for line in listing.read_text("utf-8").splitlines() if line.strip()] if listing.is_file() else []


def is_forge_guide_template(name: str) -> bool:
    """True for Forge's own top-level Markdown guide templates, not starter or client templates."""
    path = Path(name)
    return path.parts[:-1] == ("src", "forge", "templates") and path.suffix == ".md"


def guide_readers(tests: list[Path], changed: list[str]) -> set[Path]:
    """Select test files that reference changed Forge Markdown guide templates."""
    tokens = set()
    for name in changed:
        if not is_forge_guide_template(name):
            continue
        filename = Path(name).name
        tokens.add(filename)
        if filename == "skill.md":
            tokens.update(("SKILL.md", "client_guide", "guide_with_references"))
        elif filename.endswith("-reference.md"):
            tokens.add("guide_with_references")
    if not tokens:
        return set()
    return {path for path in tests if any(token in path.read_text("utf-8-sig") for token in tokens)}


def names_plan_test(proof: str) -> bool:
    """Keep the test job when a plan note names a test. Forge checks the proof itself."""
    entries = re.findall(r"^[ \t]*(?:-[ \t]*)?note[ \t]+\d+[ \t]*:(.*)$", proof, re.I | re.M)
    return any(entry.strip() and not entry.lstrip().lower().startswith("check:") for entry in entries)


def reads_file_relative(source: str, paths: set[str], added: set[str] = frozenset()) -> bool:
    """Match literals in file-relative paths, not unrelated content assertions. A test that
    scans a folder tree recursively also reads a file `added` anywhere inside it."""
    if not paths or not re.search(r"\b__file__\b", source):
        return False
    try:
        tree = ast.parse(source)
    except SyntaxError:
        # Embedded Python and newer syntax still get the conservative check.
        basenames = {posixpath.basename(path) for path in paths}
        return any(posixpath.basename(literal[2].replace("\\", "/")) in basenames
                   for literal in re.finditer(PATH_LITERALS, source))
    roots = {"__file__": []}

    def components(node: ast.AST) -> list[str]:
        if isinstance(node, ast.Name):
            return roots.get(node.id, [])
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value.replace("\\", "/")]
        return [part for child in ast.iter_child_nodes(node) for part in components(child)]

    def rooted(node: ast.AST) -> bool:
        if isinstance(node, ast.Name):
            return node.id in roots
        if isinstance(node, (ast.Attribute, ast.Subscript)):
            return rooted(node.value)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
            return rooted(node.left) or rooted(node.right)
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            return name in {"Path", "join", "dirname", "abspath", "realpath", "normpath",
                            "resolve", "absolute", "joinpath", "with_name", "with_suffix"} and (
                rooted(node.func) or any(rooted(arg) for arg in node.args))
        return False

    assignments = [node for node in ast.walk(tree) if isinstance(node, (ast.Assign, ast.AnnAssign))]
    while True:
        before = len(roots)
        for node in assignments:
            if rooted(node.value):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name) and target.id not in roots:
                        roots[target.id] = components(node.value)
        if len(roots) == before:
            break
    def suffix_of(node: ast.AST) -> str:
        parts = components(node)
        return posixpath.normpath("/" + posixpath.join(*parts)).lstrip("/") if parts else ""

    folders, deep = [], []  # (folder, file_pat | None) scanned directly or recursively.
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            listed = [node.func.value] if name in {"iterdir", "glob", "rglob"} \
                and isinstance(node.func, ast.Attribute) else []
            listed += node.args[:1] if name in {"listdir", "scandir", "walk", "iglob", "glob"} else []
            pattern = any(isinstance(arg, ast.Constant) and "**" in str(arg.value) for arg in node.args)
            file_pat = None
            if name in {"glob", "rglob"} and isinstance(node.func, ast.Attribute) and node.args:
                arg0 = node.args[0]
                if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                    tail = arg0.value.replace("\\", "/").rsplit("/", 1)[-1]
                    if tail and tail != "**":
                        file_pat = tail
            for item in listed:
                if rooted(item) and (suffix := suffix_of(item)):
                    # A glob(path/**/x) argument names its folder before the `**`.
                    folder, star, _ = suffix.partition("/**")
                    folders.append((folder, file_pat))
                    if name in {"rglob", "walk"} or pattern or star:
                        deep.append((folder, file_pat))
    for node in ast.walk(tree):
        if isinstance(node, (ast.BinOp, ast.Call)) and rooted(node):
            suffix = suffix_of(node)
            if suffix and any(path == suffix or path.endswith("/" + suffix) for path in paths):
                return True
    return any(
        (file_pat is None or fnmatch.fnmatchcase(posixpath.basename(path), file_pat))
        and ("/" + posixpath.dirname(path)).endswith("/" + folder)
        for folder, file_pat in folders for path in paths | added
    ) or any(
        (file_pat is None or fnmatch.fnmatchcase(posixpath.basename(path), file_pat))
        and ("/" + path).find("/" + folder + "/") >= 0
        for folder, file_pat in deep for path in paths | added
    )


def reads_directory(source: str, paths: set[str], added: set[str] = frozenset()) -> bool:
    """Match direct or recursive directory globs and listings on literal repo-relative folders."""
    if not paths and not added:
        return False
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False

    literal_paths: dict[str, str] = {}

    def resolve(node: ast.AST) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value.replace("\\", "/")
        if isinstance(node, ast.Name):
            return literal_paths.get(node.id)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            left, right = resolve(node.left), resolve(node.right)
            if left is not None and right is not None:
                return posixpath.join(left, right)
            return None
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            if name in {"Path", "PurePath", "PurePosixPath", "PosixPath", "join"}:
                if not node.args and name != "join":
                    return "."
                parts = [resolve(arg) for arg in node.args]
                if parts and all(part is not None for part in parts):
                    return posixpath.join(*parts)  # type: ignore[arg-type] -- checked non-None above
                return None
            if isinstance(node.func, ast.Attribute):
                if name == "cwd":
                    return "."
                if name in {"resolve", "absolute"}:
                    return resolve(node.func.value)
                if name == "joinpath":
                    base_val = resolve(node.func.value)
                    parts = [resolve(arg) for arg in node.args]
                    if base_val is not None and all(part is not None for part in parts):
                        return posixpath.join(base_val, *parts)  # type: ignore[arg-type] -- checked non-None above
        return None

    assignments = [node for node in ast.walk(tree) if isinstance(node, (ast.Assign, ast.AnnAssign))]
    while True:
        before = len(literal_paths)
        for node in assignments:
            value = resolve(node.value) if node.value is not None else None
            if value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name) and target.id not in literal_paths:
                        literal_paths[target.id] = value
        if len(literal_paths) == before:
            break

    def norm_folder(raw: str) -> str:
        cleaned = posixpath.normpath("/" + raw).lstrip("/")
        return "" if cleaned == "." else cleaned

    def match_scan(folder: str, pattern: str | None, recursive: bool) -> bool:
        folder = norm_folder(folder)
        file_pat: str | None = None
        if pattern is not None:
            pattern = pattern.replace("\\", "/")
            if "**" in pattern:
                recursive = True
                prefix, _, tail = pattern.partition("**")
                if prefix.strip("/"):
                    folder = norm_folder(posixpath.join(folder, prefix.strip("/")))
                tail = tail.lstrip("/")
                if tail and "/" not in tail:
                    file_pat = tail
            elif "/" in pattern:
                sub, _, tail = pattern.rpartition("/")
                if any(ch in sub for ch in "*?["):
                    full_pat = norm_folder(posixpath.join(folder, pattern))
                    return any(fnmatch.fnmatchcase(path, full_pat) for path in paths | added)
                folder = norm_folder(posixpath.join(folder, sub))
                file_pat = tail or None
            else:
                file_pat = pattern or None
        for path in paths | added:
            dirname = posixpath.dirname(path)
            if recursive:
                in_dir = (dirname == folder or dirname.startswith(folder + "/")) if folder else True
            else:
                in_dir = dirname == folder
            if in_dir and (file_pat is None or fnmatch.fnmatchcase(posixpath.basename(path), file_pat)):
                return True
        return False

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "id", getattr(node.func, "attr", ""))
        if isinstance(node.func, ast.Attribute) and name in {"glob", "rglob", "iterdir"}:
            folder = resolve(node.func.value)
            if folder is not None:
                pat = (resolve(node.args[0]) if node.args and name != "iterdir" else None)
                if match_scan(folder, pat, name == "rglob"):
                    return True
                continue
            if not (name == "glob" and isinstance(node.func.value, ast.Name) and node.func.value.id == "glob"):
                continue
        if name in {"glob", "iglob"} and node.args:
            spec = resolve(node.args[0])
            if spec is not None and match_scan("", spec, False):
                return True
        elif name in {"listdir", "scandir", "walk"} and node.args:
            folder = resolve(node.args[0])
            if folder is not None and match_scan(folder, None, name == "walk"):
                return True
    return False


def test_readers(files: list[Path], picked: set[Path], root=None) -> set[Path]:
    """Keep every text reference, including plugin strings and scoped conftest users. With a
    `root` function, a name counts only in files under the folder it gives for the file that has
    it; without one, a name counts in every file."""
    texts = {path: path.read_text("utf-8-sig") for path in files}
    while True:
        names = {(path.stem, root(path) if root else None) for path in picked}
        fixtures = [path.parent for path in picked if path.name == "conftest.py"]
        expanded = picked | {path for path, text in texts.items()
                             if any(name in text for name, folder in names
                                    if folder is None or path.is_relative_to(folder))
                             or any(path.is_relative_to(folder) for folder in fixtures)}
        if expanded == picked:
            return picked
        picked = expanded


def read_by_code(top: Path, base: str, head: str, changed: list[str], excludes: list[str],
                 added: set[str] | None = None, refs: tuple[str, ...] = ()) -> bool:
    """True when code or tests in the given commits read any of `changed` as an input."""
    if not changed:
        return False

    def git(*args: str, input: str | None = None) -> str:
        return subprocess.run([shutil.which("git") or "git", *args], cwd=top, input=input,
                              check=True, capture_output=True, text=True,
                              encoding="utf-8").stdout

    search_refs = list(dict.fromkeys(refs or (base, head)))
    scan_refs = list(dict.fromkeys(refs or (head,)))
    added_set = added or set()
    patterns = sorted({posixpath.basename(path) for path in changed})
    found = subprocess.run([shutil.which("git") or "git", "grep", "-I", "-l", "-z", "-F",
                            *[arg for name in patterns for arg in ("-e", name)],
                            *search_refs, "--", ".", *excludes,
                            ":(exclude,glob)**/.gitattributes"], cwd=top, capture_output=True,
                           text=True, encoding="utf-8")
    if found.returncode not in (0, 1):
        return True
    targets = {posixpath.normpath(posixpath.join(top.as_posix(), path)) for path in changed}
    quoted = r'''(?:'[^'\r\n]*'|"[^"\r\n]*"|`[^`\r\n]*`)'''
    joined = re.compile(rf"\b(?:Path|join)\(\s*(?:__dirname\s*,\s*)?{quoted}"
                        rf"(?:\s*,\s*{quoted})*\s*\)(?:\s*/\s*{quoted})*")
    def read_blobs(specs: list[str]) -> dict[str, str]:
        if not specs:
            return {}
        proc = subprocess.run([shutil.which("git") or "git", "cat-file", "--batch"],
                              cwd=top, input=("\n".join(specs) + "\n").encode("utf-8"),
                              capture_output=True, check=True)
        raw, offset, result = proc.stdout, 0, {}
        for spec in specs:
            nl = raw.index(b"\n", offset)
            header = raw[offset:nl].decode("utf-8", errors="replace").split()
            offset = nl + 1
            if len(header) >= 3 and header[1] == "blob":
                size = int(header[2])
                result[spec] = raw[offset:offset + size].decode("utf-8", errors="replace")
                offset += size + 1
        return result

    scanners = subprocess.run([shutil.which("git") or "git", "grep", "-I", "-l", "-z", "-E",
                               r"rglob|walk\(|\*\*", *scan_refs, "--", "*.py", *excludes],
                              cwd=top, capture_output=True, text=True, encoding="utf-8")
    if scanners.returncode not in (0, 1):
        return True
    scanner_specs = [spec for spec in scanners.stdout.split("\0") if spec]
    dir_parts = sorted({part for path in changed for part in posixpath.dirname(path).split("/") if part})
    if dir_parts:
        dir_pattern = "|".join(re.escape(part) for part in dir_parts)
        direct = subprocess.run([shutil.which("git") or "git", "grep", "-I", "-l", "-z", "-E",
                                 "--all-match", "-e", r"(glob|iglob|iterdir|listdir|scandir)\(",
                                 "-e", dir_pattern, *scan_refs, "--", "*.py", *excludes],
                                cwd=top, capture_output=True, text=True, encoding="utf-8")
        if direct.returncode not in (0, 1):
            return True
        scanner_specs = list(dict.fromkeys([*scanner_specs, *(spec for spec in direct.stdout.split("\0") if spec)]))
    changed_set = set(changed)
    for source in read_blobs(scanner_specs).values():
        # A test or script that scans a folder reads changed files inside it.
        if reads_file_relative(source, changed_set, added_set) or reads_directory(source, changed_set, added_set):
            return True
    consumer_specs = [spec for spec in found.stdout.split("\0") if spec]
    for consumer, source in read_blobs(consumer_specs).items():
        folder = posixpath.dirname(consumer.partition(":")[2])
        roots = ("", top.as_posix(), posixpath.join(top.as_posix(), folder))
        # File-relative expressions cannot always be resolved from literals alone.
        # Prefer extra tests when a quoted basename could read the changed input.
        if reads_file_relative(source, changed_set):
            return True
        # A basename finds candidates, not consumers: resolve whole path literals.
        # Fold literal path joins so their components cannot match unrelated root files.
        source = joined.sub(lambda call: repr(posixpath.join(*(
            value[2] for value in re.finditer(PATH_LITERALS, call[0])))), source)
        for literal in re.finditer(PATH_LITERALS, source):
            name = literal[2].replace("\\", "/")
            if any(posixpath.normpath(posixpath.join(root, name)) in targets for root in roots):
                return True
    return False


def only_docs(top: Path, base: str, excludes: list[str], *, allow_settings: bool = False,
              head: str = "HEAD", allow_required: bool = False) -> bool:
    """Generated files and inputs read by code always need the full checks."""
    if not allow_required and required_tests(top):
        return False
    def git(*args: str, input: str | None = None) -> str:
        return subprocess.run([shutil.which("git") or "git", *args], cwd=top, input=input,
                              check=True, capture_output=True, text=True,
                              encoding="utf-8").stdout

    diff = ("diff", "--name-only", "-z", "--no-renames", f"{base}...{head}")
    remaining = git(*diff, "--", ".", *excludes).strip("\0")
    if remaining and not (allow_settings and remaining == "forge.toml"):
        return False
    paths = git(*diff)
    if paths:
        attributes = git("check-attr", "-z", "--stdin", "linguist-generated", input=paths)
        values = attributes.strip("\0").split("\0")[2::3]
        if any(value.lower() not in {"unspecified", "unset", "false"} for value in values):
            return False
        tests = [":(glob)**/test*/**", ":(glob)**/*.test.*", ":(glob)**/*.spec.*",
                 ":(glob)**/test_*.py", ":(glob)**/*_test.py",
                 ":(glob)**/__tests__/**", ":(glob)**/conftest.py"]
        if git(*diff, "--", *tests):
            return False
        # Check both sides: deleting an input still needs its consumer's tests.
        changed = paths.strip("\0").split("\0")
        added = set(git(*diff, "--diff-filter=A").strip("\0").split("\0"))
        if read_by_code(top, base, head, changed, excludes, added):
            return False
    return True
