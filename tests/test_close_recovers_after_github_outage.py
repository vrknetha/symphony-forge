"""A close keeps waiting when GitHub loses the connection briefly."""
import json

import pytest

from test_close import CLEAN, GREEN, env  # noqa: F401

STORY = "FIX-A-BRIEF-OUTAGE-CAN-STOP-LAND-OR-CLOSE-MA"


@pytest.mark.parametrize("failures", [8, 16])
def test_3_close_recovers_check_wait_after_a_github_outage(env, fake_clock, monkeypatch, failures):
    item, _ = env.start_fix()
    env.reviews(CLEAN)
    env.checks(GREEN)
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "60")

    gh = env.repo.bin / "gh"
    times = env.repo.bin / "check-read-times.json"
    elapsed = env.tmp / "clock" / "elapsed"
    stub = gh.read_text("utf-8")
    outage = f'''times = pathlib.Path({times.as_posix()!r})
clock = pathlib.Path({elapsed.as_posix()!r})
if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"] and args[-1].endswith("/check-runs?per_page=100"):
    values = json.loads(times.read_text("utf-8")) if times.exists() else []
    values.append(float(clock.read_text("utf-8")))
    times.write_text(json.dumps(values), "utf-8")
    if len(values) <= {failures}:
        sys.stderr.write("error connecting to api.github.com\\n")
        sys.exit(1)
'''
    gh.write_text(stub.replace("args = sys.argv[1:]", "args = sys.argv[1:]\n" + outage), "utf-8")

    done = env.close(item)

    assert "Waiting for GitHub to answer. Forge will retry the check status." in done.stdout
    attempts = json.loads(times.read_text("utf-8"))
    assert attempts[4] - attempts[0] >= 8
    assert attempts[8] - attempts[4] >= 9
    if failures == 8:
        assert done.returncode == 0, done.stdout + done.stderr
        assert "clean review and green checks" in done.stdout
        assert len(attempts) == 9
    else:
        assert done.returncode == 1, done.stdout + done.stderr
        assert "GitHub did not answer while Forge was checking status." in done.stderr
        assert len(attempts) == 16
        assert attempts[12] - attempts[8] >= 11
