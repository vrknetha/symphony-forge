"""Evaluate the subset of GitHub Actions expressions used by workflow tests."""
import json
import re


def expression(text, **github):
    """Evaluate one workflow ${{ }} expression for the given context values."""
    inner = re.fullmatch(r"\$\{\{(.+)\}\}", text.strip(), re.S)
    assert inner, f"Not an expression: {text}"
    # ponytail: covers the ==, &&, || and fromJSON this workflow uses, not GitHub's full grammar.
    code = re.sub(r"github\.[\w.]+", lambda name: repr(github.get(name[0][7:])), inner[1])
    code = code.replace("needs.selection.outputs.test-only", repr(github.get("test_only", "false")))
    code = code.replace("always()", "True")
    code = code.replace("cancelled()", repr(github.get("cancelled", False)))
    code = code.replace("needs.docs-check.result", repr(github.get("docs_result", "success")))
    code = code.replace("needs.docs-check.outputs.docs-only", repr(github.get("docs_only", "false")))
    code = code.replace("needs.docs-check.outputs.shared-inputs", repr(github.get("shared_inputs", "false")))
    code = code.replace("needs.docs-check.outputs.reuse", repr(github.get("reuse", "false")))
    code = code.replace("needs.docs-check.outputs.parent-conclusion", repr(github.get("parent_conclusion", "")))
    return eval(
        code.replace("&&", " and ").replace("||", " or "),
        {
            "fromJSON": json.loads,
            "false": False,
            "startsWith": lambda text, prefix: str(text or "").lower().startswith(str(prefix).lower()),
        },
    )
