"""Close survives three builder families and merge repeats the actual review family."""
import json

import pytest

from test_antigravity_build import install_agy
from test_conflicting_pull_requests_stop_check_waits import (
    _advance_during_ci,
    _publish_default,
    client,  # noqa: F401
    env,  # noqa: F401
)
from test_land import ITEM
from test_worker import install_claude

STORY = "if-codex-claude-and-antigravity-each-bui"


@pytest.mark.parametrize("earlier_builders", [(), ("codex", "antigravity")],
                         ids=["one-family", "all-families"])
def test_1_merge_reuses_the_family_that_closed_the_change(client, monkeypatch, earlier_builders):
    env, _, remote = client
    repo = env.repo
    install_claude(repo)
    install_agy(repo, monkeypatch)
    repo.git("switch", "fix/upgrade-client")
    settings = (repo.path / "forge.toml").read_text(encoding="utf-8")
    env.commit(repo.path, "forge.toml", settings + 'merge = "agent"\n')
    _publish_default(repo, remote)
    repo.git("switch", "main")
    repo.git("merge", "--ff-only", "fix/upgrade-client")
    where, _, _ = _advance_during_ci(env, remote, conflict=False, during_merge=True)

    record = f".factory/fixes/{ITEM}.json"
    state = json.loads((where / record).read_text(encoding="utf-8"))
    for family in (*earlier_builders, "claude"):
        env.commit(where, record, json.dumps({**state, "worker": family}))
    preferred = "claude" if earlier_builders else "codex"
    repo.write("forge.local.toml", f'reviews = "{preferred}"\n')

    closed = env.close(ITEM)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert f"Ready: {ITEM}" in closed.stdout
    repo.write("forge.local.toml", 'reviews = "antigravity"\n')
    merged = repo.forge("merge", ITEM)
    assert merged.returncode == 0, merged.stdout + merged.stderr
    assert "Forge will run close again, then retry the merge." in merged.stdout
    engines = [args[args.index("--engine") + 1]
               for args in (call["args"] for call in env.review_calls())]
    assert engines == ["codex", "codex"]
    assert len(env.gh_calls("pr", "merge")) == 1
