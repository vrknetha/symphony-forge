"""New and unconfigured clients use Sonnet high for Claude reviews."""
import tomllib

import pytest

from test_close import env  # noqa: F401
from test_setup import _fresh_client

STORY = "FIX-CLAUDE-OPUS-REVIEW-DEFAULT"


def test_1_init_pins_claude_reviews_to_sonnet_high(env, tmp_path):
    client, initialized = _fresh_client(env.repo, env.gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    settings = tomllib.loads((client / "forge.toml").read_text("utf-8"))
    assert settings["models"]["review"]["claude"] == {"model": "claude-sonnet-5-5", "effort": "high"}


@pytest.mark.parametrize("prototype", [False, True], ids=["live", "prototype"])
def test_2_close_reviews_with_sonnet_high_without_a_claude_review_entry(env, prototype):
    settings = (env.repo.path / "forge.toml").read_text("utf-8")
    if prototype:
        settings = 'repo = "client"\nstage = "prototype"\n' + settings
    env.commit(env.repo.path, "forge.toml", settings + '\ntools = "claude"\n')
    env.repo.git("push", "-q", "origin", "main")
    item, _ = env.start_fix(**({"allow_large": "Prototype before sign-off"} if prototype else {}))
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    [call] = env.review_calls()
    options = dict(zip(call["args"][::2], call["args"][1::2]))
    assert options["--engine"] == "claude"
    assert (options.get("--model"), options.get("--thinking")) == ("claude=claude-sonnet-5-5", "claude=high")
