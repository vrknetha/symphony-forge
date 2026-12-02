"""SSH setup tells the developer where Codex builds run."""
import os

import pytest

from ssh_host import machine
from test_host_setup import _clone, _repo, _setup, sdk_data  # noqa: F401

pytestmark = [pytest.mark.platform, pytest.mark.skipif(os.name == "nt", reason="the test machine runs shell scripts")]

STORY = "FIX-217"


def test_1_ssh_setup_says_build_rounds_still_run_on_the_laptop(repo, monkeypatch, sdk_data):
    _repo(repo, monkeypatch, sdk_data)
    host = machine(repo)
    host.sign_in()
    _setup(repo, "--host", "devbox")
    host.trust(str(_clone(host)))

    done = _setup(repo, "--host", "devbox")

    assert done.returncode == 0, done.stderr
    assert "Codex build rounds do not run there yet. They still run on this laptop." in done.stdout
