"""Code sign-off excludes images on the first review and a repair retry.

Test audit:
1. Protect the files delivered to the real product review command.
2. An unfiltered current or earlier snapshot sends screenshots to code review.
3. Existing first-review tests do not check image exclusion on a repair retry.
4. Replace only external Autoreview; no production seam is needed.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from test_proto_signoff import _client, _decision

STORY = "signoff-skips-screenshots"


@pytest.mark.platform
@pytest.mark.parametrize("setup", [_client], ids=["new"])
def test_1_code_signoff_excludes_images(repo, tmp_path, monkeypatch, setup):
    fix, answers, queue = setup(repo, tmp_path, monkeypatch)
    _decision(fix, answers)
    old_image = "docs/design/prototype/old-screen.svg"
    (fix / old_image).write_text('<svg xmlns="http://www.w3.org/2000/svg"/>\n', encoding="utf-8")
    repo.git("add", old_image, cwd=fix)
    repo.git("commit", "-qm", "Add an earlier screen", cwd=fix)
    queue.write_text(json.dumps([
        {"report": {"review_status": "findings", "findings": [{
            "priority": "P1", "title": "Product purpose is missing",
            "body": "Gain 5, Work 2, Harm 4\nThe normal product purpose is missing.",
            "code_location": {"file_path": "PRODUCT.md", "line": 1}}]}}
    ]), encoding="utf-8")
    helper = Path(os.environ["AUTOREVIEW"])
    original = helper.with_name("original-autoreview")
    shutil.copyfile(helper, original)
    helper.write_text(f'''#!{sys.executable}
import json, os, runpy, subprocess, sys
from pathlib import Path
args = sys.argv[1:]
base = args[args.index("--base") + 1]
names = subprocess.check_output(["git", "diff", "--name-only", base, "HEAD"], encoding="utf-8").splitlines()
with Path(os.environ["AUTOREVIEW_STUB"]).with_suffix(".files.jsonl").open("a", encoding="utf-8") as out:
    out.write(json.dumps({{"files": names}}) + "\\n")
runpy.run_path({json.dumps(str(original))}, run_name="__main__")
''', encoding="utf-8")

    first = repo.forge("decision", "accept", "client-signoff", "--by", "Ravi", cwd=fix)

    assert first.returncode == 1, first.stdout + first.stderr
    assert "Product purpose is missing" in first.stderr
    with (fix / "PRODUCT.md").open("a", encoding="utf-8") as out:
        out.write("\nThe product helps salespeople submit orders.\n")
    repo.git("rm", old_image, cwd=fix)
    repo.git("add", "PRODUCT.md", cwd=fix)
    repo.git("commit", "-qm", "Explain the product purpose and remove an old screen", cwd=fix)
    queue.write_text(json.dumps([
        {"report": {"review_status": "scoped-clean", "findings": []}}
    ]), encoding="utf-8")
    accepted = repo.forge("decision", "accept", "client-signoff", "--by", "Ravi", cwd=fix)

    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    calls = [json.loads(line) for line in queue.with_suffix(".files.jsonl").read_text("utf-8").splitlines()]
    assert len(calls) == 2
    for signoff in calls:
        assert "PRODUCT.md" in signoff["files"]
        assert not any(Path(name).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".svg"}
                       for name in signoff["files"])
