"""A worker waits for enough usable physical memory on its own machine."""
import sys

import pytest

from conftest import IDLE_MACHINE, _install
from test_close import env  # noqa: F401  # pytest fixture
from test_fix_agent_runs_wait_in_line import _until
from test_lanes_agents import finish, hold_agents, start
from test_machine_memory_budget import publish
from test_runs_wait_for_machine_load import client
from test_story import worktree

pytestmark = pytest.mark.platform
STORY = "the-machine-check-uses-only-the-free-and"


def test_1_work_waits_below_the_floor_and_starts_with_reclaimable_memory(env, tmp_path):
    repo = client(env, tmp_path)
    item = "use-available-memory"
    made = repo.forge("fix", "start", "Use available memory", "--kind", "backend",
                      "--done", "Work starts when enough memory is available")
    assert made.returncode == 0, made.stderr
    folder = worktree(repo, "fix/" + item).name
    hold_agents(env)
    ready = tmp_path / "cache-ready"
    shim = repo.bin / "forge"
    source = shim.read_text("utf-8").replace(IDLE_MACHINE, "")
    probe = f"from pathlib import Path\nready = Path({ready.as_posix()!r})\n"
    if sys.platform == "darwin":
        _install(repo.bin, "sysctl", f"#!{sys.executable}\nprint(16000000000)\n")
        _install(repo.bin, "vm_stat", f"#!{sys.executable}\n" + probe + """
print("Mach Virtual Memory Statistics: (page size of 16384 bytes)")
print("Pages free: 30000.")
print("Pages inactive: 50000.")
print("Pages speculative: 10000.")
print("Pages purgeable: 10000." if ready.exists() else "Pages purgeable: 5000.")
""")
    elif sys.platform == "linux":
        probe += """
read = Path.read_text
def read_system(path, *args, **kwargs):
    if str(path) == "/proc/meminfo":
        return (ready.parent / "meminfo").read_text()
    if str(path) == "/proc/self/cgroup":
        return "0::/jobs/worker"
    if str(path) == "/sys/fs/cgroup/jobs/memory.max":
        return "8589934592"
    if str(path) == "/sys/fs/cgroup/jobs/memory.current":
        return "7516192768"
    if str(path) == "/sys/fs/cgroup/jobs/memory.stat":
        return "inactive_file 1073741824" if ready.exists() else "inactive_file 0"
    if str(path).startswith("/sys/fs/cgroup/"):
        raise FileNotFoundError(path)
    return read(path, *args, **kwargs)
Path.read_text = read_system
"""
    else:
        probe += """
import ctypes
def physical_memory(pointer):
    pointer._obj.total = 16000000000
    pointer._obj.available = 1700000000 if ready.exists() else 1400000000
    pointer._obj.page_available = 8000000000
    return 1
ctypes.windll.kernel32.GlobalMemoryStatusEx = physical_memory
"""
    shim.write_text(source.replace("from forge.cli import main", probe + "from forge.cli import main"), "utf-8")
    if sys.platform == "linux":
        # The kernel estimate takes precedence. Older kernels include shared memory in Cached.
        info = tmp_path / "meminfo"
        raw = ("MemTotal: 33554432 kB\nMemFree: 524288 kB\nCached: 786432 kB\n"
               "Buffers: 131072 kB\nSReclaimable: 262144 kB\nShmem: 131072 kB\n")
        ready.touch()
        for fields, free in [(raw + "MemAvailable: 524288 kB\n", "0.5"), (raw, "1.6")]:
            publish(info, fields)
            result = repo.forge("doctor")
            assert f"Memory: {free} GB free, floor 1.5 GB." in result.stdout, result.stdout
        publish(info, raw + "MemAvailable: 8388608 kB\n")
        ready.unlink()
    marker = repo.bin / f"started-{folder}"
    process, output = start(repo.path, tmp_path / "held", repo, "work", item)
    try:
        _until(lambda: "waiting for memory" in output.read_text("utf-8") or marker.exists()
               or process.poll() is not None, "the memory decision")
        assert "waiting for memory" in output.read_text("utf-8"), output.read_text("utf-8")
        assert not marker.exists()
        ready.touch()
        _until(lambda: marker.exists() or process.poll() is not None, "the worker to start")
        assert marker.exists(), output.read_text("utf-8")
    finally:
        ready.touch()
        finish(repo, [process])
    assert process.returncode == 0, output.read_text("utf-8")


def test_2_macos_memory_uses_kernel_memorystatus_level(env, tmp_path):
    import json

    repo = client(env, tmp_path)
    item = "macos-memorystatus"
    made = repo.forge("fix", "start", "Use macOS memorystatus level", "--kind", "backend",
                      "--slug", item,
                      "--done", "Work starts when kernel memorystatus_level is above the floor")
    assert made.returncode == 0, made.stderr
    folder = worktree(repo, "fix/" + item).name
    hold_agents(env)
    sysctl_out = tmp_path / "sysctl-out"
    sysctl_args = tmp_path / "sysctl-args"
    total = 17_179_869_184
    vm_available = 16384 * (3800 + 69000 + 1800 + 4)  # ~1.22 GB, below 10% floor (~1.72 GB)
    _install(repo.bin, "sysctl", f"#!{sys.executable}\n"
             "import json, pathlib, sys\n"
             f"pathlib.Path({sysctl_args.as_posix()!r}).write_text(json.dumps(sys.argv[1:]), 'utf-8')\n"
             f"sys.stdout.write(pathlib.Path({sysctl_out.as_posix()!r}).read_text('utf-8'))\n")
    _install(repo.bin, "vm_stat", f"#!{sys.executable}\n"
             "print('Mach Virtual Memory Statistics: (page size of 16384 bytes)')\n"
             "print('Pages free: 3800.')\n"
             "print('Pages inactive: 69000.')\n"
             "print('Pages speculative: 1800.')\n"
             "print('Pages purgeable: 4.')\n")
    shim = repo.bin / "forge"
    source = shim.read_text("utf-8").replace(IDLE_MACHINE, "")
    darwin_shim = (
        "import os, sys\n"
        "from types import SimpleNamespace\n"
        "from forge.workflows import lane_state\n"
        "os.getloadavg = lambda: (0.0, 0.0, 0.0)\n"
        "lane_state.sys = SimpleNamespace(**{**vars(sys), 'platform': 'darwin'})\n"
    )
    shim.write_text(source.replace("from forge.cli import main", darwin_shim + "from forge.cli import main"), "utf-8")

    for raw, expected in [
        (f"{total}\n14\n", total * 14 // 100),  # healthy kernel level (14% > 10% floor)
        (f"{total}\n5\n", vm_available),        # low kernel level (5% < 10% floor) stays below floor
        (f"{total}\n", vm_available),           # single-line sysctl keeps vm_stat reading
        (f"{total}\n999\n", vm_available),      # out-of-range value is ignored
    ]:
        publish(sysctl_out, raw)
        board = repo.forge("board", "--json")
        assert board.returncode == 0, board.stderr
        assert json.loads(board.stdout)["machine"]["memory"] == {
            "total_bytes": total, "available_bytes": expected}
    assert json.loads(sysctl_args.read_text("utf-8")) == ["-i", "-n", "hw.memsize", "kern.memorystatus_level"]

    # End-to-end admission: waits at 5% kernel level, starts at 14% even with vm_stat still at 1.2 GB.
    publish(sysctl_out, f"{total}\n5\n")
    marker = repo.bin / f"started-{folder}"
    process, output = start(repo.path, tmp_path / "held-macos", repo, "work", item)
    try:
        _until(lambda: "waiting for memory" in output.read_text("utf-8") or marker.exists()
               or process.poll() is not None, "the macOS memory wait")
        assert "waiting for memory" in output.read_text("utf-8"), output.read_text("utf-8")
        assert not marker.exists()
        publish(sysctl_out, f"{total}\n14\n")
        _until(lambda: marker.exists() or process.poll() is not None, "the worker to start at 14% level")
        assert marker.exists(), output.read_text("utf-8")
    finally:
        publish(sysctl_out, f"{total}\n50\n")
        finish(repo, [process])
    assert process.returncode == 0, output.read_text("utf-8")
