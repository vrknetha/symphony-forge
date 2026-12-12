"""Upgrade to the installed release while a real read holds a machine lane.

Test-audit: protects upgrade completion without reinstalling a live release and
repairs an older published task record in the same upgrade. The installed
board must also show tokens from a pull request merged before the upgrade.
Existing board cases cannot catch data lost in this journey. Use the real
commands and the historical GitHub edge, with no production seam.
"""

import json
import os
import re
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest

from types import SimpleNamespace

from claude_plugin_stub import _claude, _state
from conftest import ROOT, Repo
from guide_text import release_appendix
from test_close import CLEAN, body, env  # noqa: F401
from test_fix_agent_runs_wait_in_line import _other_repo, _until
from test_board_after_upgrade import NOW, History
from test_first_start_survives_history_changes import (
    assert_rewritten_published_task_start, prepare_rewritten_published_task,
)
from test_lanes_agents import finish, hold_agents, start
from test_recorded_wait_and_resume_times import start_tracked_fix
from test_story import worktree
from test_subagent_roles import _settings
from test_board_server import (
    assert_released_history, assert_released_http, capture_board, get, live,
    released_story_and_fix,
)
from test_upgrade_command import MARK, assert_ready, ours, unsynced_up, up as upgrade  # noqa: F401

STORY = "upgrade-no-install-no-refusal"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("adopted", [False], ids=["new"])
def test_1_upgrade_to_installed_release_continues_during_runs(
        upgrade, tmp_path, adopted, monkeypatch):
    history = History(upgrade, monkeypatch, adopted=False)
    merged_url = "https://github.com/acme/shop/pull/321"
    history.prs.append({
        "number": 321, "state": "MERGED", "headRefName": "old-archive",
        "title": "Keep an archive", "url": merged_url,
        "mergedAt": (NOW - timedelta(days=1)).isoformat(),
        "body": "## How it went\n\nBuild tokens: input 1,000 (cached 250), output 250\n",
    })
    published_item, started_at = prepare_rewritten_published_task(history)
    release_clock = "2026-11-20T12:00:00+00:00"
    with monkeypatch.context() as fixture_time:
        fixture_time.setenv("FORGE_NOW", release_clock)
        doc, tag = released_story_and_fix(
            upgrade.repo, monkeypatch, key="ARCHIVE", tag="v9.0.0")
        approved_plan = subprocess.check_output(
            ["git", "show", f"{tag}:plans/ARCHIVE.md"], cwd=upgrade.repo.path)
        assert approved_plan.decode("utf-8") == doc
        full, trimmed = capture_board(upgrade.repo, tmp_path / "before-upgrade")
        before = assert_released_history(full, "ARCHIVE", tag)
        assert assert_released_history(trimmed, "ARCHIVE", tag) == before

    release = upgrade.repo.forge("--version").stdout.split()[-1]
    settings = re.sub(r'^version = ".*"', 'version = "v1.0.0"', upgrade.toml(), count=1, flags=re.M)
    settings = re.sub(r"^test_place = .*\n", "", settings, flags=re.M)
    rule = "Leave the required change tests to pull request CI."
    old_agents = "\n".join(line for line in upgrade.show("AGENTS.md", "main").splitlines()
                           if rule not in line)
    upgrade.on_main("AGENTS.md", old_agents + "\n")
    diagnostics = [f".claude/agents/{name}.md" for name in ("debugger", "security", "performance")]
    for path in diagnostics:
        previous = upgrade.show(path, "main").replace('model: "claude-sonnet-5-5"', 'model: "claude-opus-5-5"')
        assert 'model: "claude-opus-5-5"' in previous
        upgrade.on_main(path, previous + "\n")
    settings = ('models.grill.claude = { model = "opus", effort = "medium" }\n'
                'models.explore.codex = { model = "gpt-6-luna", effort = "high" }\n' + settings)
    upgrade.on_main("forge.toml", settings)
    app_inputs = {"apps/mobile/package.json": '{"dependencies":{"expo":"*"}}',
                  "apps/ios/App.swift": "struct App {}"}
    for path, content in app_inputs.items():
        upgrade.on_main(path, content)
    other = _other_repo(tmp_path, upgrade.repo.bin)
    hold_agents(upgrade.env)
    # Hold only the other repo's reader, not this upgrade's review service.
    review = Path(os.environ["AUTOREVIEW"])
    shutil.copyfile(review.with_name("autoreview-real"), review)
    processes = []
    try:
        reader, output = start(other.path, tmp_path / "read", other, "read", "SHOP")
        processes.append(reader)
        marker = upgrade.repo.bin / f"started-{worktree(other, 'story/SHOP').name}"
        _until(lambda: reader.poll() is not None or marker.exists(), "the reader")
        assert reader.poll() is None, output.read_text("utf-8")

        reviews_before = upgrade.env.review_calls()
        if adopted:
            result = upgrade.run(release)
        else:
            # Upgrade runs the new release's sync, which moves Forge's old plugin.
            plugins = SimpleNamespace(bin=tmp_path / "claude-plugins")
            plugins.bin.mkdir()
            _claude(plugins, markets=[{"name": "forge", "source": "github", "repo": "knacklabs/symphony-forge"}],
                    plugins=[{"id": "forge@forge", "version": "1.2.55", "scope": "user", "enabled": True}])
            with monkeypatch.context() as local:
                local.setenv("PATH", f"{plugins.bin}{os.pathsep}{os.environ['PATH']}")
                result = upgrade.run(release)
            assert [row["id"] for row in _state(plugins)["plugins"]] == ["symphony-forge@symphony-forge"]
            assert [row["name"] for row in _state(plugins)["markets"]] == ["symphony-forge"]

        name = "upgrade-forge-to-" + release.replace(".", "-")
        assert_ready(upgrade, result, ours(upgrade, installed=False, release=release, name=name),
                     release=release, name=name)
        assert ('For GitHub merge protection settings, follow the "GitHub merge protection" '
                'section in .claude/skills/forge/SKILL.md or .codex/skills/forge/SKILL.md.') in result.stdout
        # A missing snapshot input would send generated skills to model review.
        assert upgrade.env.review_calls() == reviews_before
        for path, content in app_inputs.items():
            assert upgrade.show(path, f"fix/{name}") == content
        commit = upgrade.repo.git("log", "-1", "--format=%H", "--grep", f"^Upgrade Forge to {release}$",
                                  f"fix/{name}")
        for host in (".claude", ".codex"):
            for skill in ("animate", "animate-expo", "write-swift"):
                assert f"name: {skill}" in upgrade.show(f"{host}/skills/{skill}/SKILL.md", commit)
        workflows = ".github/workflows"
        tests_workflow = upgrade.show(f"{workflows}/forge.yml", f"fix/{name}")
        review_workflow = upgrade.show(f"{workflows}/forge-review.yml", f"fix/{name}")
        assert "pull_request_target:" not in tests_workflow
        assert "  merge_group:" in tests_workflow
        assert "  workflow_run:" in review_workflow
        assert "  review-merge-group:" in review_workflow
        # The release fixture appends its marker to the source template. Both hosts
        # must receive that whole release template, including the marker.
        template = (ROOT / "src/forge/templates/skill.md").read_text(encoding="utf-8")
        assert "## GitHub merge protection" in template
        expected = (template + f"\n<!-- {MARK} {release} -->\n").strip() + release_appendix().rstrip("\n")
        for host in (".claude", ".codex"):
            folder = f"fix/{name}:{host}/skills/forge"
            guide = upgrade.repo.git("show", f"{folder}/SKILL.md")
            assert guide == expected
            assert "Use `forge next --offline` for local runner status and saved owner stops." in guide
            assert "Use plain `forge next` for current GitHub status." in guide
            assert "](prototype-reference.md#mainline-deploy)" in guide
            deployment = upgrade.repo.git("show", f"{folder}/prototype-reference.md")
            assert "## Mainline Deploy\n" in deployment
            assert "Deploy dev, and wait until dev reports healthy" in deployment
        for path in diagnostics:
            front = upgrade.show(path, f"fix/{name}").split("---", 2)[1].splitlines()
            assert 'model: "claude-sonnet-5-5"' in front and 'effort: "high"' in front, path
        expected_settings = settings.replace('version = "v1.0.0"', f'version = "{release}"', 1)
        assert upgrade.show("forge.toml", f"fix/{name}") == expected_settings.rstrip("\n")
        assert rule in upgrade.show("AGENTS.md", f"fix/{name}")
        assert _settings(worktree(upgrade.repo, f"fix/{name}"), "explorer") == (
            ("gpt-6-luna", "high"), ("claude-haiku-5-5", "high"))
        assert not [call for call in upgrade.uv() if call["args"][:2] == ["tool", "install"]]
        assert reader.poll() is None, "Upgrade must leave the other repo's run alone"
    finally:
        finish(upgrade.repo, processes)
    assert all(process.returncode == 0 for process in processes)
    assert_rewritten_published_task_start(history, published_item, started_at)

    # Audit: this is the same release journey, now through the first fix after
    # landing the upgrade. A fresh setup cannot catch loss of coverage here.
    landed = upgrade.repo.git("rev-parse", f"fix/{name}")
    upgrade.repo.git("--git-dir", str(tmp_path / "remote.git"), "update-ref", "refs/heads/main", landed)
    upgrade.repo.git("pull", "-q", "--ff-only", "origin", "main")
    installed = upgrade.tmp / "releases" / release / "forge"
    assert installed.is_file()
    installed_repo = Repo(upgrade.repo.path, installed.parent)
    with monkeypatch.context() as fixture_time:
        fixture_time.setenv("FORGE_NOW", release_clock)
        full, trimmed = capture_board(installed_repo, tmp_path / "after-upgrade")
        assert assert_released_history(full, "ARCHIVE", tag) == before
        assert assert_released_history(trimmed, "ARCHIVE", tag) == before
        with live(upgrade.repo, command=installed) as url:
            assert assert_released_http(url, "ARCHIVE", tag, approved_plan) == before
            status, _, data = get(url, "/board.json?page=insights")
            assert status == 200
            groups = json.loads(data)["team"]["heaviest_merges"]["groups"]
            tokens_by_url = {row["url"]: row["tokens"] for group in groups for row in group["rows"]}
            assert tokens_by_url.get(merged_url) == 1250
    item, _ = start_tracked_fix(upgrade.env, "after-upgrade")
    upgrade.env.open_pr("")
    upgrade.env.reviews(CLEAN)
    closed = upgrade.env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "Human touches: 0\n" in body(upgrade.env.gh_calls("pr", "edit")[-1])
