"""The next Forge release exposes the changes clients need to pin."""

import tomllib
from pathlib import Path

from conftest import source_version


STORY = "FIX-CLIENTS-PIN-FORGE-V1-0-2-BUT-MAIN-HAS-28"
ROOT = Path(__file__).resolve().parents[1]


def test_1_release_command_and_repo_pin_are_v1_2_1(repo):
    assert repo.forge("--version").stdout.split()[-1] == f"v{source_version()}"
    assert tomllib.loads((ROOT / "forge.toml").read_text(encoding="utf-8"))["version"] == f"v{source_version()}"
