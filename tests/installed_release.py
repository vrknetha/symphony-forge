"""Shared wheel installation for tests that run the packaged Forge release."""

import os
import subprocess
import sys

import pytest

from conftest import REAL_UV, ROOT


@pytest.fixture(scope="module")
def installed_target_release(tmp_path_factory):
    """Build and install the target core wheel, and build its UI wheel into a local feed."""
    if REAL_UV is None:
        pytest.skip("real uv is required to build the target wheel and local companion feed")
    root = tmp_path_factory.mktemp("target-wheel")
    feed, site = root / "feed", root / "site"
    feed.mkdir()
    site.mkdir()
    for project in (ROOT, ROOT / "companions/ui"):
        built = subprocess.run(
            [REAL_UV, "build", "--wheel", "--out-dir", str(feed)], cwd=project,
            capture_output=True, text=True, encoding="utf-8", timeout=180,
        )
        assert built.returncode == 0, built.stdout + built.stderr
    [core_wheel] = feed.glob("symphony_forge-*.whl")
    version = core_wheel.name.split("-", 2)[1]
    ui_wheels = list(feed.glob(f"symphony_forge_ui-{version}-*.whl"))
    assert ui_wheels, f"the local feed has no UI companion for {version}"
    environment = {**os.environ, "UV_NO_INDEX": "1", "UV_FIND_LINKS": str(feed)}
    installed = subprocess.run(
        [REAL_UV, "pip", "install", "--python", sys.executable, "--target", str(site),
         "--no-deps", "--only-binary", ":all:", f"symphony-forge=={version}"],
        env=environment, capture_output=True, text=True, encoding="utf-8", timeout=180,
    )
    assert installed.returncode == 0, installed.stdout + installed.stderr
    assert (site / "forge" / "cli.py").is_file()
    uv_cache = subprocess.check_output([REAL_UV, "cache", "dir"], text=True, timeout=30).strip()
    tool_dir, tool_bin = root / "uv-tools", root / "uv-bin"
    tool_env = {
        **os.environ,
        "UV_CACHE_DIR": uv_cache,
        "UV_TOOL_DIR": str(tool_dir),
        "UV_TOOL_BIN_DIR": str(tool_bin),
    }
    tool_installed = subprocess.run(
        [REAL_UV, "tool", "install", "--python", sys.executable, "--find-links", str(feed),
         str(core_wheel)],
        env=tool_env, capture_output=True, text=True, encoding="utf-8", timeout=180,
    )
    assert tool_installed.returncode == 0, tool_installed.stdout + tool_installed.stderr
    return {"feed": feed, "site": site, "bin": tool_bin, "version": f"v{version}"}
