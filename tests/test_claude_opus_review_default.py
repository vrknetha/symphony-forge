"""New clients pin Sonnet high for Claude reviews, and older unpinned clients fall back to Opus high."""
import tomllib

from test_close import env  # noqa: F401
from test_setup import _fresh_client

STORY = "FIX-CLAUDE-OPUS-REVIEW-DEFAULT"


def test_1_init_pins_claude_reviews_to_sonnet_high(env, tmp_path):
    client, initialized = _fresh_client(env.repo, env.gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    settings = tomllib.loads((client / "forge.toml").read_text("utf-8"))
    assert settings["models"]["review"]["claude"] == {"model": "claude-sonnet-5-5", "effort": "high"}


def test_2_close_reviews_with_opus_high_without_a_claude_review_entry(env):
    settings = (env.repo.path / "forge.toml").read_text("utf-8")
    env.commit(env.repo.path, "forge.toml", settings + '\ntools = "claude"\n')
    env.repo.git("push", "-q", "origin", "main")
    item, _ = env.start_fix()
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    [call] = env.review_calls()
    options = dict(zip(call["args"][::2], call["args"][1::2]))
    assert options["--engine"] == "claude"
    assert (options.get("--model"), options.get("--thinking")) == ("claude=claude-opus-5-5", "claude=high")
