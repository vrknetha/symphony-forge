"""Close keeps rejected replies and recovers a mechanical test-helper move.

The Antigravity close test covers a missing completion marker, but does not
check the saved reply or recovery with a named primary. The named-backup test
requires a backup setting. The kind-warning test only covers test-named files.
These regressions use the real command and pinned parser with provider replies
at the process edge. They need no production seam.
"""
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from conftest import _install
from test_antigravity_build import install_agy
from test_close import ROOT, env  # noqa: F401
from test_worker import calls

STORY = "an-unreadable-antigravity-review-can-sto"


@pytest.fixture
def rejected_review(env, monkeypatch):
    log = install_agy(env.repo, monkeypatch)
    shutil.copyfile(ROOT / "tests/fixtures/autoreview-ce14dcca/scripts/autoreview",
                    os.environ["AUTOREVIEW"])
    env.repo.write("forge.local.toml", 'reviews = "antigravity"\n')
    _install(env.repo.bin, "codex", f'''#!{sys.executable}
import sys
from pathlib import Path
args = sys.argv[1:]
if args == ["login", "status"]:
    raise SystemExit(0)
if "--version" in args:
    print("codex-cli 0.136.0")
    raise SystemExit(0)
sys.stdin.read()
Path(args[args.index("--output-last-message") + 1]).write_text(
    '{{"review_completion":"complete","findings":[],"overall_correctness":"patch is correct",'
    '"overall_explanation":"The change is correct.","overall_confidence":1}}', encoding="utf-8")
''')
    return log


def test_1_close_names_a_separate_raw_reply_for_each_parse_failure(env, monkeypatch, rejected_review):
    reply = 'A rejected review, without a JSON report.'
    monkeypatch.setenv("STUB_AGY_REVIEW", reply)
    # Both other families built a round, so close must stop after saving both replies.
    item, where = env.start_fix(worker="codex")
    record = ".factory/fixes/tidy-readme.json"
    state = json.loads((where / record).read_text("utf-8"))
    env.commit(where, record, json.dumps({**state, "worker": "claude"}))

    closed = env.close(item)

    assert closed.returncode == 1, closed.stdout + closed.stderr
    paths = [Path(line.removeprefix("Raw Antigravity reply: ")) for line in closed.stderr.splitlines()
             if line.startswith("Raw Antigravity reply: ")]
    assert len(set(paths)) == len(paths) == 2, closed.stderr
    assert [path.read_text("utf-8") for path in paths] == [reply, reply]


def test_2_close_recovers_a_named_antigravity_review_without_a_backup(env, monkeypatch, rejected_review):
    monkeypatch.setenv("STUB_AGY_REVIEW", '{"findings": []}')
    item, _ = env.start_fix(worker="claude")

    closed = env.close(item)

    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert f"Ready: {item}" in closed.stdout
    assert len([row for row in calls(rejected_review) if row.get("method") == "session/prompt"]) == 2


def test_3_close_accepts_a_mechanical_test_helper_move_without_a_kind_warning(env):
    source = "web/__tests__/support/helper.ts"
    dest = "web/spec/support/helper.ts"
    consumer = "web/__tests__/widget.test.ts"
    env.commit(env.repo.path, source, "export const sample = 1;\n")
    env.commit(env.repo.path, consumer, 'import { sample } from "./support/helper";\n')
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_fix({consumer: 'import { sample } from "../spec/support/helper";\n'},
                                fix_kind="mechanical")
    (where / dest).parent.mkdir(parents=True)
    env.repo.git("mv", source, dest, cwd=where)
    env.repo.git("commit", "-qm", "Move the test helper", cwd=where)

    closed = env.close(item)

    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "do not match this fix's worker kind" not in closed.stdout
