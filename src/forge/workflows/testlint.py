"""Check the staged changes to tests before Git records them."""
from __future__ import annotations

import ast
import io
import re
import sys
import tokenize
from pathlib import Path

from forge.workflows import repo_runtime as repo

JS_SUFFIXES = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts"}
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
QUOTED = r"""(?:'(?:\\[^\n]|[^'\\\n])*'|"(?:\\[^\n]|[^"\\\n])*")"""
JS_NUMBER = r"-?(?:0[xX][\da-fA-F]+|0[bB][01]+|0[oO][0-7]+|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)n?"
JS_VALUE = rf"(?:[A-Za-z_$][\w$]*|{JS_NUMBER}|{QUOTED})"
SPACE = r"[ \t]*"
REASON = re.compile(r"(?:#|//)\s*reason:\s*\S", re.I)
# shortcut: JavaScript assertions stay on one line. Skip calls are scanned by their
# runner names and source arguments without loading the runner.
JS_CHECK = re.compile(
    rf"(?P<comment>//[^\n]*)|/\*[\s\S]*?(?:\*/|\Z)|{QUOTED}"
    r"|\x60(?:\\[\s\S]|[^\x60\\])*\x60"
    r"|(?:^|(?<=[=(:,!{;])|\breturn[ \t]+)[ \t]*/"
    r"(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\[\n])+/[a-z]*"
    rf"|(?P<check>(?<![\w$.])(?:"
    rf"expect{SPACE}\({SPACE}(?P<value>{JS_VALUE}){SPACE}\){SPACE}\.{SPACE}"
    rf"to(?:Be|Equal|StrictEqual){SPACE}\({SPACE}(?P=value){SPACE}\)"
    rf"|expect{SPACE}\({SPACE}true{SPACE}\){SPACE}\.{SPACE}toBeTruthy{SPACE}\({SPACE}\)"
    rf"|assert(?:{SPACE}\.{SPACE}ok)?{SPACE}\({SPACE}true{SPACE}\)))"
    r"|(?P<skip>(?<![\w$.])(?:test|it|describe)\s*\.\s*(?:skipIf|skip)\s*\()"
    r"|(?P<gate>\bif\s*\([^;{}\n]*\b(?:process|import\.meta)\.env\b[^;{}\n]*\)"
    r"\s*(?:\{\s*)?return(?=\s*[;}\n]))",
    re.MULTILINE,
)
JS_ARGUMENT = re.compile(
    rf"(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)|(?P<string>{QUOTED}|\x60(?:\\[\s\S]|[^\x60\\])*\x60)"
    r"|(?P<open>[(\[{])|(?P<close>[)\]}])|(?P<comma>,)|\S")
PY_SKIPS = {
    "pytest.skip": 0, "pytest.xfail": 0, "pytest.mark.skip": 0,
    "pytest.mark.skipif": None, "pytest.mark.xfail": None,
    "unittest.skip": 0, "unittest.skipIf": 1, "self.skipTest": 0,
}


def _same(left: ast.expr, right: ast.expr) -> bool:
    if isinstance(left, ast.Name) and isinstance(right, ast.Name):
        return left.id == right.id
    return (isinstance(left, ast.Constant) and isinstance(right, ast.Constant)
            and type(left.value) is type(right.value) and left.value == right.value)


def _truthy(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and bool(node.value)


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name):
            return node.func.id
        if isinstance(node.func, ast.Attribute):
            return node.func.attr
    return ""


def _checks_result(node: ast.AST) -> bool:
    if isinstance(node, ast.Assert) or _call_name(node).startswith("assert"):
        return True
    return isinstance(node, (ast.With, ast.AsyncWith)) and any(
        isinstance(call := item.context_expr, ast.Call)
        and isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name)
        and call.func.value.id == "pytest" and call.func.attr in {"raises", "warns"}
        for item in node.items
    )


def _always_true(node: ast.AST) -> bool:
    if isinstance(node, ast.Assert):
        value = node.test
        return _truthy(value) or (
            isinstance(value, ast.Compare) and len(value.ops) == 1
            and isinstance(value.ops[0], (ast.Eq, ast.Is))
            and _same(value.left, value.comparators[0])
        )
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name) and node.func.value.id == "self"):
        if node.func.attr == "assertTrue" and node.args:
            return _truthy(node.args[0])
        if node.func.attr in {"assertEqual", "assertIs"} and len(node.args) >= 2:
            return _same(*node.args[:2])
    return False


def _has_reason(value: ast.expr) -> bool:
    if isinstance(value, ast.Constant):
        return isinstance(value.value, str) and bool(value.value.strip())
    return True


def _skip_needs_reason(node: ast.Call | ast.Attribute | ast.Name, imports: dict[str, str]) -> bool:
    name = ast.unparse(node.func if isinstance(node, ast.Call) else node)
    prefix, dot, rest = name.partition(".")
    name = imports.get(prefix, prefix) + dot + rest
    if name not in PY_SKIPS:
        return False
    if not isinstance(node, ast.Call):
        return True
    position = PY_SKIPS[name]
    return not (any(k.arg in {"reason", "msg"} and _has_reason(k.value) for k in node.keywords)
                or (position is not None and len(node.args) > position
                    and _has_reason(node.args[position])))


def _python(path: str, source: str, changed: set[int]) -> tuple[set[int], set[int]]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set(), set()
    bad = set()
    skips = set()
    imports = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module in {"pytest", "unittest"} and not node.level:
            imports.update({alias.asname or alias.name: f"{node.module}.{alias.name}" for alias in node.names})
        if isinstance(node, ast.Import):
            imports.update({alias.asname: alias.name for alias in node.names
                            if alias.asname and alias.name in {"pytest", "unittest"}})
    reasons = {token.start[0] for token in tokenize.generate_tokens(io.StringIO(source).readline)
               if token.type == tokenize.COMMENT and REASON.match(token.string)}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for decorator in node.decorator_list:
                if (isinstance(decorator, (ast.Attribute, ast.Name)) and decorator.lineno in changed
                        and _skip_needs_reason(decorator, imports)
                        and reasons.isdisjoint({decorator.lineno - 1, decorator.lineno})):
                    skips.add(decorator.lineno)
        if not isinstance(node, (ast.Assert, ast.Call, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if changed.isdisjoint(range(node.lineno, (node.end_lineno or node.lineno) + 1)):
            continue
        if _always_true(node):
            bad.add(node.lineno)
        if (isinstance(node, ast.Call) and _skip_needs_reason(node, imports)
                and reasons.isdisjoint(range(node.lineno - 1, (node.end_lineno or node.lineno) + 1))):
            skips.add(node.lineno)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            for stmt in node.body:
                if not isinstance(stmt, ast.If) or not re.search(r"\bos\.(?:environ|getenv)\b", ast.unparse(stmt.test)):
                    continue
                for guard in stmt.body:
                    if (isinstance(guard, ast.Return) and guard.value is None
                            and not changed.isdisjoint(range(stmt.lineno, guard.lineno + 1))
                            and reasons.isdisjoint(range(stmt.lineno - 1, guard.lineno + 1))):
                        skips.add(guard.lineno)
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test")
                and not any(_checks_result(part) for stmt in node.body for part in ast.walk(stmt))):
            print(f"Warning: {path}:{node.lineno} {node.name} has no assertion. "
                  "Add one, or say in the test which helper checks the result.", file=sys.stderr)
    return bad, skips


def _js_skip_arguments(source: str, start: int) -> tuple[int, bool]:
    """Playwright accepts a description as the second argument of a conditional skip."""
    depth = 0
    args: list[list[re.Match[str]]] = [[]]
    for token in JS_ARGUMENT.finditer(source, start):
        if token["comment"]:
            continue
        if depth == 0:
            if token["close"]:
                if not args[-1]:
                    args.pop()
                explained = (len(args) == 2 and args[0] and not args[0][0]["string"]
                             and len(args[1]) == 1 and args[1][0]["string"]
                             and bool(args[1][0][0][1:-1].strip()))
                return token.end(), bool(explained)
            if token["comma"]:
                args.append([])
                continue
            args[-1].append(token)
        if token["open"]:
            depth += 1
        elif token["close"]:
            depth -= 1
    return start, False


def _javascript(source: str, changed: set[int]) -> tuple[set[int], set[int]]:
    bad, reasons = set(), set()
    skips = []
    for match in JS_CHECK.finditer(source):
        line = source.count("\n", 0, match.start()) + 1
        if match["check"] and line in changed:
            bad.add(line)
        elif match["comment"] and REASON.match(match[0]):
            reasons.add(line)
        elif match["skip"] or match["gate"]:
            offset, explained = (_js_skip_arguments(source, match.end()) if match["skip"]
                                 else (match.end(), False))
            end = source.count("\n", 0, offset) + 1
            if not explained and not changed.isdisjoint(range(line, end + 1)):
                skips.append((line, end))
    return bad, {line for line, end in skips if reasons.isdisjoint(range(line - 1, end + 1))}


def check(top: Path, paths: list[str]) -> None:
    diff = ("diff", "--cached", "--no-renames")
    checks, skip_reasons = [], []
    for path in paths:
        suffix = Path(path).suffix
        if suffix != ".py" and suffix not in JS_SUFFIXES:
            continue
        patch = repo.git(*diff, "-U0", "--inter-hunk-context=0", "--no-color", "--no-ext-diff", "--no-textconv",
                         "--", f":(literal){path}", cwd=top)
        changed = {line for start, count in HUNK.findall(patch)
                   for line in range(int(start), int(start) + int(count or 1))}
        if not changed:
            continue
        blob = repo.run("git", "show", f":{path}", cwd=top)
        blob.check_returncode()
        if suffix == ".py":
            bad, skips = _python(path, blob.stdout, changed)
        else:
            bad, skips = _javascript(blob.stdout, changed)
        checks.extend(f"{path}:{line}: this check is always true, so the test proves nothing."
                      for line in sorted(bad))
        skip_reasons.extend(f"{path}:{line}: This test skip needs a reason." for line in sorted(skips))
    if checks or skip_reasons:
        steps = (["Assert the outcome the test is for, then commit again."] if checks else [])
        if skip_reasons:
            steps.append("Add a reason for the skip or run the test, then commit again.")
        repo.refuse(("\n".join(checks + skip_reasons), " ".join(steps)))
