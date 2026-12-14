"""FORGE-RUNNERS-1: forge.toml's runners setting names the CI runner provider; the retired
aws_runners setting and the --aws flag are refused with their replacements."""
from __future__ import annotations

import sys

import pytest

from aws_fakes import aws_calls, install_fake_aws
from test_fix_when_the_installed_forge_differs_from_th import _calls, _uv
from test_upgrade_pending import OLD, _upgrade

STORY = "FORGE-RUNNERS-1"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="AWS runner tests skip on Windows")
ACCOUNT = "123456789012/ap-south-1"


def _next(result) -> str:
    return next(line for line in result.stderr.splitlines() if line.startswith("Next: "))


@pytest.mark.platform
def test_2_retired_runner_names_give_replacements(repo, tmp_path, monkeypatch):
    install_fake_aws(repo.bin)
    version = repo.forge("--version").stdout.split()[-1]
    repo.git("switch", "-q", "-c", "fix/settings")

    # The shared settings reader refuses every aws_runners entry, before anything else runs.
    for retired in (f'aws_runners = "{ACCOUNT}"\n', 'aws_runners = ""\n',
                    f'runners = "aws"\naws_runners = "{ACCOUNT}"\n'):
        text = f'version = "{version}"\n{retired}'
        settings = repo.write("forge.toml", text)
        synced = repo.forge("sync")
        assert synced.returncode != 0, synced.stdout
        assert "aws_runners" in synced.stderr
        assert _next(synced) == ('Next: in a settings fix, remove aws_runners; to use AWS, set runners = "aws" '
                                 'and put its account and region in aws_account = "<12-digit account>/<region>"')
        assert settings.read_text(encoding="utf-8") == text

    # forge lanes refuses the retired flag in both forms, before any provider runs.
    settings = repo.write("forge.toml", f'version = "{version}"\n')
    for args, action in ((("--aws", "setup"), "setup"), (("--aws=status",), "status"),
                         (("--aws", "off"), "off"), (("--aws",), "setup|status|off")):
        refused = repo.forge("lanes", *args)
        assert refused.returncode != 0, refused.stdout
        assert "--aws" in refused.stderr
        assert _next(refused) == f"Next: forge lanes --runners {action}"
    assert settings.read_text(encoding="utf-8") == f'version = "{version}"\n'
    assert aws_calls(repo.bin) == []

    # An older-pinned checkout still hands a command to its own release, which reads its own settings.
    repo.git("switch", "-q", "main")
    monkeypatch.setenv("FORGE_PINNED_RUN", "")
    log = _uv(repo)
    repo.write("forge.toml", f'version = "{OLD}"\naws_runners = "{ACCOUNT}"\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "-q", "-m", "Pin an older Forge")
    repo.git("push", "-q", "origin", "main")
    command = ("fix", "start", "Remove the old runner setting", "--done", "forge.toml has no aws_runners")
    handed = f"Forge {version} is installed, but this repo pins {OLD}, so {OLD} runs through uv.\n"
    for upgrading in (False, True):
        if upgrading:  # an upgrade stopped before its merge: its worktree pins the installed release
            _upgrade(repo, tmp_path, version)
        ran = repo.forge(*command)
        assert ran.returncode == 3, ran.stderr
        assert ran.stderr == handed
        assert _calls(log)[-1]["args"] == ["tool", "run", "--from", f"symphony-forge=={OLD.removeprefix('v')}",
                                          "forge", *command]
    assert aws_calls(repo.bin) == []


@pytest.mark.platform
def test_3_provider_refusals_name_the_unsupported_use(repo):
    from ssh_host import machine
    install_fake_aws(repo.bin)
    repo.enable_codex_sdk()
    host = machine(repo)
    version = repo.forge("--version").stdout.split()[-1]
    for setting, args, use, supported in (
            ('runners = "ssh"', ("--runners", "setup"), "runners", "aws"),
            ('boxes = "aws"', ("--box", "setup", "--host", "devbox"), "boxes", "ssh")):
        repo.write("forge.toml", f'version = "{version}"\n{setting}\n')
        refused = repo.forge("lanes", *args)
        assert refused.returncode != 0, refused.stdout
        name = setting.split('"')[1]
        assert refused.stderr.splitlines()[0] == f'Provider "{name}" does not support {use}.'
        assert _next(refused) == f'Next: in a settings fix, set {use} = "{supported}" or {use} = "off".'
    assert aws_calls(repo.bin) == [] and host.calls() == []

    # A name no provider has keeps the usual choice error.
    repo.write("forge.toml", f'version = "{version}"\nrunners = "gcp"\n')
    unknown = repo.forge("lanes", "--runners", "setup")
    assert "forge.toml is not usable: runners must be one of off, aws." in unknown.stderr
