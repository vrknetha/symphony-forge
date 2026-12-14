"""Two closes can publish readiness for the same checked commit."""
import json
import os
import subprocess
import sys
import time
from threading import Event

import pytest

from test_close import env  # noqa: F401

STORY = "FIX-WHEN-TWO-CLOSES-RECORD-THE-SAME-ITEM-AS"


@pytest.mark.platform
def test_1_overlapping_closes_leave_a_complete_ready_record(env, tmp_path, monkeypatch):
    item, where = env.start_fix()
    env.open_pr("")
    common = env.repo.git("rev-parse", "--path-format=absolute", "--git-common-dir")
    ready = env.repo.path / common / "forge" / "ready" / f"{item}.json"

    # Pause the first close after it writes its record, then let the second publish.
    shim = tmp_path / "publisher"
    shim.mkdir()
    paused = shim / "paused"
    (shim / "sitecustomize.py").write_text(
        f"""import os
import sys
from pathlib import Path

replace = os.replace

def pause_ready_publication(source, target, *args, **kwargs):
    if Path(target) == Path({json.dumps(ready.as_posix())}):
        Path({json.dumps(paused.as_posix())}).touch()
        if sys.stdin.readline() != "publish\\n":
            raise RuntimeError("Test ended before publication")
    return replace(source, target, *args, **kwargs)

os.replace = pause_ready_publication
""", encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    timeout = 240 if os.name == "nt" else 60
    command = [sys.executable, str(env.repo.bin / "forge"), "close", item]
    with subprocess.Popen(
        command, cwd=where, env={**os.environ, "PYTHONPATH": str(shim)},
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8",
    ) as first:
        try:
            deadline = time.monotonic() + timeout
            poll = Event()
            while not paused.exists() and first.poll() is None and time.monotonic() < deadline:
                poll.wait(0.02)
            assert paused.exists(), "The first close did not reach ready publication"
            second = env.close(item)
            assert second.returncode == 0, second.stdout + second.stderr
            stdout, stderr = first.communicate("publish\n", timeout=timeout)
            assert first.returncode == 0, stdout + stderr
        finally:
            if first.poll() is None:
                first.kill()
                first.communicate()

    for output in (stdout, second.stdout):
        assert f"Ready: {item}" in output
    checked = env.repo.git("ls-remote", "origin", "fix/" + item).split()[0]
    record = json.loads(ready.read_text(encoding="utf-8"))
    assert record["commit"] == checked
    assert record["review"] == "clean"
    assert record["size"]["files"] > 0 and record["size"]["lines"] > 0
