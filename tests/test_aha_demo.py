"""Every demo follows the script, reactions are kept, and sign-off is read back and reviewed first.

Checked in the skill as `forge sync` writes it into a client repo, for both hosts, and as
`forge init` writes it into a new client repo.
"""
import json
import re
import subprocess

import pytest
from test_aha_prepare import HOSTS, _synced
from test_proto_signoff import SOL_HIGH, _client, _decision, _green_full_run

STORY = "FORGE-AHA-1"


def _initialized(repo, gh, tmp_path) -> str:
    """The guide and prototype instructions `forge init` gives both hosts."""
    client, remote = tmp_path / "client", tmp_path / "client.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(client)], check=True)
    repo.git("remote", "add", "origin", str(remote), cwd=client)
    gh.respond("api", stdout="{}")
    gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", exit=1,
               stdout='{"message":"Branch not protected","status":"404"}')
    made = repo.forge("init", "--actions", "yes", cwd=client)
    assert made.returncode == 0, made.stderr
    copies = {"\n".join((client / host / "skills/forge" / name).read_text("utf-8")
                        for name in ("SKILL.md", "prototype-reference.md"))
              for host in HOSTS}
    assert len(copies) == 1
    return " ".join(copies.pop().split())


@pytest.fixture
def signoff(repo, tmp_path, monkeypatch):
    """A prototype ready for sign-off, made before the skill fixture syncs into the same repo."""
    return _client(repo, tmp_path, monkeypatch)


@pytest.fixture(params=["sync", "init"])
def skill(request, repo, tmp_path):
    if request.param == "sync":
        pages = _synced(repo)
        return pages["SKILL.md"] + " " + pages["prototype-reference.md"]
    return _initialized(repo, request.getfixturevalue("gh"), tmp_path)


def _prototype(skill: str) -> str:
    return skill.rsplit(" ## Prototype ", 1)[1]


def _assert_in_order(section: str, steps: tuple[str, ...]) -> None:
    places = [section.find(step) for step in steps]
    assert -1 not in places, [s for s, p in zip(steps, places) if p == -1]
    swapped = [f"move {a!r} back before {b!r}" for (a, pa), (b, pb)
               in zip(zip(steps, places), zip(steps[1:], places[1:])) if pa > pb]
    assert not swapped, "Steps are out of order in the skill; " + "; ".join(swapped)


def test_4_every_demo_follows_the_script(skill):
    section = _prototype(skill)
    steps = (
        "Every demo follows five steps, in order:",
        "1. their workaround today;", "2. the same job in the app;",
        "3. the time or money it saves, in their numbers;", "4. they take the controls;",
        '5. ask "what would stop you using this?"',
    )
    _assert_in_order(section, steps)
    assert "Send the demo link only after the guided demo, never before it." in section
    assert (
        'With each new version, draft a three-line "what changed" note for the salesperson to '
        "send: what they can do now, what changed since their last look, and what to try first, "
        "all in their words."
    ) in section


def test_5_reactions_are_kept_after_each_demo(skill):
    section = _prototype(skill)
    assert (
        "After each demo, ask the salesperson one question at a time: what the customer did "
        "themselves, what they said word for word, and what they asked for. Write the answers "
        "under `## Prototype notes` in `docs/product/DISCOVERY.md` as one `### <YYYY-MM-DD>` "
        'block with `- Did:`, `- Said: "<their words>"` and one `- Asked:` line per request, '
        "ending each request in `(serves the problem)` or `(after sign-off)`."
    ) in section


def test_6_signoff_is_read_back_and_reviewed_first(repo, signoff, skill):
    # The product review for a working build still precedes the customer's reply.
    # Test audit: protect the shipped pre-reply sequence, which could otherwise ask for approval
    # too soon. Existing runtime sign-off tests do not check the guide delivered by init/sync.
    # Keep this owner-boundary guide check and real accept command; add no seam or duplicate test.
    # Open answers must remain readable before the reply without becoming approval gates.
    section = " ".join(_prototype(skill).split())
    steps = (
        "Before the demo, read back the brief and open items with the customer.",
        "No missing answer, open client question, or answer marked `later` or `not known yet` "
        "blocks planning, review, close, merge or sign-off",
        "`forge decision new client-signoff`",
        "Leave `approved_via` and `approved_on` empty.",
        "Forge writes the current `## Answers` section into the sign-off record. Do not copy it by hand.",
        'Run `forge decision accept client-signoff --by "<name>"` before asking the customer to sign off.',
        "After the check passes and the customer replies, set `approved_via` to the reply and, "
        "if known, `approved_on` to its date.",
        'Run `forge decision accept client-signoff --by "<name>"` to record the signer\'s name.',
        "gets one gap check before the demo, with no full test run or whole-source review.",
        "A canvas-only sign-off needs no working build.",
        "An unmarked working prototype gets a full first product review.",
        "Forge reuses passed results while what they checked stays unchanged.",
        "Once any required check passes, ask the customer's named person for sign-off their own way.",
        "When the customer replies, record the reply in the sign-off record",
    )
    _assert_in_order(section, steps)
    assert "Forge sends nothing." in section
    assert "sign-off email for" not in section and "Before the sign-off email" not in section

    # The skill once recorded the recap reply's answers as `client recap reply`, a source
    # `forge decision accept` refuses, so a client following it never reached the review.
    examples = {}
    for topic, source in re.findall(r"`- (Sign-off person|Demo workflow): <[^>]+> \(([^,()]+), "
                                    r"<YYYY-MM-DD>\)`", skill):
        # The recap reply's example comes first; the research step adds a later `salesperson` one.
        examples.setdefault(topic, source)
    assert set(examples) == {"Sign-off person", "Demo workflow"}, examples
    fix, answers, queue = signoff
    for topic, source in examples.items():
        answers = re.sub(rf"(- {topic}: .+) \([^,()]+, ", rf"\1 ({source}, ", answers)
    brief = fix / "docs/product/BRIEF.md"
    brief.write_text(brief.read_text("utf-8").split("## Answers", 1)[0] + answers, encoding="utf-8")
    repo.git("commit", "-qam", "Record the recap reply", cwd=fix)
    _decision(fix, answers, via="", on="")
    queue.write_text(json.dumps(
        [{"say": SOL_HIGH, "report": {"review_status": "scoped-clean", "findings": []}}]))
    _green_full_run(repo)
    reviewed = repo.forge("decision", "accept", "client-signoff", "--by", "Ravi", cwd=fix)
    assert reviewed.returncode == 0, reviewed.stderr
    assert "The sign-off review passed" in reviewed.stdout
