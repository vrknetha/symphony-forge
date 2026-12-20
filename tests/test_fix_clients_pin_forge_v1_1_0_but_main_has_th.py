"""The installed release matches the release this repo pins."""

import tomllib
from pathlib import Path

from conftest import source_version


STORY = "FIX-CLIENTS-PIN-FORGE-V1-1-0-BUT-MAIN-HAS-TH"
ROOT = Path(__file__).resolve().parents[1]


def test_1_forge_version_is_1_2_1_everywhere_it_is_recorded(repo):
    assert repo.forge("--version").stdout.split()[-1] == f"v{source_version()}"
    assert tomllib.loads((ROOT / "forge.toml").read_text(encoding="utf-8"))["version"] == f"v{source_version()}"
