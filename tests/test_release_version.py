"""Release preparation keeps install and sync pins together."""

import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from conftest import REAL_UV


STORY = "FIX-RELEASE-1216"
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.platform
def test_1_release_preparation_generates_matching_pins(repo):
    before = _copy_release_checkout(repo)
    repo.enable_sdks()
    refresh = ("--python", "3.11", "python", "scripts/refresh-release-pins.py")
    commands = [refresh, ("forge", "sync")]

    def uv(*args, succeeds=True):
        result = subprocess.run([REAL_UV, "run", "--frozen", *args], cwd=repo.path, capture_output=True,
                                text=True, encoding="utf-8", timeout=240)
        if not succeeds:
            assert result.returncode != 0, result.stdout
            return result.stderr
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    def read(name):
        return (repo.path / name).read_text(encoding="utf-8")

    def packages():
        return {package["name"]: package for package in tomllib.loads(read("uv.lock"))["package"]}

    uv(*refresh)
    assert {name: (repo.path / name).read_bytes() for name in before} == before

    version = "91.82.73"
    tag = f"v{version}"
    repo.write("src/forge/__init__.py", re.sub(
        r'(?m)^__version__ = "[^"]+"', f'__version__ = "{version}"', read("src/forge/__init__.py")))
    repo.write(f"src/forge/release-notes/{tag}.md", NOTE.replace("v9.9.9", tag))

    # A duplicate in the last file must refuse the bump before writing earlier pins.
    guide = "docs/guide.md"
    example = next(line for line in read(guide).splitlines() if line.startswith("uv tool install symphony-forge=="))
    duplicate = repo.write(guide, read(guide) + f"\n{example}\n").read_bytes()
    refused = uv(*refresh, succeeds=False)
    assert guide in refused and "found 2" in refused
    assert {name: (repo.path / name).read_bytes() for name in before if name != "src/forge/__init__.py"} == {
        name: duplicate if name == guide else content
        for name, content in before.items() if name != "src/forge/__init__.py"
    }
    (repo.path / guide).write_bytes(before[guide])

    unrelated = packages()
    unrelated.pop("symphonyforge")
    for args in commands:
        uv(*args)

    assert uv("forge", "--version").split()[-1] == tag
    assert "version" in tomllib.loads(read("pyproject.toml"))["project"]["dynamic"]
    assert tomllib.loads(read("forge.toml"))["version"] == tag
    assert f"FORGE_VERSION={version}\n" in read("scripts/install-mac.sh")
    assert f"$ForgeVersion = '{version}'" in read("scripts/install-windows.ps1")
    assert f"uv tool install symphony-forge=={version}" in read("docs/guide.md")
    assert f"[{tag} release notes](src/forge/release-notes/{tag}.md)" in read("README.md")
    assert json.loads(read("src/forge/mod/.claude-plugin/plugin.json"))["version"] == version
    marketplace = json.loads(read(".claude-plugin/marketplace.json"))
    entry = next(plugin for plugin in marketplace["plugins"] if plugin["name"] == "symphony-forge")
    assert entry["version"] == version
    assert entry["source"]["ref"] == tag
    assert f"symphony-forge=={version}" in read(".forge/hooks.sh")
    assert f"Forge {tag}" in read(".github/workflows/forge.yml")
    assert f'dependencies = ["symphonyforge=={version}"]' in read("companions/legacy-shim/pyproject.toml")
    lock = packages()
    assert lock.pop("symphonyforge")["version"] == version
    assert lock == unrelated
    for name, content in before.items():
        if name.startswith(("src/forge/release-notes/", "tests/fixtures/adopted-")):
            assert (repo.path / name).read_bytes() == content, name

    prepared = {name: (repo.path / name).read_bytes() for name in before}
    for args in commands:
        uv(*args)
    assert {name: (repo.path / name).read_bytes() for name in prepared} == prepared


def _copy_release_checkout(repo):
    paths = repo.git("ls-files", cwd=ROOT).splitlines()
    before = {}
    for name in paths:
        source = ROOT / name
        if source.is_file():
            target = repo.path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            before[name] = source.read_bytes()
    # uv may drop the dynamic version from the working lock on an unfrozen run.
    before["uv.lock"] = repo.git("show", "HEAD:uv.lock", cwd=ROOT).encode("utf-8") + b"\n"
    (repo.path / "uv.lock").write_bytes(before["uv.lock"])
    repo.git("checkout", "-qb", "fix/release-sync")
    return before


@pytest.mark.platform
def test_2_release_checkout_generated_files_match_sync(repo):
    before = _copy_release_checkout(repo)
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    written = [line.removeprefix("Wrote ") for line in synced.stdout.splitlines()
               if line.startswith("Wrote ")]
    stale = [name for name in written if before.get(name) != (repo.path / name).read_bytes()]
    assert not stale, f"Run forge sync and commit its generated files: {stale}"


CHECK = ROOT / ".github/release-notes-check.py"
NOTE = "# Forge v9.9.9\n\n## What changes for client repos\n\n- A change. Nothing to do.\n"


def _check(folder, tag, commit):
    return subprocess.run([sys.executable, str(CHECK), tag, commit], cwd=folder, capture_output=True,
                          text=True, encoding="utf-8")


def test_3_the_release_ships_notes_an_agent_can_act_on(repo, tmp_path):
    version = repo.forge("--version").stdout.split()[-1].removeprefix("v")
    folder = ROOT / "src/forge/release-notes"
    assert (folder / f"v{version}.md").is_file(), f"Release v{version} has no notes file"
    earlier: set[str] = set()
    for path in sorted(folder.glob("v*.md"), key=lambda p: tuple(map(int, p.stem[1:].split(".")))):
        lines = path.read_text(encoding="utf-8").splitlines()
        assert lines[0] == f"# Forge {path.stem}", path.name
        headings = [line for line in lines if line.startswith("#")][1:]
        names = ["## What changes for client repos", "## Known issues", "## Fixed known issues"]
        assert headings == [name for name in names if name in headings], (path.name, headings)
        assert headings[0] == names[0], path.name
        sections: dict[str, list[str]] = {}
        for line in lines[1:]:
            if line.startswith("##"):
                sections[line] = []
            elif line.startswith("- "):
                sections[next(reversed(sections))].append(line)
        assert sections[names[0]], f"{path.name} has no change"
        titles = [re.match(r"- \*\*(.+?)\*\*", line) for line in sections.get(names[1], [])]
        for line, title in zip(sections.get(names[1], []), titles):
            assert title and "Workaround:" in line, f"{path.name}: {line[:60]}"
        found = {title[1] for title in titles if title}
        assert not found & earlier and len(found) == len(titles), f"{path.name}: duplicate title"
        for line in sections.get(names[2], []):
            assert re.match(r"- \*\*(.+?)\*\*", line)[1] in earlier, f"{path.name}: {line[:60]}"
        earlier |= found

    # The release check, in a temporary repo whose force-include names an agent skill.
    work = tmp_path / "release"
    work.mkdir()
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@example.com"),
                 ("config", "user.name", "T")):
        repo.git(*args, cwd=work)

    def commit(message, files):
        for name, text in files.items():
            target = work / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        repo.git("add", "-A", cwd=work)
        repo.git("commit", "-q", "-m", message, cwd=work)
        return repo.git("rev-parse", "HEAD", cwd=work)

    commit("Start", {"pyproject.toml": '[tool.hatch.build.targets.wheel.force-include]\n'
                                       '".codex/skills/x/SKILL.md" = "forge/x.md"\n',
                     "src/forge/app.py": "a\n", ".codex/skills/x/SKILL.md": "s\n"})
    notes = commit("Notes", {"src/forge/__init__.py": "v\n", "src/forge/release-notes/v9.9.9.md": NOTE})
    passed = _check(work, "v9.9.9", notes)
    assert passed.returncode == 0 and f"Release v9.9.9 notes cover {notes[:7]}." in passed.stdout, passed.stderr
    missing = _check(work, "v9.9.8", notes)
    assert missing.returncode == 1
    assert "Release v9.9.8 has no notes file src/forge/release-notes/v9.9.8.md." in missing.stdout + missing.stderr
    late = commit("Change the app", {"src/forge/app.py": "b\n"})
    refused = _check(work, "v9.9.9", late)
    assert refused.returncode == 1
    assert f"Shipped Forge files changed after the notes of v9.9.9: {late[:7]} Change the app." in (
        refused.stdout + refused.stderr)
    repo.git("reset", "-q", "--hard", notes, cwd=work)
    skill = commit("Change the skill", {".codex/skills/x/SKILL.md": "t\n"})
    skilled = _check(work, "v9.9.9", skill)
    assert skilled.returncode == 1 and "changed after the notes" in skilled.stdout + skilled.stderr


def test_4_package_for_release_selects_distribution_by_version():
    # Run in a subprocess so test_rules.py's no-direct-forge-import rule stays intact.
    code = (
        "import json; from forge.state.settings import LEGACY_PACKAGE, PACKAGE, PACKAGE_RENAMED_AT, "
        "package_for_release; "
        "cases = ['1.2.67', 'v1.2.67', '1.2.67.post1', '1.2.68', 'v1.2.68', '1.2.69', 'v2.0.0', "
        "'not-a-version', '']; "
        "print(json.dumps({'package': PACKAGE, 'legacy': LEGACY_PACKAGE, "
        "'renamed_at': list(PACKAGE_RENAMED_AT), "
        "'results': {c: package_for_release(c) for c in cases}}))"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
    data = json.loads(out.stdout)
    assert data["package"] == "symphonyforge"
    assert data["legacy"] == "symphony-forge"
    assert data["renamed_at"] == [1, 2, 68]
    assert data["results"] == {
        "1.2.67": "symphony-forge",
        "v1.2.67": "symphony-forge",
        "1.2.67.post1": "symphony-forge",
        "1.2.68": "symphonyforge",
        "v1.2.68": "symphonyforge",
        "1.2.69": "symphonyforge",
        "v2.0.0": "symphonyforge",
        "not-a-version": "symphonyforge",
        "": "symphonyforge",
    }
