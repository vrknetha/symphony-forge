"""A client receives the same app baseline in both agent hosts."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

import conftest
from installed_release import uv_no_index_config

STORY = "FIX-APP-BASELINE"
ROOT = Path(__file__).resolve().parents[1]
# This package-byte contract remains distinct from the init/sync guidance test.
BASELINE_SHA256 = "c467f9c3418742d8c943faae882e50dcc7624e6e2667ed9a0d8b60f659498201"


@pytest.mark.platform
def test_1_installed_sync_ships_app_baseline_to_both_agents(repo, tmp_path):
    repo.enable_sdks()
    # Each package must run its own installed Forge, without the outer checkout's PYTHONPATH.
    # Pin the intended text so a shared source and package change cannot silently rewrite it.
    source = (ROOT / ".codex/skills/app-baseline/SKILL.md").read_text(
        encoding="utf-8").encode("utf-8")
    assert hashlib.sha256(source).hexdigest() == BASELINE_SHA256
    dist = tmp_path / "dist"
    subprocess.run(["uv", "build", "--wheel", "--sdist", "--out-dir", str(dist), str(ROOT)],
                   check=True, capture_output=True, text=True)
    # Installed copies load the UI skills from the matching companion wheel in a local feed.
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(dist), str(ROOT / "companions/ui")],
                   check=True, capture_output=True, text=True)
    feed = {**os.environ, "XDG_DATA_HOME": str(tmp_path / "data"), "LOCALAPPDATA": str(tmp_path / "data"),
            "UV_CONFIG_FILE": uv_no_index_config(tmp_path),
            "PATH": str(Path(conftest.REAL_UV).parent) + os.pathsep + os.environ["PATH"], "UV_FIND_LINKS": str(dist)}

    repo.git("checkout", "-q", "-b", "fix/app-baseline")
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\ntest = "true"\n')
    packages = (next(dist.glob("symphony_forge-*.whl")), next(dist.glob("*.tar.gz")), ROOT)
    for kind, package in zip(("wheel", "sdist", "editable"), packages):
        env = tmp_path / kind
        subprocess.run(["uv", "venv", "--python", f"{sys.version_info.major}.{sys.version_info.minor}",
                        str(env)], check=True, capture_output=True, text=True)
        python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        forge = env / ("Scripts/forge.exe" if os.name == "nt" else "bin/forge")
        install = ["uv", "pip", "install", "--python", str(python), "--no-deps"]
        if kind == "editable":
            install.append("--editable")
        subprocess.run([*install, str(package)], check=True, capture_output=True, text=True)
        for host in (".claude", ".codex"):
            (repo.path / host / "skills/app-baseline/SKILL.md").unlink(missing_ok=True)
        synced = subprocess.run([str(forge), "sync"], cwd=repo.path,
                                capture_output=True, text=True, env=feed)
        assert synced.returncode == 0, synced.stderr
        for host in (".claude", ".codex"):
            target = repo.path / host / "skills/app-baseline/SKILL.md"
            assert target.read_bytes() == source, (kind, host)
