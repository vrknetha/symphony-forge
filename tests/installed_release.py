"""Shared wheel installation for tests that run the packaged Forge release."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

from conftest import REAL_UV, ROOT


def uv_no_index_config(directory: Path) -> str:
    """Write a uv config file that disables package index lookups and return its path."""
    directory.mkdir(parents=True, exist_ok=True)
    config = directory / "uv-no-index.toml"
    config.write_text("no-index = true\n", encoding="utf-8")
    return str(config)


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
    environment = {**os.environ, "UV_CONFIG_FILE": uv_no_index_config(root), "UV_FIND_LINKS": str(feed)}
    installed = subprocess.run(
        [REAL_UV, "pip", "install", "--python", sys.executable, "--target", str(site),
         "--no-deps", "--only-binary", ":all:", f"symphony-forge=={version}"],
        env=environment, capture_output=True, text=True, encoding="utf-8", timeout=180,
    )
    assert installed.returncode == 0, installed.stdout + installed.stderr
    assert (site / "forge" / "cli.py").is_file()
    return {"feed": feed, "site": site, "version": f"v{version}"}
