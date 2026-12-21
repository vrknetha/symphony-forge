"""Full worker briefs keep migration and browser guidance when the work may need it."""
import json
import re
from pathlib import Path

import pytest

from test_app_constitution import _fixture_git
from test_setup import _fresh_client
from test_task import DOC, story
from test_worker import calls, install_claude

STORY = "FORGE-GUIDECUT-1"
RECIPE = "## Moving a Python app off committed API types"


@pytest.mark.platform
def test_2_full_briefs_load_guidance_by_topic(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.path = client
    signoff = "docs/decisions/0001-client-signoff.md"
    repo.write(signoff, "---\nstatus: accepted\n---\n\n# Client sign-off\n")
    repo.git("add", signoff)
    _fixture_git(repo, tmp_path, "commit", "-q", "-m", "Record client sign-off")
    _fixture_git(repo, tmp_path, "push", "-q", "origin", "main")
    log = install_claude(repo)

    def brief(item, folder):
        config = folder / "forge.toml"
        config.write_text(re.sub(r'^workers = ".*"$', 'workers = "claude"',
                                 config.read_text("utf-8"), flags=re.M), encoding="utf-8")
        repo.git("add", "forge.toml", cwd=folder)
        repo.git("commit", "-q", "--allow-empty", "-m", "Use Claude for the worker check", cwd=folder)
        before = len(calls(log))
        worked = repo.forge("work", item, cwd=folder)
        assert worked.returncode == 0, worked.stdout + worked.stderr
        received = calls(log)[before:]
        assert received, item
        return received[-1]["brief"]

    def fix(item, why, done, *kind):
        started = repo.forge("fix", "start", why, "--done", done, *kind, cwd=client)
        assert started.returncode == 0, started.stdout + started.stderr
        folder = Path(re.search(r" in (.+)\n", started.stdout)[1])
        # Declare a unique scope so file-queue ordering lets unrelated brief checks run in sequence.
        record = folder / f".factory/fixes/{item}.json"
        record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "scope": [f"{item}.txt"]}), "utf-8")
        return brief(item, folder)

    mechanical = fix("trim-report-labels", "Trim report labels", "Report labels are shorter",
                     "--kind", "mechanical")
    assert RECIPE not in mechanical and "checkScreen" not in mechanical
    pointer = re.search(r"`([^`\n]+/conventions/testing\.md)`", mechanical.replace("\\", "/"))
    assert pointer
    convention = Path(pointer[1]).read_text("utf-8")
    for rule in ("checkScreen(page, { name:", "On Windows", "Cypress",
                 "Nightly runs all projects", "adopted app", "playwright-tests/SKILL.md"):
        assert rule in convention, rule

    untyped = fix("trim-summary-labels", "Trim summary labels", "Summary labels are shorter")
    browser = fix("trim-results-labels", "Trim results labels", "A Playwright test verifies labels",
                  "--kind", "mechanical")
    move_types = fix("move-committed-api-types-out-of-git", "Move committed API types out of git",
                     "Committed API types stay out of git", "--kind", "mechanical")
    doc = (DOC.replace("`web/board.py`, `web/templates/`", "`src/board.py`")
           .replace("`web/help.py`", "`src/help.py`")
           .replace("`tests/test_help.py`", "`tests/help.spec.ts`")
           .replace("2. Each story has a state sentence.", "2. The API contract is generated.")
           .replace("| The board's routes | 1 |", "| The board's routes | 2 |")
           .replace("`src/**/routes/*`", "`lib/routes.py`")
           .replace("`web/templates/board.html`", "`libs/shared/api-types/openapi.json`"))
    story(repo, doc=doc, approved=doc)

    def part(name):
        started = repo.forge("task", "start", f"BOARD/{name}", cwd=client)
        assert started.returncode == 0, started.stdout + started.stderr
        return brief(f"BOARD/{name}", client.parent / f"client-BOARD-{name}")

    for rendered in (untyped, browser, part("PAGE"), part("HELP")):
        assert "checkScreen(page, { name, path })" in rendered
        assert RECIPE not in rendered
    migration = part("STYLE")
    assert RECIPE in migration and "checkScreen" not in migration
    recipes = {"fix naming API types": move_types, "part covering API contract": part("ROUTES")}
    assert not [case for case, rendered in recipes.items() if RECIPE not in rendered]
