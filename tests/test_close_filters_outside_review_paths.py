"""Both cases use close and the pinned helper, with only the model reply faked.

The closest test, test_close_keeps_review_tree_findings, covers inside paths
alone. In a mixed report the helper rejects the outside path and loses the
valid finding. These cases cover both valid path forms without a new seam.
"""
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from conftest import _install
from test_close import PIN, ROOT, env  # noqa: F401

STORY = "review-filters-outside-paths"
pytestmark = pytest.mark.platform


@pytest.fixture
def close_review(env):
    def run(inside):
        item, _ = env.start_fix()
        fixture = ROOT / "tests/fixtures/autoreview-ce14dcca"
        assert (fixture / ".upstream-sha").read_text("utf-8").strip() == PIN
        shutil.copyfile(fixture / "scripts/autoreview", Path(os.environ["AUTOREVIEW"]))
        calls = env.tmp / "review-calls"
        _install(env.repo.bin, "codex", f'''#!{sys.executable}
import json, sys
from pathlib import Path

args = sys.argv[1:]
if "--version" in args:
    print("codex-cli 0.136.0")
    raise SystemExit(0)
sys.stdin.read()
tree = Path(args[args.index("-C") + 1])
with Path({json.dumps(calls.as_posix())}).open("a", encoding="utf-8") as log:
    print("review", file=log)
paths = [("Outside finding", (tree.with_name(tree.name + "-other") / "app.py").as_posix())]
if {inside!r}:
    paths.append(("Saving loses the basket", (tree / "app.py").as_posix()))
findings = [
    {{"title": title, "body": "Gain 4, Work 2, Harm 1\\nThe save path loses the basket.",
      "priority": "P1", "confidence": 0.9, "category": "bug",
      "code_location": {{"file_path": path, "line": 1}}}}
    for title, path in paths
]
report = {{"findings": findings, "review_completion": "complete",
          "overall_correctness": "patch is incorrect",
          "overall_explanation": "Saving loses the basket.", "overall_confidence": 0.9}}
Path(args[args.index("--output-last-message") + 1]).write_text(json.dumps(report), encoding="utf-8")
''')
        closed = env.close(item)
        output = closed.stdout + closed.stderr
        assert closed.returncode == 0, output
        return output, calls.read_text("utf-8").splitlines()

    return run


def test_1_close_keeps_inside_absolute_path_as_relative(close_review):
    output, _ = close_review(inside=True)
    assert "Saving loses the basket (app.py:1)" in output, output
    assert "Outside finding" not in output


def test_2_close_notes_outside_path_without_rerunning(close_review):
    output, calls = close_review(inside=False)
    assert "Forge dropped a review finding because its file is outside the review checkout." in output
    assert "Outside finding" not in output
    assert "Autoreview run 1 did not finish" not in output
    assert calls == ["review"]
