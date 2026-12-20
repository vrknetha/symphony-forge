"""forge sync: the adapter files for Claude Code and Codex, the CI workflow and the git hook shims."""
from __future__ import annotations

import argparse
import tomllib
from forge.workflows import repo_runtime as repo
from forge.workflows import resources
from forge.workflows.sync_output import (
    annotations as annotations,
    Collection as Collection,
    Iterable as Iterable,
    Path as Path,
    Any as Any,
    design_skills as design_skills,
    repo as repo,
    roles as roles,
    commands as commands,
    companion as companion,
    resources as resources,
    sync_helpers as sync_helpers,
    REVIEW_WORKFLOW_PATH as REVIEW_WORKFLOW_PATH,
    WORKFLOW_PATH as WORKFLOW_PATH,
    ACCESS_COMMENT as ACCESS_COMMENT,
    ACCESS_LINE as ACCESS_LINE,
    AGENT_PINS as AGENT_PINS,
    AGENTS as AGENTS,
    BEGIN as BEGIN,
    CODEX_CONFIG as CODEX_CONFIG,
    EARLIER as EARLIER,
    END as END,
    FEATURES as FEATURES,
    FORGE_COMMAND as FORGE_COMMAND,
    FORGE_COMMENTS as FORGE_COMMENTS,
    FULL_ACCESS as FULL_ACCESS,
    PINS as PINS,
    REFUSALS as REFUSALS,
    TABLE as TABLE,
    _access_comment as _access_comment,
    _agents as _agents,
    _block as _block,
    _client_tests_in_ci as _client_tests_in_ci,
    _codex_config as _codex_config,
    _hooks as _hooks,
    _span as _span,
    MERGE_DRIVER as MERGE_DRIVER,
    MERGE_GUIDE_NOTICE as MERGE_GUIDE_NOTICE,
    TEMPLATES as TEMPLATES,
    SOURCE as SOURCE,
    LAUNCHER as LAUNCHER,
    COMPATIBLE_FORGE as COMPATIBLE_FORGE,
    UVX_PIN as UVX_PIN,
    SOURCE_PROJECT as SOURCE_PROJECT,
    CODEX_SESSION_END_TIMEOUT as CODEX_SESSION_END_TIMEOUT,
    EXECUTABLE as EXECUTABLE,
    command as command,
    LAUNCHER_TEXT as LAUNCHER_TEXT,
    launcher as launcher,
    HOSTS as HOSTS,
    shims as shims,
    ROADMAP_RULE as ROADMAP_RULE,
    SPOTTED_RULE as SPOTTED_RULE,
    install_line as install_line,
    read as read,
    write_file as write_file,
    _LOCAL_TEST_CHECKPOINT as _LOCAL_TEST_CHECKPOINT,
    _LOCAL_TEST_DIRECTIVE as _LOCAL_TEST_DIRECTIVE,
    _OPTIONAL_TEST as _OPTIONAL_TEST,
    _TEST_IN_CI as _TEST_IN_CI,
    _warn_local_tests as _warn_local_tests,
    merge_attributes as merge_attributes,
    ignore_local as ignore_local,
    ships as ships,
    merge_roadmap as merge_roadmap,
    merge_hook as merge_hook,
    _synced_text as _synced_text,
    ui_candidates as ui_candidates,
    preflight_ui as preflight_ui,
    files as files,
    synced as synced,
    command_page as command_page,
    differing as differing,
    _client_ci_setup as _client_ci_setup,
    write as write,
    check_guides as check_guides,
    refresh_merged_guides as refresh_merged_guides,
    install_shims as install_shims,
    install_merge_rules as install_merge_rules,
    upgrade_review_models as upgrade_review_models,
    _set_review_value as _set_review_value,
    RULE_ID as RULE_ID,
    _spec_lines as _spec_lines,
    old_spec_lines as old_spec_lines,
    generated_fix_proof as generated_fix_proof,
    synced_changes as synced_changes,
    _MOD as _MOD,
    _FORGE_REPOS as _FORGE_REPOS,
    _from_forge as _from_forge,
    install_mod as install_mod,
)

COMMANDS = [{
    "words": "sync", "run": "sync", "changes_state": True,
    "help": "Write the generated adapter files and git hooks for the pinned version",
    "args": [], "position": 20,
    "listing": "| `forge sync` | Writes the generated files for both hosts, the CI workflow and the git hooks |",
}, {
    "words": "hook merge-roadmap", "run": "merge_hook", "changes_state": False,
    "help": "Merge the roadmap or spotted list for git",
    "args": [((name,), {}) for name in ("base", "ours", "theirs")], "position": 285,
    "listing": "| `forge hook merge-roadmap` | Git's merge rule for the roadmap and spotted list |",
}]


def sync(args: argparse.Namespace) -> None:
    from forge import agent_tools, codex, quicktest, release_notes
    top = repo.root()
    cfg = repo.config(top)
    preflight_ui(cfg)
    settings = top / "forge.toml"
    text = settings.read_bytes().decode("utf-8")
    item = repo.current_branch(top).removeprefix("fix/")
    migrated = []
    upgrading = item.startswith(resources.UPGRADE_PREFIX) and resources.upgrade_made(
        item, repo.read_state(item, top) or {}, cfg["version"])
    if upgrading:
        try:
            edited, migrated = upgrade_review_models(text)
        except ValueError as exc:
            repo.refuse(REFUSALS["cant_merge"], path="forge.toml", problem=str(exc))
        if migrated:
            settings.write_bytes(edited.encode("utf-8"))
            cfg = repo.config(top)
    for driver in agent_tools.setup_routes(cfg):
        if driver.private_sdk and driver.health(reuse=False):
            driver.install_sdk()
    if upgrading and tomllib.loads(repo.git("show", "HEAD:forge.toml", cwd=top)).get("version") != cfg["version"]:
        migrated_note = " Forge changed the Terra review settings to Astra at high effort." if migrated else ""
        print("New repos use GPT-6.3 Astra for Codex work." + migrated_note +
              ' To switch your other Codex settings, set model = "gpt-6.3-astra" and '
              'effort = "medium" in forge.toml. Use effort = "high" for reviews and plan reads.',
              flush=True)
    guide = read(top / ".claude/skills/forge/SKILL.md")
    if cfg.get("repo") == "forge-source" and f"../../../{release_notes.GUIDE}" in guide:
        guide = read(top / release_notes.GUIDE)
    first = "`R-<n>:`" not in guide
    changed = write(top, cfg)
    if cfg.get("repo") == "forge-source":
        page = command_page()
        if read(top / "docs/commands.md") != page:
            repo._work_branch(top)
            write_file(top, "docs/commands.md", page)
            changed.append("docs/commands.md")
    for rel in changed:
        print(f"Wrote {rel}")
    if first:
        lines = old_spec_lines(top)
        if lines:
            print("These spec lines seem to repeat a rule instead of naming its R- ID:")
            print("\n".join(lines))
            print('Next: forge fix start "Specs state each rule once" --done '
                  '"Each VAL, UAT and AC line in docs/specs names the R- rule it checks" --kind mechanical')
    if install_shims(top, cfg):
        print("Installed the git hooks that check each commit and push.")
    elif not changed:
        print(f"Nothing to change: the adapters and git hooks already match Forge {cfg['version']}.")
    if "test_place" not in tomllib.loads(text):
        if repo.test_place(cfg) == "ci":
            print('Forge runs change tests in CI because forge.toml names checks. To run them on this '
                  'machine, write test_place = "local".')
        else:
            missing = 'app test check' if cfg['checks'] else 'checks'
            print(f'Forge runs change tests on this machine because forge.toml names no {missing}. To '
                  'run them in CI, write test_place = "ci".')
    if cfg.get("repo") == "client":
        try:
            old = repo._pin(repo.read_blob(top, f"origin/{repo.default_branch(top)}:forge.toml") or "")
            if old and release_notes._key(str(cfg["version"])) > release_notes._key(old):
                from forge import antigravity

                antigravity.clean_old_data(top)
                print(MERGE_GUIDE_NOTICE)
        except (OSError, ValueError):
            pass
    release_notes.upgrade_notice(top, cfg)
    quicktest.combined_note(top, cfg)  # upgrade runs the new release's sync, so this line comes from it
    quicktest.faster_checks(top)
    codex.preserve_chats(top)  # after every file is written, so a chat problem only warns
