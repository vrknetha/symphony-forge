"""forge sync moves Forge's own Claude Code plugin from symphony-forge and forge to symphonyforge.

Only Claude Code's plugin CLI is faked; its stub keeps marketplace and install rows, so the
order of writes and what is left after each sync come from the real forge sync.
"""
import json

import pytest

from claude_plugin_stub import NEW, _calls, _claude, _state
from test_setup import _on_a_branch_with_forge_toml

STORY = "FORGE-PLUGIN-1"
pytestmark = pytest.mark.platform

REPLACEMENT = {"id": "symphonyforge@symphonyforge", "version": "9.9.9", "scope": "user", "enabled": True}
OLD_FORGE = {"id": "forge@forge", "version": "1.2.55", "scope": "user", "enabled": True}
OLD_SYMPHONY = {"id": "symphony-forge@symphony-forge", "version": "1.2.67", "scope": "user", "enabled": True}
ADD_URL = ["plugin", "marketplace", "add", "https://github.com/knacklabs/symphonyforge.git"]
ADD = ["plugin", "marketplace", "add", "knacklabs/symphonyforge"]
INSTALL = [["plugin", "marketplace", "update", "symphonyforge"],
           ["plugin", "install", "symphonyforge@symphonyforge", "--scope", "user"]]
CLEANUP_FORGE = [["plugin", "uninstall", "forge@forge", "--scope", "user"],
                 ["plugin", "marketplace", "remove", "forge", "--scope", "user"]]
CLEANUP_SYMPHONY = [["plugin", "uninstall", "symphony-forge@symphony-forge", "--scope", "user"],
                    ["plugin", "marketplace", "remove", "symphony-forge", "--scope", "user"]]
SOURCES = {
    "vrknetha-github": {"source": "github", "repo": "vrknetha/symphony-forge"},
    "knacklabs-github": {"source": "github", "repo": "knacklabs/symphony-forge"},
    "new-github": {"source": "github", "repo": "knacklabs/symphonyforge"},
    "legacy-https": {"source": "git", "url": "https://github.com/knacklabs/symphony-forge.git"},
    "legacy-https-no-suffix": {"source": "git", "url": "https://github.com/vrknetha/symphony-forge"},
}


def _sync(repo):
    before = len(_calls(repo))
    done = repo.forge("sync")
    assert done.returncode == 0, done.stdout + done.stderr
    writes = [args for args in _calls(repo)[before:] if args[:1] == ["plugin"] and "list" not in args]
    return done, writes


@pytest.mark.parametrize("old_name", ["symphony-forge", "forge"])
@pytest.mark.parametrize("case", [*SOURCES, "both-old", "failed-replacement", "other-scope", "project-declared",
                                  "previous-release-files", "unused-old-market", "retry-old-market-remove",
                                  "unused-project-old-market", "renamed-legacy-no-plugin", "renamed-legacy-user-plugin",
                                  "renamed-legacy-project-only", "renamed-legacy-both-scopes",
                                  "renamed-legacy-other-scope", "renamed-legacy-offline",
                                  "renamed-legacy-offline-install", "renamed-legacy-offline-update",
                                  "renamed-legacy-retry-add-fails"])
def test_2_sync_moves_forge_s_own_plugin_to_the_new_name(repo, tmp_path, monkeypatch, old_name, case):
    _on_a_branch_with_forge_toml(repo)
    if case.startswith("renamed-legacy-"):
        # An older Forge installer registered the renamed marketplace under a legacy Forge repo.
        claude_dir = tmp_path / "claude"
        claude_dir.mkdir()
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_dir))
        legacy = {"name": "symphonyforge", **SOURCES["vrknetha-github"]}
        old_install = OLD_SYMPHONY if old_name == "symphony-forge" else OLD_FORGE
        other_new = {"id": "symphonyforge@symphonyforge", "version": "1.2.67", "scope": "project", "enabled": True}
        user_new = {"id": "symphonyforge@symphonyforge", "version": "1.2.67", "scope": "user", "enabled": True}
        if case == "renamed-legacy-project-only":
            legacy["scopes"] = ["project"]
        elif case == "renamed-legacy-both-scopes":
            legacy["scopes"] = ["user", "project"]
        has_user_market = "user" in legacy.get("scopes", ["user"])
        settings_file = claude_dir / "settings.json"
        initial_settings = ({"theme": "dark", "extraKnownMarketplaces": {"symphonyforge": {"source": SOURCES["vrknetha-github"]}}}
                            if has_user_market else {"theme": "dark", "extraKnownMarketplaces": {}})
        settings_file.write_text(json.dumps(initial_settings), encoding="utf-8")
        has_old_pair = case in ("renamed-legacy-user-plugin", "renamed-legacy-offline-install",
                                "renamed-legacy-offline-update")
        plugins = [] if case == "renamed-legacy-no-plugin" else (
            [other_new] if case == "renamed-legacy-other-scope" else [user_new]
        )
        if has_old_pair:
            # Also confirm an older Forge plugin still migrates cleanly alongside the source fix.
            plugins.append(old_install)
        markets = [legacy] + ([{"name": old_name, **SOURCES["vrknetha-github"]}] if has_old_pair else [])
        offline = {"renamed-legacy-offline": "marketplace add",
                   "renamed-legacy-offline-install": "install",
                   "renamed-legacy-offline-update": "update",
                   "renamed-legacy-retry-add-fails": "second marketplace add"}.get(case, False)
        _claude(repo, markets=markets, plugins=plugins, offline=offline)
        done, writes = _sync(repo)
        assert not any(args[:3] == ["plugin", "marketplace", "remove"] and args[3] == "symphonyforge"
                       for args in writes), writes
        assert not list(claude_dir.glob("*.tmp"))
        if case == "renamed-legacy-retry-add-fails":
            assert writes == [ADD, ADD]
            warnings = [line for line in (done.stdout + done.stderr).splitlines() if "Warning:" in line]
            assert len(warnings) == 1 and "run forge sync to retry" in warnings[0], warnings
            assert _state(repo)["markets"] == markets
            assert _state(repo)["plugins"] == plugins
            restored = json.loads(settings_file.read_text(encoding="utf-8"))
            assert restored == {**initial_settings, "concurrent": True}
            return
        if case == "renamed-legacy-offline":
            assert writes == [ADD]
            warnings = [line for line in (done.stdout + done.stderr).splitlines() if "Warning:" in line]
            assert len(warnings) == 1 and "run forge sync to retry" in warnings[0], warnings
            assert _state(repo)["markets"] == markets
            assert _state(repo)["plugins"] == plugins
            assert json.loads(settings_file.read_text(encoding="utf-8")) == initial_settings
            return
        if case == "renamed-legacy-other-scope":
            assert writes == [ADD, ADD, *INSTALL]
            assert _state(repo)["markets"] == [NEW]
            assert _state(repo)["plugins"] == [other_new, REPLACEMENT]
            saved_settings = json.loads(settings_file.read_text(encoding="utf-8"))
            assert saved_settings["theme"] == "dark"
            assert saved_settings["extraKnownMarketplaces"]["symphonyforge"] == {
                "source": {"source": "github", "repo": "knacklabs/symphonyforge"}}
            return
        expected_cleanup = (CLEANUP_SYMPHONY if old_name == "symphony-forge" else CLEANUP_FORGE) \
            if has_old_pair else []
        update = ["plugin", "update", "symphonyforge@symphonyforge", "--scope", "user"]
        if case == "renamed-legacy-offline-update":
            assert writes == [ADD, ADD, INSTALL[0], update]
            warnings = [line for line in (done.stdout + done.stderr).splitlines() if "Warning:" in line]
            assert len(warnings) == 1 and "run forge sync to retry" in warnings[0], warnings
            # The working user plugin stays installed when the replacement download fails.
            assert _state(repo)["plugins"] == plugins
            assert NEW in _state(repo)["markets"]
            assert markets[1] in _state(repo)["markets"]
            state = _state(repo)
            (repo.bin / "claude-state.json").write_text(json.dumps({**state, "offline": False}), encoding="utf-8")
            done, writes = _sync(repo)
            assert "Warning:" not in done.stdout + done.stderr
            assert writes == [INSTALL[0], update, *expected_cleanup]
            assert _state(repo)["markets"] == [NEW]
            assert _state(repo)["plugins"] == [REPLACEMENT]
            return
        if case == "renamed-legacy-project-only":
            assert writes == [ADD, INSTALL[0], update]
            assert _state(repo)["markets"] == [{**NEW, "scopes": ["project", "user"]}]
            assert _state(repo)["plugins"] == [REPLACEMENT]
            return
        if case == "renamed-legacy-both-scopes":
            assert writes == [ADD, ADD, INSTALL[0], update]
            assert _state(repo)["markets"] == [{**NEW, "scopes": ["user", "project"]}]
            assert _state(repo)["plugins"] == [REPLACEMENT]
            return
        tail = INSTALL if case == "renamed-legacy-no-plugin" else [INSTALL[0], update]
        assert writes == [ADD, ADD, *tail, *expected_cleanup]
        assert _state(repo)["markets"] == [NEW]
        assert _state(repo)["plugins"] == [REPLACEMENT]
        assert json.loads(settings_file.read_text(encoding="utf-8"))["extraKnownMarketplaces"]["symphonyforge"] == {
            "source": {"source": "github", "repo": "knacklabs/symphonyforge"}}
        _, writes = _sync(repo)
        assert writes == [INSTALL[0], update]
        return
    if case == "both-old":
        markets = [{"name": "symphony-forge", **SOURCES["vrknetha-github"]},
                   {"name": "forge", **SOURCES["knacklabs-github"]}]
        _claude(repo, markets=markets, plugins=[OLD_SYMPHONY, OLD_FORGE])
        _, writes = _sync(repo)
        assert writes == [ADD, *INSTALL, *CLEANUP_SYMPHONY, *CLEANUP_FORGE]
        assert _state(repo)["plugins"] == [REPLACEMENT]
        assert _state(repo)["markets"] == [NEW]
        return
    old_install = OLD_SYMPHONY if old_name == "symphony-forge" else OLD_FORGE
    cleanup = CLEANUP_SYMPHONY if old_name == "symphony-forge" else CLEANUP_FORGE
    old = {"name": old_name, **SOURCES.get(case, SOURCES["vrknetha-github"])}
    other = {"id": f"{old_name}@{old_name}", "version": old_install["version"], "scope": "project", "enabled": True}
    # A team's project settings can also declare the old marketplace.
    declared = {**old, "scopes": ["user", "project"]} if case == "project-declared" else (
        {**old, "scopes": ["project"]} if case == "unused-project-old-market" else old
    )
    plugins = [] if case in ("unused-old-market", "unused-project-old-market") else (
        [old_install] + ([other] if case == "other-scope" else [])
    )
    offline = ("install" if case == "failed-replacement"
               else ("marketplace remove" if case == "retry-old-market-remove" else False))
    _claude(repo, markets=[declared], plugins=plugins, offline=offline,
            # Until the next release tag, the renamed catalog still delivers files under the old name.
            manifest=old_name if case == "previous-release-files" else "symphonyforge")
    done, writes = _sync(repo)
    # Claude Code keeps the old name when the same GitHub shorthand is added again.
    add = ADD_URL if old.get("repo") == "knacklabs/symphonyforge" else ADD
    if case == "unused-old-market":
        assert writes == [add, *INSTALL, cleanup[1]]
        assert _state(repo)["plugins"] == [REPLACEMENT]
        assert _state(repo)["markets"] == [NEW]
        return
    if case == "unused-project-old-market":
        assert writes == [add, *INSTALL, cleanup[1]]
        assert "Warning:" not in done.stdout + done.stderr
        assert _state(repo)["plugins"] == [REPLACEMENT]
        assert _state(repo)["markets"] == [declared, NEW]
        return
    if case == "retry-old-market-remove":
        assert writes == [add, *INSTALL, *cleanup]
        warnings = [line for line in (done.stdout + done.stderr).splitlines() if "Warning:" in line]
        assert len(warnings) == 1 and "run forge sync to retry" in warnings[0], warnings
        assert _state(repo)["plugins"] == [REPLACEMENT]
        assert old in _state(repo)["markets"]
        state = _state(repo)
        (repo.bin / "claude-state.json").write_text(json.dumps({**state, "offline": False}), encoding="utf-8")
        done, writes = _sync(repo)
        assert "Warning:" not in done.stdout + done.stderr
        assert writes == [INSTALL[0], ["plugin", "update", "symphonyforge@symphonyforge", "--scope", "user"],
                          cleanup[1]]
        assert _state(repo)["plugins"] == [REPLACEMENT]
        assert _state(repo)["markets"] == [NEW]
        return
    if case == "previous-release-files":
        assert writes == [add, *INSTALL]
        warnings = [line for line in (done.stdout + done.stderr).splitlines() if "Warning:" in line]
        assert warnings == [f"- Warning: Could not update the Forge mod: the new plugin's files still carry "
                            f"the old name {old_name} until the next Forge release, so the old plugin stays; "
                            "run forge sync to retry."], warnings
        assert _state(repo)["plugins"] == [old_install, REPLACEMENT]
        assert old in _state(repo)["markets"]
        # The next release's files carry the new name, so the next sync finishes the move.
        state = _state(repo)
        (repo.bin / "claude-state.json").write_text(json.dumps({**state, "manifest": "symphonyforge"}),
                                                     encoding="utf-8")
        _, writes = _sync(repo)
        assert writes == [INSTALL[0], ["plugin", "update", "symphonyforge@symphonyforge", "--scope", "user"],
                          *cleanup]
        assert _state(repo)["plugins"] == [REPLACEMENT]
        return
    if case == "failed-replacement":
        assert writes == [add, *INSTALL]
        warnings = [line for line in (done.stdout + done.stderr).splitlines() if "Warning:" in line]
        assert len(warnings) == 1 and "run forge sync to retry" in warnings[0], warnings
        assert _state(repo)["plugins"] == [old_install]
        assert old in _state(repo)["markets"]
        return
    if case == "other-scope":
        # Another install still uses the old marketplace, so its registration stays.
        assert writes == [add, *INSTALL, cleanup[0]]
        assert _state(repo)["plugins"] == [other, REPLACEMENT]
        assert old in _state(repo)["markets"]
        return
    assert writes == [add, *INSTALL, *cleanup]
    assert _state(repo)["plugins"] == [REPLACEMENT]
    # Sync removes only the user declaration; the project's declaration keeps the row listed.
    left = [{**old, "scopes": ["project"]}] if case == "project-declared" else []
    assert [row for row in _state(repo)["markets"] if row["name"] != "symphonyforge"] == left
    # A second sync only updates the replacement; when project settings still keep the old row
    # listed, sync checks --scope user once more because marketplace list omits scopes.
    done, writes = _sync(repo)
    assert "Warning:" not in done.stdout + done.stderr
    expected_second = [INSTALL[0], ["plugin", "update", "symphonyforge@symphonyforge", "--scope", "user"]]
    if case == "project-declared":
        expected_second.append(cleanup[1])
    assert writes == expected_second
    assert [row for row in _state(repo)["markets"] if row["name"] != "symphonyforge"] == left


@pytest.mark.parametrize("case", ["another-publisher", "unknown-source", "another-publisher-s-symphonyforge"])
def test_3_another_publisher_s_forge_is_left_alone(repo, case):
    _on_a_branch_with_forge_toml(repo)
    theirs = [{"name": "forge", "source": "github", "repo": "someone-else/forge-tools"},
              {"name": "symphony-forge", "source": "github", "repo": "someone-else/symphony-forge"}]
    plugins = [OLD_FORGE, OLD_SYMPHONY, {"id": "forge@claude-community", "version": "2.0.0", "scope": "user",
                                         "enabled": True}]
    if case == "another-publisher-s-symphonyforge":
        # Forge's own old marketplaces sit next to another publisher's symphonyforge, which could
        # offer a plugin with the same ID. Sync installs nothing from it and removes nothing.
        markets = [{"name": "symphony-forge", **SOURCES["vrknetha-github"]},
                   {"name": "forge", **SOURCES["vrknetha-github"]},
                   {"name": "symphonyforge", "source": "github", "repo": "someone-else/symphonyforge"}]
        _claude(repo, markets=markets, plugins=plugins)
        done, writes = _sync(repo)
        assert writes == []
        warnings = [line for line in (done.stdout + done.stderr).splitlines() if "Warning:" in line]
        assert warnings == ["- Warning: Forge did not install its pane plugin, because Claude Code already "
                            "has a symphonyforge marketplace from another source. Remove that marketplace "
                            "in Claude Code, then run forge sync."], warnings
        assert _state(repo)["markets"] == markets and _state(repo)["plugins"] == plugins
        return
    # With no Forge-owned old marketplace left, nothing shows who published forge@forge or symphony-forge.
    _claude(repo, markets=theirs if case == "another-publisher" else [], plugins=plugins)
    _, writes = _sync(repo)
    assert writes == [ADD, *INSTALL]
    assert _state(repo)["plugins"] == [*plugins, REPLACEMENT]
    assert _state(repo)["markets"] == ([*theirs, NEW] if case == "another-publisher" else [NEW])
