"""Shipped output, including src/forge/story.py's renderer, needs no collector edit."""

import json
import shutil
import sys
from pathlib import Path

import conftest
import pytest
from guide_text import client_guide
from test_setup import PLAIN_ENGLISH, ROLE_FILES

STORY = "FORGE-SPLIT-1"

ROOT = Path(__file__).resolve().parents[1]
# Each shipped file sync copies as it is, with the file it copies. Old contract: pinned sha256
# hashes of the whole output, so every skill edit broke this test and two edits conflicted here.
# New contract: sync writes these byte for byte from their source, whatever the source says.
SOURCES = {
    **{f"{host}/{rel}": source for host in (".claude", ".codex") for rel, source in {
        "skills/forge/standards.md": "src/forge/standards.md",
        "skills/forge/migrate-skill.md": "src/forge/templates/migrate-skill.md",
        "skills/forge/plan-reference.md": "src/forge/templates/plan-reference.md",
        "skills/forge/run-reference.md": "src/forge/templates/run-reference.md",
        "skills/forge/close-reference.md": "src/forge/templates/close-reference.md",
        "skills/forge/settings-reference.md": "src/forge/templates/settings-reference.md",
        "skills/forge/slow-ci-reference.md": "src/forge/templates/slow-ci-reference.md",
        "skills/forge/prototype-reference.md": "src/forge/templates/prototype-reference.md",
        "skills/forge/adopt-reference.md": "src/forge/templates/adopt-reference.md",
        "skills/forge/fde.md": ".codex/skills/forge/fde.md",
        "skills/app-baseline/SKILL.md": ".codex/skills/app-baseline/SKILL.md",
        "skills/database/SKILL.md": "src/forge/templates/skills/database/SKILL.md",
        "skills/agents/SKILL.md": "src/forge/templates/skills/agents/SKILL.md",
        "skills/playwright-tests/SKILL.md": "src/forge/templates/skills/playwright-tests/SKILL.md",
        "skills/test-audit/NOTICE.md": ".codex/skills/test-audit/NOTICE.md",
        "skills/test-audit/SKILL.md": ".codex/skills/test-audit/SKILL.md",
        **{f"skills/simplified-technical-english/{name}":
           f"src/forge/templates/skills/simplified-technical-english/{name}" for name in PLAIN_ENGLISH},
    }.items()},
    ".claude/skills/remote-approval/SKILL.md": ".claude/skills/remote-approval/SKILL.md",
    ".forge/records-only/action.yml": "src/forge/templates/records-only-action.yml",
    ".forge/design/support.js": "src/forge/templates/design/support.js",
    ".forge/design/ui-checks.js": "src/forge/templates/design/ui-checks.js",
    ".forge/design/render-check.mjs": "src/forge/templates/design/render-check.mjs",
    ".forge/design/render-check.d.mts": "src/forge/templates/design/render-check.d.mts",
}
# The new contract includes every support file in the pinned design skills, for both hosts.
SOURCES.update({f"{host}/skills/{path.relative_to(ROOT / 'src/forge/templates/skills').as_posix()}":
                path.relative_to(ROOT).as_posix()
                for name in ("impeccable", "emil-design-eng", "security-audit")
                for path in (ROOT / "src/forge/templates/skills" / name).rglob("*") if path.is_file()
                for host in (".claude", ".codex")})
# Built from code rather than copied: keep their output paths in the sync contract.
GENERATED = {"plain": {".gitattributes", ".gitignore", ".forge/hooks.sh", ".forge/review-tests.py", ".claude/settings.json", ".codex/hooks.json",
                       ".codex/config.toml", ".agents/skills.json", ".agents/hooks.json",
                       ".github/workflows/forge.yml", ".github/workflows/forge-nightly-fallback.yml",
                       ".github/workflows/forge-review.yml",
                       ".github/actions/forge-setup/action.yml", "git-hook/pre-commit",
                       "git-hook/pre-push", *ROLE_FILES}}
GENERATED["claude_node"] = GENERATED["plain"] | {"CLAUDE.md"}


@pytest.mark.parametrize("case", ["plain", "claude_node"])
@pytest.mark.platform
def test_3_sync_keeps_previous_output_and_gathers_new_owner(repo, case, tmp_path):
    repo.git("checkout", "-q", "-b", "fix/sync-compatibility")
    # Exercise this checkout's sync, rather than routing to a historical release.
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\ntest = "echo ok"\n'
                             'checks = ["tests", "forge-pr-check"]\n')
    if case == "claude_node":
        repo.write("CLAUDE.md", "# Team notes\n")
        repo.write("package.json", json.dumps({"engines": {"node": "20"}}))
        repo.write(".nvmrc", "20\n")
    result = repo.forge("sync")
    assert result.returncode == 0, result.stderr
    paths = [line.removeprefix("Wrote ") for line in result.stdout.splitlines()
             if line.startswith("Wrote ")]
    hooks = Path(repo.git("rev-parse", "--path-format=absolute", "--git-path", "hooks"))
    files = {**{path: repo.path / path for path in paths},
             **{f"git-hook/{name}": hooks / name for name in ("pre-commit", "pre-push")}}
    expected = {path: (ROOT / source).read_bytes() for path, source in SOURCES.items()}
    expected.update({f"{host}/skills/forge/SKILL.md": client_guide().encode("utf-8")
                     for host in (".claude", ".codex")})
    assert set(files) == {"AGENTS.md", *expected, *GENERATED[case]}
    for path, content in expected.items():
        assert files[path].read_bytes() == content, path
    agents = (ROOT / "src/forge/templates/adapters/AGENTS.md").read_text(encoding="utf-8")
    # The team's CLAUDE.md line moves into AGENTS.md after Forge's block, and CLAUDE.md goes.
    moved = "\n# Team notes\n" if case == "claude_node" else ""
    assert files["AGENTS.md"].read_text(encoding="utf-8") == (
        f"<!-- forge:begin -->\n{agents.rstrip()}\n<!-- forge:end -->\n{moved}")
    if case != "plain":
        return

    package = tmp_path / "package" / "forge"
    shutil.copytree(ROOT / "src" / "forge", package)
    for rel in (".codex/skills/forge/fde.md", ".codex/skills/app-baseline/SKILL.md",
                ".codex/skills/test-audit/SKILL.md",
                ".codex/skills/test-audit/NOTICE.md",
                ".claude/skills/remote-approval/SKILL.md"):
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, target)
    launcher = repo.bin / "forge"
    launcher.write_text(conftest.FORGE_SHIM.format(python=sys.executable,
                                                  src=str(package.parent)), encoding="utf-8")
    before = {rel: file.read_bytes() for rel, file in files.items()}
    (package / "new_ship.py").write_text(
        'def ships(top, cfg):\n    return {"docs/new-owner.md": "Shipped by its owner.\\n"}\n',
        encoding="utf-8")
    second = repo.forge("sync")
    assert second.returncode == 0, second.stderr
    assert "Wrote docs/new-owner.md" in second.stdout
    assert (repo.path / "docs/new-owner.md").read_bytes() == b"Shipped by its owner.\n"
    assert before == {rel: file.read_bytes() for rel, file in files.items()}
