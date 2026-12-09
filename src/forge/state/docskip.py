"""The docs-only rule, also copied into the self-contained client CI script."""
import ast
import posixpath
import re
from pathlib import Path

PATH_LITERALS = r'''(["'`])((?:\\.|(?!\1)[^\\\r\n])*)\1'''


def required_tests(top: Path) -> list[str]:
    """The repository-owned pytest list is shared by selection and CI's docs rule."""
    listing = top / ".forge" / "always-tests.txt"
    return [line.strip() for line in listing.read_text("utf-8").splitlines() if line.strip()] if listing.is_file() else []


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

    folders, deep = set(), set()  # Folders the test lists itself; `deep` ones it scans recursively.
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            listed = [node.func.value] if name in {"iterdir", "glob", "rglob"} \
                and isinstance(node.func, ast.Attribute) else []
            listed += node.args[:1] if name in {"listdir", "scandir", "walk", "iglob", "glob"} else []
            pattern = any(isinstance(arg, ast.Constant) and "**" in str(arg.value) for arg in node.args)
            for item in listed:
                if rooted(item) and (suffix := suffix_of(item)):
                    # A glob(path/**/x) argument names its folder before the `**`.
                    folder, star, _ = suffix.partition("/**")
                    folders.add(folder)
                    if name in {"rglob", "walk"} or pattern or star:
                        deep.add(folder)
    for node in ast.walk(tree):
        if isinstance(node, (ast.BinOp, ast.Call)) and rooted(node):
            suffix = suffix_of(node)
            if suffix and any(path == suffix or path.endswith("/" + suffix) for path in paths):
                return True
    return any(("/" + posixpath.dirname(path)).endswith("/" + folder)
               or (folder in deep and ("/" + path).find("/" + folder + "/") >= 0 and path in added)
               for folder in folders for path in paths | added)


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
