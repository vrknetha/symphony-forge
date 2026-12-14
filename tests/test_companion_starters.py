"""Exercise the installed Forge commands with and without a starter wheel feed."""
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from conftest import IDLE_MACHINE
from test_close import env  # noqa: F401 - reuse the configured client and service stubs
from test_proto_signoff import SOL_HIGH, _client, _decision

ROOT = Path(__file__).resolve().parents[1]
STORY = "FORGE-COMPANIONS-1"
pytestmark = pytest.mark.platform


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    top = tmp_path_factory.mktemp("installed-forge")
    dist = top / "wheels"
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(dist)], cwd=ROOT,
                   check=True, capture_output=True, timeout=120)
    [core] = dist.glob("symphony_forge-[0-9]*.whl")
    with zipfile.ZipFile(core) as archive:
        assert "forge/feature_remove.py" in archive.namelist()
        assert "forge/workflows/feature_remove.py" in archive.namelist()
        assert not any(name.startswith(("forge/templates/starter/", "forge/templates/feature/",
                                        "forge/feature_", "forge/workflows/feature_"))
                       and name not in {"forge/feature_remove.py", "forge/workflows/feature_remove.py",
                                        "forge/workflows/feature_fields.py"}
                       for name in archive.namelist())
        assert "forge/templates/skills/impeccable/SKILL.md" not in archive.namelist()
    return install_core(top, core), dist


def install_core(top, core):
    venv = top / "venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, timeout=120)
    scripts = venv / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")
    subprocess.run([str(python), "-m", "pip", "install", "--no-index", "--no-deps", str(core)],
                   check=True, capture_output=True, timeout=120)
    return scripts


@pytest.fixture(scope="module")
def companion_feed(installed):
    _, dist = installed
    for source in (ROOT / "companions/starters", ROOT / "companions/ui"):
        subprocess.run(["uv", "build", "--wheel", "--out-dir", str(dist)], cwd=source,
                       check=True, capture_output=True, timeout=120)
    [starters] = dist.glob("symphony_forge_starters-*.whl")
    [ui] = dist.glob("symphony_forge_ui-*.whl")
    with zipfile.ZipFile(starters) as archive:
        assert "symphony_forge_starters/templates/starter/package.json" in archive.namelist()
        assert "symphony_forge_starters/templates/feature/kinds.toml" in archive.namelist()
    with zipfile.ZipFile(ui) as archive:
        assert "symphony_forge_ui/templates/skills/impeccable/SKILL.md" in archive.namelist()
    return dist


@pytest.fixture
def wheel_command(installed, tmp_path, monkeypatch):
    scripts, _ = installed
    return installed_command(scripts, tmp_path, monkeypatch)


def installed_command(scripts, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(scripts) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    uv_config = tmp_path / "uv-offline.toml"
    uv_config.write_text("no-index = true\n", encoding="utf-8")
    monkeypatch.setenv("UV_NO_CACHE", "1")
    monkeypatch.delenv("UV_FIND_LINKS", raising=False)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    executable = scripts / ("forge.exe" if os.name == "nt" else "forge")

    def run(*args, cwd=tmp_path, input=""):
        return subprocess.run([str(executable), *args], cwd=cwd, input=input,
                              env={**os.environ, "UV_CONFIG_FILE": str(uv_config)},
                              capture_output=True, text=True, encoding="utf-8", timeout=240)

    return run


@pytest.mark.parametrize("flow", ["close", "canvas-signoff"])
def test_3_core_closes_work_offline(flow, repo, request, monkeypatch, tmp_path):
    if flow == "canvas-signoff":
        run = request.getfixturevalue("wheel_command")
        dist = request.getfixturevalue("companion_feed")
        fix, answers, queue = _client(repo, tmp_path, monkeypatch, working_build=False)
        created = run("decision", "new", "client-signoff", cwd=fix)
        assert created.returncode == 0, created.stdout + created.stderr
        _decision(fix, answers)
        rel = "apps/api/src/app.module.ts"
        original = (ROOT / "src/forge/templates/starter" / rel).read_bytes()
        path = fix / rel
        path.parent.mkdir(parents=True)
        monkeypatch.setenv("UV_FIND_LINKS", str(dist))
        path.write_bytes(original + b"\n// An app change.\n")
        repo.git("add", rel, cwd=fix)
        repo.git("commit", "-qm", "Change the app shell", cwd=fix)
        args = ("decision", "accept", "client-signoff", "--by", "Ravi")
        rejected = run(*args, cwd=fix)
        assert "Canvas sign-off cannot include app code" in rejected.stderr
        assert "forge decision new prototype-plan" in rejected.stderr
        monkeypatch.delenv("UV_FIND_LINKS")
        path.write_bytes(original)
        repo.git("add", rel, cwd=fix)
        repo.git("commit", "-qm", "Restore the original app shell", cwd=fix)
        queue.write_text(json.dumps([{"say": SOL_HIGH,
                                     "report": {"review_status": "scoped-clean", "findings": []}}]))
        accepted = run(*args, cwd=fix)
        assert accepted.returncode == 0, accepted.stdout + accepted.stderr
        return

    env = request.getfixturevalue("env")
    config = env.repo.path / "forge.toml"
    env.commit(env.repo.path, "forge.toml",
               'repo = "client"\nstage = "prototype"\n' + config.read_text("utf-8"))
    env.repo.git("push", "-q", "origin", "main")
    env.approve_working_build()
    landing = tmp_path / "landing"
    env.repo.git("clone", "-q", env.repo.git("remote", "get-url", "origin"), str(landing))
    setup = env.repo.forge("fix", "start", "Install client hooks",
                          "--done", "The client has Forge hooks", "--kind", "mechanical")
    assert setup.returncode == 0, setup.stdout + setup.stderr
    where = Path(setup.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    synced = env.repo.forge("sync", cwd=where)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    env.repo.git("add", "-A", cwd=where)
    env.repo.git("commit", "-qm", "Install client hooks", cwd=where)
    env.repo.git("pull", "-q", "--ff-only", str(where), "HEAD", cwd=landing)
    env.repo.git("push", "-q", "origin", "main", cwd=landing)
    env.repo.git("pull", "-q", "--ff-only")
    run = request.getfixturevalue("wheel_command")
    help_result = run("--help")
    assert help_result.returncode == 0 and "init" in help_result.stdout
    assert "--starter" in run("init", "--help").stdout
    assert run("--version").stdout.startswith("forge v")
    # Give the installed command the same idle machine as the source command.
    (tmp_path / "sitecustomize.py").write_text(
        "import os\nif hasattr(os, 'getloadavg'):\n    os.getloadavg = lambda: (0.0, 0.0, 0.0)\n"
        + IDLE_MACHINE, encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setattr(env.repo, "forge", lambda *args, cwd=None, input="":
                        run(*args, cwd=cwd or env.repo.path, input=input))
    for start in (env.start_task, env.start_fix):
        item, _ = start()
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
    assert not (tmp_path / "data/forge/companions").exists()


def test_2_starters_install_on_use_and_generate_features_offline(
        repo, gh, wheel_command, companion_feed, monkeypatch, tmp_path):
    run = wheel_command
    dist = companion_feed
    client, remote = tmp_path / "client", tmp_path / "client.git"
    repo.git("init", "-q", "-b", "main", str(client))
    repo.git("init", "-q", "--bare", "-b", "main", str(remote))
    args = ("init", "--actions", "no", "--starter", "react")
    invalid = run(*args, cwd=client)
    assert invalid.returncode != 0 and "origin" in invalid.stderr
    assert not (tmp_path / "data/forge/companions").exists()

    repo.git("remote", "add", "origin", "https://example.invalid/team/client", cwd=client)
    invalid = run(*args, cwd=client)
    assert invalid.returncode != 0 and "GitHub" in invalid.stderr
    assert not (tmp_path / "data/forge/companions").exists()

    repo.git("remote", "set-url", "origin", str(remote), cwd=client)
    missing = run(*args, cwd=client)
    assert missing.returncode != 0 and "symphony-forge-starters==" in missing.stderr
    assert "run the command again" in missing.stderr
    assert sorted(path.name for path in client.iterdir()) == [".git"]

    gh.respond("api", stdout="{}")
    gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", exit=1,
               stdout='{"message":"Branch not protected","status":"404"}')
    monkeypatch.setenv("UV_FIND_LINKS", str(dist))
    initialized = run(*args, cwd=client)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    assert (client / "apps/api/src/app.module.ts").is_file()

    monkeypatch.delenv("UV_FIND_LINKS")
    built = run("task", "feature", "customers", "--one", "customer", "--field", "name:text", cwd=client)
    assert built.returncode == 0, built.stdout + built.stderr
    assert (client / "apps/api/prisma/schema/customers.prisma").is_file()
