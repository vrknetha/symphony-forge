"""Sign-off accepts the model Autoreview chooses, instead of enforcing Forge's old pin."""
import json

from guide_text import guide_with_references
from test_close import env  # noqa: F401 (pytest fixture)
from test_proto_signoff import _client, _decision

STORY = "FIX-THE-OWNER-CHOSE-GPT-6-1-SOL-AT-HIGH-EFFO"


def test_1_signoff_accepts_the_model_autoreview_reports(repo, tmp_path, monkeypatch):
    fix, answers, queue = _client(repo, tmp_path, monkeypatch)
    page = _decision(fix, answers)
    queue.write_text(json.dumps([{"say": "model: gpt-6-sol\nthinking: high\nautoreview done",
                                  "report": {"review_status": "scoped-clean", "findings": []}}]))
    accepted = repo.forge("decision", "accept", "client-signoff", "--by", "Ravi", cwd=fix)
    assert accepted.returncode == 0, accepted.stderr
    assert "status: accepted" in page.read_text()
    events = [json.loads(line) for line in (repo.path / ".git/forge/events.jsonl").read_text().splitlines()]
    review = next(event for event in reversed(events)
                  if event["event"] == "run end" and event["item"] == "client-signoff")
    assert (review["model"], review["effort"]) == ("gpt-6-sol", "high")


def test_2_the_skill_explains_autoreviews_defaults(env):
    # The synced guidance distinguishes code review and sign-off when both tools are set.
    env.repo.git("checkout", "-q", "-b", "fix/review-models")
    synced = env.repo.forge("sync")
    assert synced.returncode == 0, synced.stderr
    skill = " ".join(guide_with_references(env.repo.path / ".claude/skills/forge/SKILL.md").split())
    assert "Normal, light and sign-off reviews run through Autoreview." in skill
    assert "A one-tool repo uses its own tool." in skill
    assert "With both tools, normal and light code reviews use Codex by default." in skill
    assert "Sign-off still uses Codex when installed and Claude otherwise." in skill
    assert "The sign-off review uses the repo's selected tool and `[models.review]` settings" in skill
    assert "Forge passes the selected tool's model and optional effort to Autoreview." in skill
    assert "Unset values use Autoreview's defaults." in skill
    assert "light review that blocks only on P0 findings" in skill
