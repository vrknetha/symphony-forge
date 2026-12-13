"""Design documents sent to a builder across repair rounds."""
import pytest

from test_close import env  # noqa: F401 -- shared command fixture
from test_codex_worker import sdk_data  # noqa: F401 -- shared SDK fixture
from test_design_context import DESIGN, PRODUCT, SCREENS, prepare
from test_prototype_build import _accept_build_decision
from test_worker import calls, install_claude

STORY = "FORGE-LEANINSTR-1"


@pytest.mark.parametrize("repair", ["unchanged", "changed", "recovered"])
def test_12_a_continued_session_gets_changed_design_documents_only(env, monkeypatch, sdk_data, repair):
    repo = env.repo
    prepare(env, monkeypatch, sdk_data, "claude", prototype=True)
    _accept_build_decision(repo)
    item, where = env.start_fix(fix_kind="ui", allow_large="Prototype before sign-off")
    log = install_claude(repo)
    first = repo.forge("work", item)
    assert first.returncode == 0, first.stdout + first.stderr
    initial = calls(log)[-1]["brief"]
    for document in (PRODUCT, DESIGN, SCREENS):
        assert document.strip() in initial

    revised = "Use charcoal and pale gold."
    if repair == "changed":
        env.commit(where, "DESIGN.md", revised)
    elif repair == "recovered":
        (repo.bin / "claude-sdk-sessions.json").unlink()
    second = repo.forge("work", item, "--note", "Repair the basket heading")
    assert second.returncode == 0, second.stdout + second.stderr
    prompt = calls(log)[-1]["brief"]
    assert "Repair the basket heading" in prompt
    assert (revised in prompt) == (repair == "changed")
    for document in (PRODUCT, DESIGN, SCREENS):
        assert (document.strip() in prompt) == (repair == "recovered")
