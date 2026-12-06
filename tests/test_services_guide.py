"""Init, sync and work deliver the services list prompt contract."""
import pytest

from conftest import ROOT
from test_setup import _fresh_client
from test_worker import calls, install_claude
from guide_text import guide_with_references

STORY = "FORGE-SERVICES-1"


@pytest.mark.platform
@pytest.mark.parametrize("setup", ["new init"], ids=["new init"])
def test_3_the_guides_name_the_services_list(repo, gh, tmp_path, setup):
    log = install_claude(repo)
    client, made = _fresh_client(repo, gh, tmp_path)
    assert made.returncode == 0, made.stdout + made.stderr

    started = repo.forge("fix", "start", "Check services guidance", "--done",
                         "The services guidance is delivered", "--kind", "mechanical", cwd=client)
    assert started.returncode == 0, started.stdout + started.stderr
    client = client.parent / f"{client.name}-fix-check-services-guidance"
    config = client / "forge.toml"
    config.write_text(config.read_text("utf-8").replace(
        'workers = "split"', 'workers = "claude"').replace(
        'workers = "codex"', 'workers = "claude"'), "utf-8")
    repo.git("add", "-A", cwd=client)
    repo.git("commit", "--allow-empty", "-q", "-m", "Use the current services guidance", cwd=client)
    worked = repo.forge("work", "check-services-guidance", cwd=client)
    assert worked.returncode == 0, worked.stdout + worked.stderr

    for host in (".claude", ".codex"):
        skill = client / host / "skills/forge/SKILL.md"
        guide = guide_with_references(skill)
        reference = skill.with_name("prototype-reference.md").read_text("utf-8")
        deploy_setup = reference.split("## Mainline Deploy\n", 1)[1].split("\n## ", 1)[0]
        top = " ".join(deploy_setup.split())
        for instruction in (
            "Our deploy platform reads `services.toml` at the repo root",
            "When a client repo has a Dockerfile and no `services.toml`, write it before the first deployment the owner asks for",
            "one service per Dockerfile the app runs",
            "the port from its `EXPOSE` line and the health path from the code",
            "Show it to the owner and ask with options: confirm it, or change a service's exposure",
            "Then merge it in a fix",
            "the list does not hold it",
        ):
            assert instruction in top, (host, instruction)
        assert ("10. When the repo has a Dockerfile, write `services.toml` as the [deploy rules]"
                "(SKILL.md#mainline-deploy) in the guide say, get the human's confirmation, "
                "and add it to the adoption fix.") in " ".join(guide.split())

    brief = " ".join(calls(log)[-1]["brief"].split())
    for instruction in (
        # MCP paths now join the existing service changes that require a list update.
        "when a change adds, moves or removes a Dockerfile, or changes a service's port, health path or start command or MCP path, update `services.toml` in the same change",
        "Close refuses a `services.toml` that names a Dockerfile the branch does not have",
        'exactly one service with `expose = "main"`',
        "In a repo without `services.toml`, do not create one: the coordinator writes the first list with the owner's confirmation",
    ):
        assert instruction in brief, instruction
    # Conventions are installed with Forge; the worker receives this directory.
    deploy = " ".join((ROOT / "src/forge/templates/conventions/deploy.md").read_text("utf-8").split())
    for instruction in ("`services.toml`", "`main`", "`subdomain`", "`internal`",
                        "Exactly one service is `main`", "One release builds every service",
                        "a rollback rolls them all back", "choose its main subdomain; the list does not hold it"):
        assert instruction in deploy, instruction
