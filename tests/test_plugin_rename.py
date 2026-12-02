"""forge sync moves Forge's own Claude Code plugin from forge@forge to symphony-forge.

Only Claude Code's plugin CLI is faked; its stub keeps marketplace and install rows, so the
order of writes and what is left after each sync come from the real forge sync.
"""
import pytest

from claude_plugin_stub import NEW, _calls, _claude, _state
from test_setup import _on_a_branch_with_forge_toml

STORY = "FORGE-PLUGIN-1"
pytestmark = pytest.mark.platform

REPLACEMENT = {"id": "symphony-forge@symphony-forge", "version": "9.9.9", "scope": "user", "enabled": True}
OLD_INSTALL = {"id": "forge@forge", "version": "1.2.55", "scope": "user", "enabled": True}
ADD_URL = ["plugin", "marketplace", "add", "https://github.com/vrknetha/symphony-forge.git"]
ADD = ["plugin", "marketplace", "add", "vrknetha/symphony-forge"]
INSTALL = [["plugin", "marketplace", "update", "symphony-forge"],
           ["plugin", "install", "symphony-forge@symphony-forge", "--scope", "user"]]
CLEANUP = [["plugin", "uninstall", "forge@forge", "--scope", "user"],
           ["plugin", "marketplace", "remove", "forge"]]
SOURCES = {
    "vrknetha-github": {"source": "github", "repo": "vrknetha/symphony-forge"},
    "knacklabs-github": {"source": "github", "repo": "knacklabs/symphony-forge"},
    "legacy-https": {"source": "git", "url": "https://github.com/knacklabs/symphony-forge.git"},
    "legacy-https-no-suffix": {"source": "git", "url": "https://github.com/vrknetha/symphony-forge"},
}


def _sync(repo):
    before = len(_calls(repo))
    done = repo.forge("sync")
    assert done.returncode == 0, done.stdout + done.stderr
    writes = [args for args in _calls(repo)[before:] if args[:1] == ["plugin"] and "list" not in args]
    return done, writes


@pytest.mark.parametrize("case", [*SOURCES, "failed-replacement", "other-scope"])
def test_2_sync_moves_forge_s_own_plugin_to_the_new_name(repo, case):
    _on_a_branch_with_forge_toml(repo)
    old = {"name": "forge", **SOURCES.get(case, SOURCES["vrknetha-github"])}
    other = {"id": "forge@forge", "version": "1.2.55", "scope": "project", "enabled": True}
    _claude(repo, markets=[old], plugins=[OLD_INSTALL] + ([other] if case == "other-scope" else []),
            offline="install" if case == "failed-replacement" else False)
    done, writes = _sync(repo)
    # Claude Code keeps the old name when the same GitHub shorthand is added again.
    add = ADD_URL if old.get("repo") == "vrknetha/symphony-forge" else ADD
    if case == "failed-replacement":
        assert writes == [add, *INSTALL]
        warnings = [line for line in (done.stdout + done.stderr).splitlines() if "Warning:" in line]
        assert len(warnings) == 1 and "run forge sync to retry" in warnings[0], warnings
        assert _state(repo)["plugins"] == [OLD_INSTALL]
        assert old in _state(repo)["markets"]
        return
    if case == "other-scope":
        # Another install still uses the old marketplace, so its registration stays.
        assert writes == [add, *INSTALL, CLEANUP[0]]
        assert _state(repo)["plugins"] == [other, REPLACEMENT]
        assert old in _state(repo)["markets"]
        return
    assert writes == [add, *INSTALL, *CLEANUP]
    assert _state(repo)["plugins"] == [REPLACEMENT]
    assert [row["name"] for row in _state(repo)["markets"]] == ["symphony-forge"]
    # A second sync only updates the replacement.
    _, writes = _sync(repo)
    assert writes == [INSTALL[0], ["plugin", "update", "symphony-forge@symphony-forge", "--scope", "user"]]


@pytest.mark.parametrize("case", ["another-publisher", "unknown-source"])
def test_3_another_publisher_s_forge_is_left_alone(repo, case):
    _on_a_branch_with_forge_toml(repo)
    theirs = [{"name": "forge", "source": "github", "repo": "someone-else/forge-tools"}]
    plugins = [OLD_INSTALL, {"id": "forge@claude-community", "version": "2.0.0", "scope": "user",
                             "enabled": True}]
    # With no forge marketplace left, nothing shows who published forge@forge.
    _claude(repo, markets=theirs if case == "another-publisher" else [], plugins=plugins)
    _, writes = _sync(repo)
    assert writes == [ADD, *INSTALL]
    assert _state(repo)["plugins"] == [*plugins, REPLACEMENT]
    assert _state(repo)["markets"] == ([*theirs, NEW] if case == "another-publisher" else [NEW])
