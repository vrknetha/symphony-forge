import json
import os

import pytest

from conftest import machine_cores
from test_close import env  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_lanes_agents import make_work
from test_runner_moves_approved_work_to_merge import (
    _install_multi_gh, _runner_exited, _runner_log, _wait_for, runner_cleanup,  # noqa: F401
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier, _notices
from test_worker_runs_wait_for_machine_load import BUSY, stub_load

STORY = "FORGE-RUNNER-3"
pytestmark = pytest.mark.platform


def _runner(land, tmp_path, monkeypatch, code, *, clock=False, new_pr=False):
    _install_multi_gh(land, tmp_path)
    if new_pr:
        gh = land.repo.bin / "gh"
        source = gh.read_text("utf-8")
        hook = """
created = here / "created-recovery-pr"
if "--head" in args and args[args.index("--head") + 1] == "fix/recover-fix":
    if args[:2] == ["pr", "create"]:
        with created.open("a", encoding="utf-8") as count:
            count.write("created\\n")
        answer("https://github.com/acme/client/pull/7")
    if args[:2] == ["pr", "list"] and not created.exists():
        answer("[]")

"""
        marker = 'fail_list = here / "gh-fail-pr-list"'
        gh.write_text(source.replace(marker, hook + marker), "utf-8")
    notices = _install_notifier(land)
    shim = (tmp_path / "clock" if clock else land.repo.bin) / "sitecustomize.py"
    with shim.open("a", encoding="utf-8") as out:
        out.write("\n" + code + "\n")
    monkeypatch.setenv("FORGE_RUNNER_TICK", "10" if clock else "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "30" if clock else "0.5")
    monkeypatch.delenv("FORGE_NO_RUNNER")
    result = land.repo.forge("lanes")
    assert result.returncode == 0, result.stderr
    return notices


def test_5_parked_repair_releases_a_branch_waiting_in_the_runner(land, tmp_path, monkeypatch):
    _agent(land)
    held, name = make_work(land.repo, "Held change")
    repair, _ = make_work(land.repo, "Default branch repair")
    tree = tmp_path / name
    path = f".factory/fixes/{held}.json"
    state = json.loads((tree / path).read_text("utf-8"))
    land.commit(tree, path, json.dumps({**state, "main_red_fix": repair}), "Hold for the repair")
    _runner(land, tmp_path, monkeypatch, f"""
if _s.argv[1:] == ['land', {repair!r}] and _o.environ.get('FORGE_RUNNER'):
    log = _p.Path({(land.repo.path / ".git/forge/runner.log").as_posix()!r})
    deadline = _t.monotonic() + 15
    while not log.exists() or {f'{held} waits for {repair}:'!r} not in log.read_text('utf-8'):
        if _t.monotonic() >= deadline:
            raise RuntimeError('The held item did not reach its repair wait')
        _t.sleep(0.05)
    print('Stopped: {repair} needs you.', flush=True)
    _o._exit(1)
""")

    def log():
        return _runner_log(land)

    _wait_for(lambda: "goes back to its builder" in log(), timeout=15, detail=log)


def _fail_land(land, message, failures, *, expires=False):
    return f"""
if _s.argv[1:] == ['land', 'recover-fix'] and _o.environ.get('FORGE_RUNNER'):
    path = _p.Path({(land.repo.bin / "fault-attempts").as_posix()!r})
    attempts = path.read_text('utf-8').splitlines() if path.exists() else []
    with path.open('a', encoding='utf-8') as out:
        out.write(str(_t.monotonic()) + '\\n')
    if len(attempts) < {failures}:
        if {expires!r} and len(attempts) == 3:
            _t.sleep(24 * 3600)
        print({message!r}, flush=True)
        _o._exit(1)
"""


@pytest.mark.parametrize("expires", [False, True], ids=["published", "expired"])
def test_6_runner_waits_for_an_unpublished_pin(land, tmp_path, monkeypatch, fake_clock, expires):
    _agent(land)
    item, _ = make_work(land.repo, "Recover fix")
    failure = "Because there is no version of symphony-forge==1.2.99, the requirements cannot be satisfied."
    code = _fail_land(land, failure, 4 if expires else 2, expires=expires)
    notices = _runner(land, tmp_path, monkeypatch, code, clock=True)

    def log():
        return _runner_log(land)

    _wait_for(lambda: failure in log() and _runner_exited(tmp_path), timeout=45, detail=log)
    attempts = list(map(float, (land.repo.bin / "fault-attempts").read_text("utf-8").splitlines()))
    assert attempts[1] - attempts[0] >= 60 and attempts[2] - attempts[1] >= 120, attempts
    assert (land.repo.bin / f"merged-fix-{item}").exists() is not expires, log()
    if expires:
        assert len(attempts) == 4
        assert float((tmp_path / "clock/elapsed").read_text("utf-8")) >= 24 * 3600
        assert f"[stop {item} " in log()
    if os.name != "nt":
        assert sum(f"{item} waits for Forge 1.2.99 to be published" in a for a in _notices(notices)) == 1


@pytest.mark.parametrize("fault", ["none", "child", "runner"])
def test_7_runner_retries_a_full_disk_without_repeating_work(land, tmp_path, monkeypatch, fake_clock, fault):
    _agent(land)
    item, _ = make_work(land.repo, "Recover fix")
    code = _fail_land(land, "No space left on device", int(fault == "child"))
    failed_write = tmp_path / "failed-runner-write"
    if fault == "runner":
        code += f"""
if any('forge.runner' in arg for arg in _s.orig_argv):
    import errno as _errno
    _write_text = _p.Path.write_text
    def _fail_runner_write(path, *args, **kwargs):
        marker = _p.Path({failed_write.as_posix()!r})
        if path.name == 'runner.tmp' and not marker.exists():
            marker.write_text(str(_t.monotonic()), 'utf-8')
            raise OSError(_errno.ENOSPC, 'No space left on device')
        return _write_text(path, *args, **kwargs)
    _p.Path.write_text = _fail_runner_write
"""
    notices = _runner(land, tmp_path, monkeypatch, code, clock=True, new_pr=True)
    merged = land.repo.bin / f"merged-fix-{item}"
    _wait_for(lambda: merged.exists() and _runner_exited(tmp_path), timeout=45, detail=lambda: _runner_log(land))
    attempts = list(map(float, (land.repo.bin / "fault-attempts").read_text("utf-8").splitlines()))
    assert len(attempts) == 1 + int(fault == "child"), attempts
    if fault == "child":
        assert attempts[1] - attempts[0] >= 300, attempts
    if fault == "runner":
        assert attempts[0] - float(failed_write.read_text("utf-8")) >= 300
    head = merged.read_text("utf-8")
    assert land.repo.git("rev-list", "--count", head, "--", "work-1.txt") == "1"
    assert not land.repo.git("log", head, "--format=%s", "--", "work-2.txt")
    assert (land.repo.bin / "merge-order.jsonl").read_text("utf-8").splitlines() == [json.dumps(f"fix/{item}")]
    assert (land.repo.bin / "created-recovery-pr").read_text("utf-8").splitlines() == ["created"]
    if os.name != "nt":
        assert sum("The disk is full; Forge waits" in a for a in _notices(notices)) == int(fault != "none")


@pytest.mark.parametrize("seconds, memory", [(2, False), (320, False), (320, True)],
                         ids=["short-load", "long-load", "long-memory"])
def test_8_long_machine_pressure_sends_wait_and_admission_notices(land, fake_clock, seconds, memory):
    machine_cores(land.repo, 4, system_count=64)
    item, _ = make_work(land.repo, "Busy fix")
    notices = _install_notifier(land)
    code = f"import os, time\nstart = time.monotonic()\nwaiting = lambda: time.monotonic() - start < {seconds}\n"
    if memory:
        code += ("from forge import machine\nos.getloadavg = lambda: (0.0,) * 3\n"
                 "machine.memory = lambda: dict(total_bytes=16_000_000_000,"
                 " available_bytes=0 if waiting() else 8_000_000_000)")
    else:
        code += "os.getloadavg = lambda: (6.0 if waiting() else 0.0,) * 3"
    stub_load(land.repo, code)
    done = land.repo.forge("work", item)
    assert done.returncode == 0, done.stdout + done.stderr
    assert ("memory" if memory else BUSY) in done.stdout
    if os.name != "nt":
        sent = _notices(notices)
        assert len(sent) == (2 if seconds > 300 else 0), sent
        if sent:
            assert any("waits for the machine load to fall" in text for text in sent[0])
            assert any("starts" in text for text in sent[1])
