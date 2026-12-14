"""Doctor looks for client design skills where each worker can read them."""
import shutil

import pytest

from conftest import patient
from test_setup import _autoreview, _fresh_client, doctor_sdks, sdk_data  # noqa: F401

STORY = "FORGE-DESIGNSKILLS-1"


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_4_doctor_checks_the_skills_for_each_workers_app(repo, gh, tmp_path, monkeypatch, host,
                                                       doctor_sdks):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.git("switch", "-qc", "fix/design-skills", cwd=client)
    (client / "forge.local.toml").write_text(f'tools = "{host}"\nworkers = "{host}"\n', encoding="utf-8")
    gh.respond("auth", "status")
    _autoreview(tmp_path, monkeypatch)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    claude_config = tmp_path / "claude-config"
    codex_home = tmp_path / "codex-home"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_config))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    manifest = client / "apps/shop/package.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"dependencies":{"react":"*"}}\n', encoding="utf-8")
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr

    repo_skills = client / f".{host}/skills"
    destinations = {"choreograph": claude_config if host == "claude" else codex_home}
    if host == "codex":
        destinations.update({"gestures": home / ".agents", "break-ui": client / ".agents"})
    for name, root in destinations.items():
        target = root / "skills" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        patient(lambda: shutil.move(repo_skills / name, target))
    patient((repo_skills / "animate/SKILL.md").unlink)
    other = "codex" if host == "claude" else "claude"
    assert (client / f".{other}/skills/animate/SKILL.md").is_file()

    result = repo.forge("doctor", cwd=client)
    output = result.stdout + result.stderr
    assert [line for line in output.splitlines() if "required for UI work" in line] == [
        f"- animate is required for UI work but isn't installed where the {host} worker reads skills."
    ], output
    assert f"{host} worker reads skills.\n  Fix: forge doctor --fix" in output
