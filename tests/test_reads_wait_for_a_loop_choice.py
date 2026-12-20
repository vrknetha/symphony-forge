"""Fresh and resumed workers receive the configured cold-read limit rule."""
STORY = "three-rounds-ask"

import pytest

from test_close import env  # noqa: F401
from test_worker import calls, install_claude

pytestmark = pytest.mark.platform


def test_4_fresh_and_resumed_workers_receive_the_cold_read_limit_rule(env):
    item, _ = env.start_fix()
    log = install_claude(env.repo)
    for _ in range(2):
        result = env.repo.forge("work", item)
        assert result.returncode == 0, result.stdout + result.stderr
        brief = " ".join(calls(log)[-1]["brief"].split())
        assert "A fix gets one full review. A story part gets up to two." in brief
        assert "P0" in brief
        assert "At the cold-read limit, open story notes become checks the builders must prove." in brief
        assert "A spec or decision keeps them as accepted risks." in brief
    assert calls(log)[-1]["options"]["resume"]
