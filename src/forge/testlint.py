"""Check the staged changes to tests before Git records them."""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

from forge import repo

JS_SUFFIXES = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts"}
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
QUOTED = r"""(?:'(?:\\[^\n]|[^'\\\n])*'|"(?:\\[^\n]|[^"\\\n])*")"""
JS_NUMBER = r"-?(?:0[xX][\da-fA-F]+|0[bB][01]+|0[oO][0-7]+|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)n?"
JS_VALUE = rf"(?:[A-Za-z_$][\w$]*|{JS_NUMBER}|{QUOTED})"
SPACE = r"[ \t]*"
# shortcut: JavaScript checks stay on one line, use a parser if the rule needs multiline expressions.
JS_CHECK = re.compile(
    rf"//[^\n]*|/\*[\s\S]*?(?:\*/|\Z)|{QUOTED}"
    r"|\x60(?:\\[\s\S]|[^\x60\\])*\x60"
    r"|(?:^|(?<=[=(:,!{;])|\breturn[ \t]+)[ \t]*/"
    r"(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\[\n])+/[a-z]*"
    rf"|(?P<check>(?<![\w$.])(?:"
    rf"expect{SPACE}\({SPACE}(?P<value>{JS_VALUE}){SPACE}\){SPACE}\.{SPACE}"
    rf"to(?:Be|Equal|StrictEqual){SPACE}\({SPACE}(?P=value){SPACE}\)"
    rf"|expect{SPACE}\({SPACE}true{SPACE}\){SPACE}\.{SPACE}toBeTruthy{SPACE}\({SPACE}\)"
    rf"|assert(?:{SPACE}\.{SPACE}ok)?{SPACE}\({SPACE}true{SPACE}\)))",
    re.MULTILINE,
)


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


def _python(path: str, source: str, changed: set[int]) -> set[int]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    bad = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Assert, ast.Call, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if changed.isdisjoint(range(node.lineno, (node.end_lineno or node.lineno) + 1)):
            continue
        if _always_true(node):
            bad.add(node.lineno)
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test")
                and not any(_checks_result(part) for stmt in node.body for part in ast.walk(stmt))):
            print(f"Warning: {path}:{node.lineno} {node.name} has no assertion. "
                  "Add one, or say in the test which helper checks the result.", file=sys.stderr)
    return bad


def check(top: Path) -> None:
    diff = ("diff", "--cached", "--no-renames")
    paths = repo.run("git", *diff, "--name-only", "--diff-filter=AM", "-z",
                     "--", *repo.TEST_PATHS, cwd=top)
    paths.check_returncode()
    findings = []
    for path in paths.stdout.split("\0"):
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
            bad = _python(path, blob.stdout, changed)
        else:
            bad = changed & {blob.stdout.count("\n", 0, match.start()) + 1
                             for match in JS_CHECK.finditer(blob.stdout) if match["check"]}
        findings.extend(f"{path}:{line}: this check is always true, so the test proves nothing."
                        for line in sorted(bad))
    if findings:
        repo.refuse(("\n".join(findings), "Assert the outcome the test is for, then commit again."))
