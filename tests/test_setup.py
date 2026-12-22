"""Setup: forge init, forge sync and forge doctor, and the host hooks they generate.

Each test is named test_<criterion>_<rule> after the spec's acceptance criterion it proves.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from conftest import _install, patient
from test_close import PIN
from test_codex_worker import PIN as SDK_PIN, sdk_data  # noqa: F401


@pytest.fixture
def doctor_sdks(repo, monkeypatch, sdk_data):
    """Healthy driver SDKs for doctor cases that exercise other machine settings."""
    repo.enable_sdks()
    monkeypatch.setenv("XDG_DATA_HOME", str(repo.bin.parent / "data"))
    _install(repo.bin, "doctor-codex", f'#!{sys.executable}\nimport sys\n'
             f'print("codex-cli {SDK_PIN}" if sys.argv[1:] == ["--version"] else "Logged in using ChatGPT")\n')
    program = repo.bin / ("doctor-codex.cmd" if os.name == "nt" else "doctor-codex")
    monkeypatch.setenv("CODEX_BIN", str(program))

# Forge's subagent roles, including the native cold reader, which sync writes for both hosts.
ROLE_FILES = {f"{folder}/{name}{suffix}" for name in (
    "worker", "fixer", "coder", "frontend", "tester", "refactorer", "explorer", "planner", "architect",
    "debugger", "security", "performance", "reader")
    for folder, suffix in ((".codex/agents", ".toml"), (".claude/agents", ".md"))}
# The adapter files the spec lists for both hosts, plus the generated workflow and the
# test-audit skill with its licence notice.
# .gitattributes carries the roadmap's merge rule; .forge/hooks.sh finds forge for the host hooks.
LISTED = {"AGENTS.md", ".gitattributes", ".gitignore", ".forge/hooks.sh", ".forge/review-tests.py", ".forge/records-only/action.yml", ".claude/settings.json", ".claude/skills/forge/SKILL.md",
          ".claude/skills/forge/standards.md", ".codex/skills/forge/standards.md",
          ".claude/skills/app-baseline/SKILL.md", ".codex/skills/app-baseline/SKILL.md",
          ".claude/skills/database/SKILL.md", ".codex/skills/database/SKILL.md",
          ".claude/skills/agents/SKILL.md", ".codex/skills/agents/SKILL.md",
          ".claude/skills/playwright-tests/SKILL.md", ".codex/skills/playwright-tests/SKILL.md",
          ".claude/skills/remote-approval/SKILL.md", ".codex/hooks.json", ".codex/config.toml", ".codex/skills/forge/SKILL.md",
          ".claude/skills/forge/fde.md", ".codex/skills/forge/fde.md", ".github/workflows/forge.yml",
          ".github/workflows/forge-nightly-fallback.yml",
          ".github/workflows/forge-review.yml",
          ".github/actions/forge-setup/action.yml",
          *(f"{host}/skills/test-audit/{name}" for host in (".claude", ".codex")
            for name in ("SKILL.md", "NOTICE.md")), *ROLE_FILES}
LISTED.add(".forge/design/support.js")
LISTED.update((".agents/skills.json", ".agents/hooks.json"))
LISTED.update((".forge/design/ui-checks.js", ".forge/design/render-check.mjs", ".forge/design/render-check.d.mts"))
LISTED.update(f"{host}/skills/forge/{name}-reference.md" for host in (".claude", ".codex")
              for name in ("run", "slow-ci", "prototype", "adopt", "settings", "close", "plan"))
# Init and sync now also deliver the complete pinned design skills to client repos.
LISTED.update(f"{host}/skills/{path.relative_to(source).as_posix()}"
              for source in (Path(__file__).resolve().parents[1] / "src/forge/templates/skills",)
              for name in ("impeccable", "emil-design-eng", "security-audit")
              for path in (source / name).rglob("*") if path.is_file()
              for host in (".claude", ".codex"))
# The old first commit had only Forge docs and config; it now includes deploy files.
SCAFFOLD = {"forge.toml", "Dockerfile", ".dockerignore", "services.toml", "docs/product/BRIEF.md", "docs/product/DISCOVERY.md",
            "docs/specs/README.md", "docs/decisions/README.md", "plans/roadmap.json"}
NO_IMPECCABLE = ("impeccable is required for UI work but isn't installed where the claude "
                 "worker reads skills.\n  Fix: npx skills add pbakaus/impeccable -g\n")
OLD_FORGE_HOOK = "sh -c '\"$(git rev-parse --show-toplevel)/forge\" hook stop_continue || exit 2' || exit 2"


def _executable(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def _version(repo) -> str:
    return repo.forge("--version").stdout.split()[-1]


def _on_a_branch_with_forge_toml(repo) -> None:
    repo.git("checkout", "-q", "-b", "fix/adapters")
    repo.write("forge.toml", f'version = "{_version(repo)}"\ntest = "make check"\n'
                             'checks = ["tests", "forge-pr-check"]\n')


def _hook_commands(top: Path) -> list[tuple[str, str, str]]:
    """(host file, event, command) for every command in the generated host hook files."""
    found = []
    for rel in (".claude/settings.json", ".codex/hooks.json"):
        hooks = json.loads((top / rel).read_text(encoding="utf-8"))["hooks"]
        found += [(rel, event, hook["command"]) for event, groups in hooks.items()
                  for group in groups for hook in group["hooks"]]
    return found


def _hooks_folder(top: Path) -> Path:
    return Path(subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-path", "hooks"],
                               cwd=top, capture_output=True, text=True, check=True).stdout.strip())


def _autoreview(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pin: str = PIN) -> None:
    """An Autoreview helper stamped with this version, where forge doctor and close find it."""
    skill = tmp_path / "autoreview-helper"
    (skill / "scripts").mkdir(parents=True)
    (skill / "scripts" / "autoreview").write_text("", encoding="utf-8")
    (skill / ".upstream-sha").write_text(pin + "\n", encoding="utf-8")
    monkeypatch.setenv("AUTOREVIEW", str(skill / "scripts" / "autoreview"))


def _stub_forge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str = "") -> Path:
    """A forge that hook commands (host and git) find first on PATH. It logs each call and its
    input, and fails the call named by failing. The tests' own forge calls still run the real one."""
    folder, log = tmp_path / "hook-forge", tmp_path / "hook-calls.log"
    folder.mkdir()
    forge = shutil.which("forge")
    assert forge is not None
    version = subprocess.check_output([forge, "--version"], text=True, timeout=60).strip()
    _executable(folder / "forge", f'#!/bin/sh\nif [ "$1" = --version ]; then echo "{version}"; exit; fi\n'
                                  f'{{ echo "$*"; cat; echo; }} >> "{log.as_posix()}"\n'
                                  f'[ "$*" != "{failing}" ]\n')
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("XDG_BIN_HOME", str(folder))  # host hooks put uv's tool folder first
    return log


def _assert_vm_delivery_guides(root: Path) -> None:
    from importlib import metadata
    assert any(req.startswith("watchdog") for req in (metadata.requires("symphony-forge") or ()))
    claude_guide = (root / ".claude/skills/forge/SKILL.md").read_text(encoding="utf-8")
    codex_guide = (root / ".codex/skills/forge/SKILL.md").read_text(encoding="utf-8")
    assert claude_guide == codex_guide
    for phrase in (
        "### Run the coordinator on a VM",
        "git fetch origin",
        "Plain `forge next` wakes the detached runner as it returns",
        "A blocking `forge next --wait` alone cannot start the runner",
        "keep one outstanding `forge next --wait`",
        "`No work is left.`",
        "`forge next --offline`",
        'forge work <item> --note "<answer>"',
    ):
        assert phrase in claude_guide


@pytest.mark.platform
def test_28_sync(repo, tmp_path, monkeypatch):
    """Repos without Husky keep local shims and commit only the generated adapters."""
    sdk_home = tmp_path / "data" / "forge"
    assert not sdk_home.exists()
    _on_a_branch_with_forge_toml(repo)
    repo.write("AGENTS.md", "# Our agents\n\nOur own rules.\n")
    repo.write(".claude/settings.json", json.dumps({
        "permissions": {"allow": ["Bash(ls)"]},
        "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command",
                                                                  "command": "our-guard"}]}],
                  "Stop": [{"hooks": [{"type": "command", "command": OLD_FORGE_HOOK}]}]}}))
    repo.write(".codex/config.toml", 'model = "o3"\n\n[features]\nweb_search = true\n')
    repo.git("add", "-A")
    repo.git("commit", "--allow-empty", "-q", "-m", "Our own files")
    # The repo's own git hooks, from before Forge; each logs its name, arguments and input.
    hooks = _hooks_folder(repo.path)
    ours = tmp_path / "our-hooks.log"
    for name in ("pre-commit", "pre-push"):
        _executable(hooks / name, f'#!/bin/sh\n{{ echo "{name} $*"; cat; }} >> "{ours.as_posix()}"\n')

    first = repo.forge("sync")
    assert first.returncode == 0, first.stderr
    assert (sdk_home / "codex-sdk").is_dir()
    assert (sdk_home / "claude-sdk").is_dir()
    # Exactly the listed adapter files, for both hosts, and nothing else.
    changed = {line.split(None, 1)[1] for line in
               repo.git("status", "--porcelain", "-uall").splitlines()}
    assert changed == LISTED
    for rel in LISTED:
        assert f"Wrote {rel}" in first.stdout
    for shim in ("pre-commit", "pre-push"):
        assert f"exec forge hook {shim}" in (hooks / shim).read_text(encoding="utf-8")

    # The remote-approval skill starts a plainly named Remote Control session in a chosen checkout.
    skill = (repo.path / ".claude/skills/remote-approval/SKILL.md").read_text(encoding="utf-8")
    assert re.search(r'^cd <checkout> && exec claude remote-control --name "<name>"$', skill, re.M)
    assert "no IDs, hashes or branch names" in skill and "under about 30 characters" in skill

    # Both hosts receive identical VM coordinator guidance, watchdog is packaged, and forge.toml stays unchanged.
    _assert_vm_delivery_guides(repo.path)
    assert "forge.toml" not in changed

    # The test workflow handles pull_request safely. The trusted workflow resolves and
    # reviews the exact completed pull request commit.
    workflow = (repo.path / ".github/workflows/forge.yml").read_text(encoding="utf-8")
    tests_job = workflow.split("\n  tests:\n", 1)[1]
    assert '- run: "forge test --change"' in tests_job
    assert "forge hook pr-check" not in workflow
    assert "pull_request_target" not in workflow
    trusted = (repo.path / ".github/workflows/forge-review.yml").read_text(encoding="utf-8")
    assert "workflow_run:" in trusted and "types: [completed]" in trusted
    assert "forge hook pr-check" in trusted
    assert "ref: ${{ github.sha }}" in trusted
    assert "ref: ${{ steps.pull.outputs.head }}" not in trusted

    # A second run changes nothing.
    before = {rel: (repo.path / rel).read_bytes() for rel in LISTED}
    shims = {shim: (hooks / shim).read_bytes() for shim in ("pre-commit", "pre-push")}
    second = repo.forge("sync")
    assert second.returncode == 0, second.stderr
    assert "Nothing to change" in second.stdout
    assert before == {rel: (repo.path / rel).read_bytes() for rel in LISTED}
    assert shims == {shim: (hooks / shim).read_bytes() for shim in ("pre-commit", "pre-push")}

    # Text outside the AGENTS.md block and settings keys that aren't Forge's are kept.
    agents = (repo.path / "AGENTS.md").read_text(encoding="utf-8")
    assert agents.startswith("# Our agents\n\nOur own rules.\n")
    assert agents.count("<!-- forge:begin -->") == agents.count("<!-- forge:end -->") == 1
    settings = json.loads((repo.path / ".claude/settings.json").read_text(encoding="utf-8"))
    # The repo's own allow entry stays; Forge adds the tools its full access means.
    assert settings["permissions"] == {"allow": ["Bash(ls)", "Bash", "Edit", "Write", "WebFetch",
                                                 "WebSearch"]}
    commands = [hook["command"] for groups in settings["hooks"].values() for group in groups
                for hook in group["hooks"]]
    assert "our-guard" in commands
    assert OLD_FORGE_HOOK not in commands and "Stop" not in settings["hooks"]
    # The repo's own Codex settings stay; Codex gets full access and hooks, and the old model pin goes.
    config = tomllib.loads((repo.path / ".codex/config.toml").read_text(encoding="utf-8"))
    # Sync now registers every shipped role with its description, rather than only reader.
    registered = config.pop("agents")
    assert config == {"sandbox_mode": "danger-full-access", "approval_policy": "never",
                      "features": {"web_search": True, "hooks": True}}
    codex_roles = [Path(rel) for rel in ROLE_FILES if rel.startswith(".codex/")]
    assert set(registered) == {path.stem for path in codex_roles}
    for path in codex_roles:
        role = tomllib.loads((repo.path / path).read_text(encoding="utf-8"))
        assert registered[path.stem] == {"config_file": f"agents/{path.name}",
                                         "description": role["description"]}

    # The repo's own git hooks still run first, with the same arguments and input, then Forge's.
    calls = _stub_forge(tmp_path, monkeypatch)
    repo.git("commit", "--allow-empty", "-q", "--allow-empty", "-m", "Checked by both hooks")
    repo.git("push", "-q", "origin", "fix/adapters")
    ran = ours.read_text(encoding="utf-8").splitlines()
    assert ran[0] == "pre-commit " and ran[1].startswith("pre-push origin ")
    [pushed] = [line for line in ran if line.startswith("refs/heads/fix/adapters ")]
    forge_calls = calls.read_text(encoding="utf-8")
    assert forge_calls.startswith(f"hook pre-commit\n\nhook pre-push {ran[1][len('pre-push '):]}\n"
                                  f"{pushed}\n"), forge_calls
    # ... and when one of them fails, so does the commit, before Forge's hook runs.
    _executable(hooks / "pre-commit.pre-forge", "#!/bin/sh\nexit 1\n")
    stopped = subprocess.run(["git", "commit", "--allow-empty", "-q", "--allow-empty", "-m", "Stopped"],
                             cwd=repo.path, capture_output=True, text=True)
    assert stopped.returncode != 0
    assert calls.read_text(encoding="utf-8") == forge_calls


def _fresh_client(repo, gh, tmp_path: Path, *init_args: str) -> tuple[Path, subprocess.CompletedProcess[str]]:
    """A repo with no commits and an empty origin, set up with forge init."""
    client, remote = tmp_path / "client", tmp_path / "client.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(client)], check=True)
    repo.git("remote", "add", "origin", str(remote), cwd=client)
    gh.respond("api", stdout="{}")
    # What GitHub answers for a branch with no protection yet.
    gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", exit=1,
               stdout='{"message":"Branch not protected","status":"404"}')
    if "--actions" not in init_args:
        init_args = ("--actions", "yes", *init_args)
    initialized = repo.forge("init", *init_args, cwd=client)
    if initialized.returncode == 0:
        # Init has installed the required checks; later commands see that protection.
        gh.respond("api", "repos/{owner}/{repo}/branches/main/protection",
                   stdout=json.dumps({"required_status_checks": {
                       "checks": [{"context": "tests"}, {"context": "forge-pr-check"}]}}))
    return client, initialized


@pytest.mark.platform
@pytest.mark.parametrize("case, rows", [
    ("fresh", ()),
    # Claude's mod is optional: absence is advice, rather than a failed doctor check.
    ("missing tool", ()),
    ("version mismatch", ("but this repo pins v0.0.1.",)),
    ("missing hook shims", ("The git hooks that check each commit and push aren't installed.",)),
    ("forge's own repo without git hooks", ("The git hooks that check each commit and push aren't installed.",)),
    ("host hook fails", ("The PreToolUse hook in .claude/settings.json fails with exit code 2",
                         "The PreToolUse hook in .codex/hooks.json fails with exit code 2")),
    # Old contract: an edit not committed yet was a drift row with the fix forge sync. New: doctor
    # holds it back, since forge doctor --fix never overwrites a change made by hand.
    ("adapter drift", (".codex/config.toml has changes not committed yet, so doctor won't "
                       "overwrite it.",)),
    ("remote-approval skill drift",
     (".claude/skills/remote-approval/SKILL.md has changes not committed yet, so doctor won't "
      "overwrite it.",)),
    ("tampered hook command", (".claude/settings.json has changes not committed yet, so doctor "
                               "won't overwrite it.",)),
    ("no checks or test", (
        "forge.toml names no checks, so close has nothing to wait for.\n"
        "  Fix: ask your agent to set checks in forge.toml\n",
        "forge.toml has no test command.\n"
        "  Fix: ask your agent to set test in forge.toml, then run forge sync\n")),
    ("workflow skips test", ("The tests check in .github/workflows/forge.yml does not run "
                             "forge test --change.",)),
    ("codex doesn't trust the project", ()),
    ("no impeccable", (NO_IMPECCABLE,)),
    ("impeccable only for codex", (NO_IMPECCABLE,)),
    ("impeccable only in the repo's .agents", (NO_IMPECCABLE,)),
    ("impeccable in CLAUDE_CONFIG_DIR", ()),
])
def test_29_doctor(repo, gh, tmp_path, monkeypatch, case, rows, doctor_sdks):
    client, init = _fresh_client(repo, gh, tmp_path)
    assert init.returncode == 0, init.stderr
    if case == "fresh":
        _assert_vm_delivery_guides(client)
    toml = client / "forge.toml"
    # These doctor cases exercise Claude workers, including its optional Codex trust advice.
    toml.write_text(toml.read_text(encoding="utf-8").replace(
        'workers = "claude"', 'workers = "claude"' if case in ("missing tool", "codex doesn't trust the project")
        else 'tools = "claude"\nworkers = "claude"', 1), encoding="utf-8")
    if case.startswith("impeccable") or case == "no impeccable":
        # Clients now receive repo copies at init. Global placement still matters in Forge's
        # own repo, which deliberately receives neither skill, so retain these cases there.
        repo.git("checkout", "-q", "-b", "fix/global-design-skills", cwd=client)
        toml.write_text(toml.read_text(encoding="utf-8").replace(
            'repo = "client"', 'repo = "forge-source"'), encoding="utf-8")
        synced = repo.forge("sync", cwd=client)
        assert synced.returncode == 0, synced.stdout + synced.stderr
        for host in (".claude", ".codex"):
            for name in ("impeccable", "emil-design-eng"):
                patient(lambda: shutil.rmtree(client / host / "skills" / name))
    gh.respond("auth", "status")
    _autoreview(tmp_path, monkeypatch)
    home = tmp_path / "home"  # so skills installed on this machine don't count
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    codex_home = tmp_path / "codex"  # the user's Codex config, which records trusted projects
    codex_home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    claude_config = tmp_path / "claude-config"  # $CLAUDE_CONFIG_DIR, read instead of ~/.claude
    if case == "impeccable in CLAUDE_CONFIG_DIR":
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_config))
    else:
        monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    # The old contract checked only impeccable. Both skills now have to be where the configured
    # Claude worker reads them; these cases vary impeccable's location.
    skills = {"no impeccable": None, "impeccable only for codex": codex_home,
              "impeccable only in the repo's .agents": client / ".agents",
              "impeccable in CLAUDE_CONFIG_DIR": claude_config}.get(case, home / ".claude")
    if skills:
        # Doctor also checks the Codex folders when codex is installed on this machine.
        for folder in {skills, *([codex_home] if case == "impeccable in CLAUDE_CONFIG_DIR" else [])}:
            for name in ("impeccable", "emil-design-eng"):
                skill = folder / "skills" / name / "SKILL.md"
                skill.parent.mkdir(parents=True, exist_ok=True)
                skill.write_text(f"---\nname: {name}\n---\n", encoding="utf-8")
    else:
        emil = home / ".claude" / "skills" / "emil-design-eng" / "SKILL.md"
        emil.parent.mkdir(parents=True)
        emil.write_text("---\nname: emil-design-eng\n---\n", encoding="utf-8")
    if case in ("no impeccable", "impeccable only for codex",
                "impeccable only in the repo's .agents", "impeccable in CLAUDE_CONFIG_DIR"):
        # These cases exercise UI skill placement, so the client must have a frontend.
        (client / "web").mkdir()
        (client / "web" / "package.json").write_text('{"name":"web"}\n', encoding="utf-8")
    if case != "codex doesn't trust the project":
        (codex_home / "config.toml").write_text(
            f'[projects.{json.dumps(str(client))}]\ntrust_level = "trusted"\n', encoding="utf-8")
    if case == "missing tool":  # no claude anywhere on PATH, even on a machine that has it
        # Remove only the test's Claude first; keep its gh/forge executables on PATH.
        for name in ("claude", "claude.cmd"):
            patient(lambda: (repo.bin / name).unlink(missing_ok=True))
        monkeypatch.setenv("PATH", os.pathsep.join(
            folder for folder in os.environ["PATH"].split(os.pathsep)
            if not shutil.which("claude", path=folder)))
    else:
        _executable(repo.bin / "claude", "#!/bin/sh\n")
        if os.name == "nt":
            (repo.bin / "claude.cmd").write_text("@exit /b 0\n", encoding="utf-8")
    log = _stub_forge(tmp_path, monkeypatch, "hook deny" if case == "host hook fails" else "")
    edit = {"version mismatch": (r'version = ".*"', 'version = "v0.0.1"'),
            "no checks or test": (r'(?s)test = .*?\nchecks = .*?\n', 'test = ""\nchecks = []\n'),
            "forge's own repo without git hooks": ('repo = "client"', 'repo = "forge-source"'),
            }.get(case)
    if edit:
        toml.write_text(re.sub(*edit, toml.read_text(encoding="utf-8"), count=1), encoding="utf-8")
    if case == "workflow skips test":
        workflow = client / ".github/workflows/forge.yml"
        workflow.write_text(
            workflow.read_text(encoding="utf-8").replace(
                'run: "forge test --change"', 'run: "make check"'),
            encoding="utf-8")
        repo.git("add", ".github/workflows/forge.yml", cwd=client)
        repo.git("-c", f"core.hooksPath={(tmp_path / 'no-hooks').as_posix()}",
                 "commit", "--allow-empty", "-q", "-m", "Break the test workflow", cwd=client)
    if case == "forge's own repo without git hooks":  # the workflow installs Forge from its checkout
        repo.git("checkout", "-q", "-b", "fix/own", cwd=client)  # sync refuses on main
        assert repo.forge("sync", cwd=client).returncode == 0
    if case in ("missing hook shims", "forge's own repo without git hooks"):
        (_hooks_folder(client) / "pre-push").unlink()
    if case == "adapter drift":
        (client / ".codex/config.toml").write_text("[features]\n", encoding="utf-8")
    if case == "remote-approval skill drift":
        (client / ".claude/skills/remote-approval/SKILL.md").write_text("old\n", encoding="utf-8")
    marker = tmp_path / "tampered-hook-ran"
    if case == "tampered hook command":  # a Forge-looking hook that also runs something else
        settings = client / ".claude/settings.json"
        data = json.loads(settings.read_text(encoding="utf-8"))
        data["hooks"]["PreToolUse"][0]["hooks"][0]["command"] = (
            f'forge hook deny; echo ran > "{marker.as_posix()}"')
        settings.write_text(json.dumps(data), encoding="utf-8")

    done = repo.forge("doctor", cwd=client)

    if case == "fresh":
        # A repo just made by forge init: one first commit holding the scaffold and the sync
        # output, pushed, with forge.toml pinned and branch protection applied and reported.
        assert repo.git("rev-list", "--count", "HEAD", cwd=client) == "1"
        assert set(repo.git("ls-tree", "-r", "--name-only", "HEAD", cwd=client).splitlines()) == (
            LISTED | SCAFFOLD)
        assert "refs/heads/main" in repo.git("ls-remote", "origin", cwd=client)
        assert f'version = "{_version(repo)}"' in toml.read_text(encoding="utf-8")
        assert "Branch protection is on for main" in init.stdout
        assert ('For GitHub merge protection settings, follow the "GitHub merge protection" '
                'section in .claude/skills/forge/SKILL.md or .codex/skills/forge/SKILL.md.') in init.stdout
        for host in (".claude", ".codex"):
            guide = (client / host / "skills/forge/SKILL.md").read_text(encoding="utf-8")
            for setting in ("## GitHub merge protection", "Settings → Branches",
                            "Require status checks to pass before merging", "Require merge queue",
                            "Only merge non-failing pull requests",
                            "Require branches to be up to date before merging", "merge_group",
                            "Keep the protections that block bypass enabled",
                            "Repos without Actions use their own required checks",
                            "Enable the queue only after the updated workflows reach the default branch"):
                assert setting in guide, (host, setting)
        # It reads the branch's protection first (a new repo has none), then sets Forge's rule.
        read, call = [args for args in gh.calls() if args[0] == "api"][:2]
        assert read == ["api", "repos/{owner}/{repo}/branches/main/protection"]
        assert call[:4] == ["api", "--method", "PUT", "repos/{owner}/{repo}/branches/main/protection"]
        rule = json.loads(Path(call[call.index("--input") + 1]).read_text(encoding="utf-8"))
        assert rule["required_status_checks"]["checks"] == [{"context": "tests"},
                                                            {"context": "forge-pr-check"}]
        assert rule["required_pull_request_reviews"] is not None and rule["enforce_admins"] is True

        assert done.returncode == 0, done.stdout + done.stderr
        assert done.stdout.startswith("Everything checks out"), done.stdout
        # Shared event and command pairs need one probe; the new prompt event adds one pair.
        calls = log.read_text(encoding="utf-8")
        for hook, count in (("handoff", 1), ("deny", 1), ("approval", 2), ("usage", 1)):
            assert calls.count(f"hook {hook}\n") == count, calls
        assert calls.count("hook context\n") == 2, calls
        for event in ("SessionStart", "PreCompact", "SessionEnd", "PreToolUse",
                      "PostToolUse", "UserPromptSubmit", "SubagentStop"):
            assert calls.count(f'"hook_event_name": "{event}"') == 1, calls
        assert calls.count('"hook_event_name"') == 7
    elif case == "missing tool":
        assert done.returncode == 0, done.stdout + done.stderr
        assert "Warning: Claude Code is missing or older than v2.1.287" in done.stdout
    elif case == "codex doesn't trust the project":
        # With both tools set, reviews use Codex, so missing trust is a failure.
        assert done.returncode == 1, done.stdout + done.stderr
        assert "Codex doesn't trust this project" in done.stdout
        assert (f'add trust_level = "trusted" under [projects.{json.dumps(str(client.resolve()))}] in '
                f'{codex_home / "config.toml"}') in done.stdout
    elif case == "impeccable in CLAUDE_CONFIG_DIR":
        assert done.returncode == 0, done.stdout + done.stderr
        assert done.stdout.startswith("Everything checks out"), done.stdout
    else:
        assert done.returncode == 1
        for row in rows:
            assert row in done.stdout, done.stdout
        if case == "host hook fails":
            # One failed probe still reports both host files above.
            assert log.read_text(encoding="utf-8").count("hook deny\n") == 1
        assert "\n  Fix: " in done.stdout
        assert done.stderr.startswith("forge doctor found ") and done.stderr.endswith(
            " problem(s); each row above gives its fix.\nNext: forge doctor\n"), done.stderr
        if case == "tampered hook command":
            # Doctor never ran it; only the untouched Codex deny hook ran.
            assert not marker.exists()
            assert log.read_text(encoding="utf-8").count("hook deny\n") == 1


@pytest.mark.platform
def test_38_host_hooks_fail_closed(repo, gh, claude_payload, codex_payload, tmp_path, monkeypatch):
    from test_tools_session_hold import Session

    _on_a_branch_with_forge_toml(repo)
    assert repo.forge("sync").returncode == 0
    # Fail inside an executable wrapper: dash must not skip a broken shebang and find a real
    # Forge installation that the hook launcher restores to PATH.
    broken = tmp_path / "broken"
    broken.mkdir()
    _executable(broken / "forge", '#!/bin/sh\nexec /nonexistent/forge-interpreter "$@"\n')
    _executable(broken / "uvx", '#!/bin/sh\nexit 1\n')
    path = [folder for folder in os.environ["PATH"].split(os.pathsep)
            if not (Path(folder) / "forge").is_file()]
    env = {**os.environ, "PATH": os.pathsep.join([str(broken), *path]),
           "XDG_BIN_HOME": str(broken)}  # host hooks put uv's tool folder first on PATH
    tools = {"PreToolUse": ("Bash", {"command": "ls"}),
             "PostToolUse": ("ExitPlanMode", {"plan": "A plan"})}

    commands = _hook_commands(repo.path)
    # Both new PreCompact commands must fail closed when Forge cannot launch.
    assert len(commands) == 12
    assert [(rel, event) for rel, event, _ in commands if event == "UserPromptSubmit"] == [
        (".codex/hooks.json", "UserPromptSubmit")]
    claude_settings = json.loads((repo.path / ".claude/settings.json").read_text(encoding="utf-8"))
    stop_hooks = claude_settings["hooks"]["SubagentStop"][0]["hooks"]
    assert len(stop_hooks) == 1 and stop_hooks[0].get("async") is True
    stop_command = stop_hooks[0]["command"]
    for sample in (
        json.dumps({"session_id": "forge-doctor", "cwd": str(repo.path), "hook_event_name": "SubagentStop"}),
        json.dumps({"session_id": "parent", "agent_id": "unrelated", "cwd": str(repo.path),
                    "hook_event_name": "SubagentStop"}),
        "{not valid json",
    ):
        ok = subprocess.run(["sh", "-c", stop_command], input=sample,
                            cwd=repo.path, capture_output=True, text=True)
        assert ok.returncode == 0 and ok.stdout == "", (sample, ok.returncode, ok.stdout, ok.stderr)
    # Matched pending offer created through Forge commands with an unreadable child transcript
    # exits 0, prints nothing, and leaves the receipt's token counts unknown.
    client, initialized = _fresh_client(repo, gh, tmp_path / "unreadable")
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    client_repo = repo.at(client)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "parent")
    client_repo.write("forge.local.toml", 'workers = "claude"\n')
    started = client_repo.forge("fix", "start", "Unreadable check", "--done", "Usage stays unknown",
                                "--kind", "mechanical")
    assert started.returncode == 0, started.stdout + started.stderr
    client_stop_command = json.loads(
        (client / ".claude/settings.json").read_text(encoding="utf-8")
    )["hooks"]["SubagentStop"][0]["hooks"][0]["command"]
    host = Session(client_repo, tmp_path / "unreadable-host", "claude-session")
    try:
        offered = host.forge("work", "unreadable-check")
        assert offered.returncode == 0, offered.stdout + offered.stderr
        round_num = re.search(r"--round (\d+)", offered.stdout)[1]
        missing_transcript = tmp_path / "does-not-exist.jsonl"
        unreadable = subprocess.run(
            ["sh", "-c", client_stop_command],
            input=json.dumps({
                "hook_event_name": "SubagentStop",
                "session_id": "parent",
                "agent_id": "child-unreadable",
                "cwd": str(client),
                "agent_transcript_path": str(missing_transcript),
            }),
            cwd=client, capture_output=True, text=True,
        )
        assert unreadable.returncode == 0 and unreadable.stdout == "", (unreadable.stdout, unreadable.stderr)
        handed = host.forge("handback", "unreadable-check", "--round", round_num,
                            "--subagent", "child-unreadable", "--text", "Report: Done.")
        assert handed.returncode == 0, handed.stdout + handed.stderr
    finally:
        host.close()
    common = Path(client_repo.git("rev-parse", "--path-format=absolute", "--git-common-dir"))
    receipt_check = subprocess.run(
        [sys.executable, "-c",
         "import json, sys; from pathlib import Path; "
         "from forge import run_usage; from forge.state import event_log; "
         "rows = run_usage.attempts(event_log.history_rows(Path(sys.argv[1])), item='unreadable-check'); "
         "assert len(rows) == 1 and not run_usage.has_usage(rows[0]), rows",
         str(common / "forge")],
        capture_output=True, text=True,
    )
    assert receipt_check.returncode == 0, receipt_check.stdout + receipt_check.stderr
    for lifecycle in ("PreCompact", "SessionEnd"):
        assert sum(event == lifecycle for _, event, _ in commands) == 2
    for rel, event, command in commands:
        build = claude_payload if rel.startswith(".claude") else codex_payload
        tool, tool_input = tools.get(event, (None, None))
        if rel.startswith(".codex") and event == "PostToolUse":
            tool = "request_user_input"
        payload = build(event, tool, tool_input)
        done = subprocess.run(["sh", "-c", command], input=json.dumps(payload), env=env,
                              cwd=repo.path, capture_output=True, text=True)
        assert done.returncode == 2, (rel, event, done.stderr)
