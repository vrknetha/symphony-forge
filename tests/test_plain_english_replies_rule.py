"""The shipped AGENTS.md tells agents to write plain English for humans, report progress plainly
and keep status exact in new repos."""
import pytest

from test_board_dependency_timelines import _client

STORY = "plain-english-replies-rule"
# The short block keeps the reader, terminology, progress and accuracy rules.
RULES = (
    "Write replies, summaries and questions in plain English a non-native speaker "
    "understands on first read.",
    "Use everyday words like merge.",
    "Explain technical terms on first use.",
    "Agent notes and prompts are exempt.",
    "Say what changed, what failed and what comes next.",
    "Start with three lines in plain sentences.",
    "Add detail only if it changes the next action.",
    "Keep numbers, uncertainty and status exact.",
    "A correlation stays a correlation, and a plan stays a plan.",
)


@pytest.mark.parametrize("history", ["new"])
def test_1_agents_md_states_the_plain_english_rules(repo, gh, tmp_path, history):
    _client(repo, gh, tmp_path, history)
    text = " ".join((repo.path / "AGENTS.md").read_text("utf-8").split())
    for rule in RULES:
        assert rule in text, rule
