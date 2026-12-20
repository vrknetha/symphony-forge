"""Check the Windows process creation flags sent by the real Forge command."""

STORY = "FIX-ON-WINDOWS-THE-BACKGROUND-RUNNER-OPENS-A"


def test_1_background_runner_starts_without_a_console_window(repo, monkeypatch):
    repo.write("forge.toml", "")
    monkeypatch.delenv("FORGE_NO_RUNNER")
    shim = repo.bin / "forge"
    entry = "from forge.cli import main"
    shim.write_text(shim.read_text("utf-8").replace(entry, """
import subprocess
from types import SimpleNamespace
from forge.workflows import runner_env

# Simulate Windows only at the runner launch boundary. Git and paths use the host OS.
runner_env.os = SimpleNamespace(name="nt", environ=os.environ)
subprocess.CREATE_NO_WINDOW = 0x08000000
subprocess.CREATE_NEW_PROCESS_GROUP = 0x00000200
subprocess.DETACHED_PROCESS = 0x00000008
real_popen = subprocess.Popen

def capture_runner(args, *positional, **kwargs):
    if any("from forge.runner import main" in arg for arg in args):
        print(f"Runner creation flags: {kwargs['creationflags']:#010x}")
        return
    return real_popen(args, *positional, **kwargs)

subprocess.Popen = capture_runner
""" + entry), "utf-8")

    result = repo.forge("lanes")

    assert result.returncode == 0, result.stderr
    assert "Runner creation flags: 0x08000200" in result.stdout, result.stdout
