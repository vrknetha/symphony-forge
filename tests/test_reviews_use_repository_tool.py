"""Forge selects the repository tool and its configured review model for every review kind."""
import json

import pytest

from test_close import env  # noqa: F401
from test_proto_signoff import _client, _decision

STORY = "FIX-CLAUDE-SONNET-DEFAULT"


@pytest.mark.parametrize("family", ["claude", "codex"])
@pytest.mark.parametrize("light", [False, True], ids=["normal", "light"])
def test_6_close_uses_repository_tool_with_its_model_and_effort(env, family, light):
    toml = env.repo.path / "forge.toml"
    # The tools setting now owns routing; workers only assigns builds under both.
    text = toml.read_text("utf-8") + f'\ntools = "{family}"\n'
    # Configured pins now override Autoreview's defaults on normal and light reviews.
    text += ('\n[models.review.codex]\nmodel = "gpt-6-astra"\neffort = "xhigh"\n'
             '\n[models.review.claude]\nmodel = "custom-claude"\neffort = "low"\n')
    if light:
        text = 'repo = "client"\nstage = "prototype"\n' + text
    env.commit(env.repo.path, "forge.toml", text)
    env.repo.git("push", "-q", "origin", "main")
    item, _ = env.start_fix(**({"allow_large": "Prototype before sign-off"} if light else {}))
    result = env.close(item)
    assert result.returncode == 0, result.stdout + result.stderr
    [call] = env.review_calls()
    options = dict(zip(call["args"][::2], call["args"][1::2]))
    assert options["--engine"] == family
    assert options["--max-priority"] == "P3"  # the light review's level applies after scoring
    model, effort = (("gpt-6-astra", "xhigh") if family == "codex" else ("custom-claude", "low"))
    # The working-prototype contract keeps the review model but defaults its effort to medium.
    if light:
        effort = "medium"
    assert options["--model"] == f"{family}={model}"
    assert options["--thinking"] == f"{family}={effort}"


@pytest.mark.parametrize("family", ["claude", "codex"])
def test_7_signoff_uses_repository_tool_and_its_review_defaults(
        repo, tmp_path, monkeypatch, family):
    fix, answers, queue = _client(repo, tmp_path, monkeypatch)
    toml = fix / "forge.toml"
    toml.write_text(toml.read_text("utf-8") + f'tools = "{family}"\n', "utf-8")
    repo.git("commit", "-qam", "Choose the repository tool", cwd=fix)
    page = _decision(fix, answers)
    # Forge supplies the Claude default and lets Autoreview select the Codex default.
    result = repo.forge("decision", "accept", "client-signoff", "--by", "Ravi", cwd=fix)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "status: accepted" in page.read_text("utf-8")
    calls = [json.loads(line) for line in queue.with_suffix(".calls.jsonl").read_text("utf-8").splitlines()]
    [call] = [call for call in calls if "## Client prototype sign-off review" in
              "\n".join(call["prompt_files"].values())]
    options = dict(zip(call["args"][::2], call["args"][1::2]))
    assert options["--engine"] == family
    if family == "claude":
        assert (options["--model"], options["--thinking"]) == ("claude=claude-sonnet-5-5", "claude=high")
    else:
        assert "--model" not in options and "--thinking" not in options
