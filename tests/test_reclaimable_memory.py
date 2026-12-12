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
