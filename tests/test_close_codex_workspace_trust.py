"""Close must pass an untrusted review path intact across the Codex CLI boundary."""
import os
import shutil
import sys
from pathlib import Path

import pytest

from conftest import _install
from test_close import ROOT, env  # noqa: F401

STORY = "codex-0-175-0-splits-the-quoted-review-f"


@pytest.mark.platform
@pytest.mark.parametrize("parser_error", [False, True], ids=["review", "diagnosis"])
def test_1_close_with_a_dotted_review_path(env, monkeypatch, parser_error):
    item, _ = env.start_fix()
    scratch = env.tmp / "review.175"
    scratch.mkdir()
    for name in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(name, scratch.as_posix())
    fixture = next((ROOT / "tests/fixtures").glob("autoreview-*/scripts/autoreview"))
    helper = Path(os.environ["AUTOREVIEW"])
    shutil.copyfile(fixture, helper)
    if not parser_error:
        shutil.copyfile(fixture.parents[1] / ".upstream-sha", helper.parents[1] / ".upstream-sha")
    report = {"findings": [], "review_completion": "complete",
              "overall_correctness": "patch is correct", "overall_explanation": "The patch works.",
              "overall_confidence": 0.9}
    launches = scratch / "codex-launches.txt"
    _install(env.repo.bin, "codex", f'''#!{sys.executable}
import json, sys, tomllib
from pathlib import Path
args = sys.argv[1:]
if "--version" in args:
    print("codex-cli 0.175.0")
    raise SystemExit(0)
sys.stdin.read()
if {parser_error!r}:
    with Path({launches.as_posix()!r}).open("a", encoding="utf-8") as log:
        log.write("review\\n")
    print('Error: unknown configuration field `projects.*.175"` for -c/--config.', file=sys.stderr)
    raise SystemExit(1)
settings = [value for flag, value in zip(args, args[1:]) if flag == "-c"]
trust = next((tomllib.loads(value)["projects"] for value in settings if value.startswith("projects=")), {{}})
tree = Path(args[args.index("-C") + 1]).resolve()
if not tree.is_dir() or not tree.is_relative_to(Path({scratch.as_posix()!r}).resolve()):
    raise SystemExit(f"Expected a review checkout under the dotted temp folder, got {{tree}}")
if trust.get(str(tree)) != {{"trust_level": "untrusted"}}:
    raise SystemExit(f"Expected the full review checkout {{tree}} as an untrusted key inside the projects table")
Path(args[args.index("--output-last-message") + 1]).write_text(
    json.dumps({report!r}), encoding="utf-8")
''')
    closed = env.close(item)
    output = closed.stdout + closed.stderr
    if parser_error:
        assert closed.returncode != 0, output
        assert ("Codex rejected the review folder's trust setting because the folder path contains a dot"
                in output), output
        assert f"use a compatible Codex binary, then forge close {item}" in output, output
        assert launches.read_text(encoding="utf-8").splitlines() == ["review"], output
    else:
        assert closed.returncode == 0, output
        assert "Ready" in output, output
