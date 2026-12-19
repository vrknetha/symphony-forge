"""A developer's forge.local.toml can override boxes to ssh or off for that clone only."""
import os

import pytest

from ssh_host import machine
from test_codex_worker import sdk_data  # noqa: F401 -- pytest fixture imported for test_1
from test_host_setup import _clone, _env, _setup

pytestmark = [pytest.mark.platform, pytest.mark.skipif(os.name == "nt", reason="the test machine runs shell scripts")]

STORY = "local-boxes-override"


def test_1_local_boxes_overrides_shared_setting_for_one_clone(repo, monkeypatch, sdk_data):
    _env(repo, monkeypatch, sdk_data)
    version = repo.forge("--version").stdout.split()[-1]
    base_settings = f'version = "{version}"\nrepo = "client"\n'
    repo.write("forge.toml", base_settings + 'boxes = "off"\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "-qm", "Keep boxes off in shared settings")
    repo.git("push", "-q", "origin", "main")
    other = repo.path.parent / "other"
    repo.git("clone", "-q", str(repo.path.parent / "remote.git"), str(other))

    host = machine(repo)
    host.sign_in()

    # Opt this clone into SSH via forge.local.toml before checking the other clone.
    (repo.path / "forge.local.toml").write_text('boxes = "ssh"\n', encoding="utf-8")

    # Shared forge.toml is off, so the other clone stays off and names both ways to opt in.
    other_refused = repo.forge("lanes", "--box", "setup", "--host", "devbox", cwd=other)
    assert other_refused.returncode == 1
    assert 'This repo\'s forge.toml has boxes = "off"' in other_refused.stderr
    assert 'forge.local.toml' in other_refused.stderr
    assert host.calls() == []

    # Setting boxes = "ssh" in forge.local.toml opts this clone into SSH without editing forge.toml.
    first = _setup(repo, "--host", "devbox")
    host.trust(str(_clone(host)))
    done = _setup(repo, "--host", "devbox")
    assert done.returncode == 0, first.stderr + done.stderr
    assert repo.git("status", "--porcelain", "--untracked-files=no") == ""

    # Setting boxes = "off" in forge.local.toml overrides shared boxes = "ssh" and names forge.local.toml.
    repo.write("forge.toml", base_settings + 'boxes = "ssh"\n')
    (repo.path / "forge.local.toml").write_text('boxes = "off"\n', encoding="utf-8")
    local_refused = _setup(repo, "--host", "devbox")
    assert local_refused.returncode == 1
    assert 'This clone\'s forge.local.toml has boxes = "off"' in local_refused.stderr
    assert 'set boxes = "ssh" in forge.local.toml' in local_refused.stderr

    # Invalid boxes values in forge.local.toml are refused.
    (repo.path / "forge.local.toml").write_text('boxes = "bogus"\n', encoding="utf-8")
    bad = _setup(repo, "--host", "devbox")
    assert bad.returncode == 1
    assert "forge.local.toml is not usable: boxes must be one of off, ssh." in bad.stderr

    (repo.path / "forge.local.toml").write_text('boxes = "aws"\n', encoding="utf-8")
    wrong_provider = _setup(repo, "--host", "devbox")
    assert wrong_provider.returncode == 1
    assert 'Provider "aws" does not support boxes.' in wrong_provider.stderr
