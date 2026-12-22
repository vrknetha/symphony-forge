"""Approval capture in src/forge/approval.py on both hosts and the client sign-off gate
(spec criteria 14 and 32)."""
from __future__ import annotations

import json
import re

from test_story import DOC, GRILL, claude_plan, codex_question, hook, new_story, ready, setup


def _digest(repo):
    """The Codex question id `forge next` gives for the one story waiting for approval."""
    return re.search(r"approve_plan_([0-9a-f]{64})", repo.forge("next").stdout)[1]


def test_14_approval_capture(repo, claude_payload, codex_payload, monkeypatch):
    setup(repo, keys=("SHOP", "WISH", "GIFT", "CARD"))
    # "→" in both docs: Forge reads hook input and writes its output in UTF-8 even where the
    # console's code page can't hold it (as on Windows), so each plan hashes to its doc's digest.
    shop = DOC.replace("save a basket", "save a basket → and find it later")
    # A "→" title too, so the confirmation Forge prints proves stdout is UTF-8.
    path = new_story(repo, "SHOP", "Shoppers can save a basket → and find it later")
    (path / "plans" / "SHOP.md").write_text(shop, encoding="utf-8")
    assert repo.forge("read", "SHOP").returncode == 0
    ready(repo, "WISH", DOC.replace("save a basket", "keep a wish list →").replace("src/basket.py", "src/wish.py"))
    monkeypatch.setenv("PYTHONIOENCODING", "ascii")

    # Claude Code: a successful ExitPlanMode showing the doc records the approval, and commits its
    # state on the story branch. FORGE-READLOOP-1: the passing round already committed the doc and
    # its read notes there, so they are in the commit before the approval's.
    # The payload's "→" arrives as UTF-8 bytes, not a JSON escape, as Claude Code sends it.
    claude_approval = claude_plan(claude_payload, shop)
    sent = json.dumps(claude_approval, ensure_ascii=False)
    assert "→" in sent
    recorded = repo.forge("hook", "approval", input=sent)
    assert recorded.returncode == 0, recorded.stderr
    assert "Recorded the approval of Shoppers can save a basket → and find it later." in recorded.stdout
    committed = repo.git("show", "--name-only", "--format=", "story/SHOP").splitlines()
    read = repo.git("show", "--name-only", "--format=", "story/SHOP~1").splitlines()
    assert {"plans/SHOP.md", "plans/SHOP.read.md"} <= set(read)
    assert any(path.startswith(".factory/") for path in committed)
    shown = repo.forge("next").stdout
    # Stacking names the dependent part's blocker; approval still offers only SAVE.
    assert "Next: forge task start SHOP/SAVE" in shown
    assert "Next: forge task start SHOP/SHOW" not in shown
    assert "SHOP/SHOW builds on SHOP/SAVE, which hasn't started yet." in shown

    # Codex: a completed request_user_input that follows the contract records it the same way.
    recorded = hook(repo, codex_question(codex_payload, _digest(repo)))
    assert recorded.returncode == 0, recorded.stderr
    assert "Next: forge task start WISH/SAVE" in repo.forge("next").stdout
    refused = repo.forge("task", "start", "→")
    assert refused.stderr.startswith("'→' is not a task"), refused.stderr
    monkeypatch.delenv("PYTHONIOENCODING")

    # Nothing is recorded, and forge next says why, for each of these.
    shared = DOC.replace("save a basket", "send a gift")
    gift, card = ready(repo, "GIFT", shared), ready(repo, "CARD", shared)
    heads = [repo.git("rev-parse", "story/GIFT"), repo.git("rev-parse", "story/CARD")]
    digest = _digest(repo)

    def refused(payload, problem):
        answer = hook(repo, payload)
        assert answer.returncode == 1 and answer.stderr.startswith(problem + "\nNext: ")
        assert problem.rstrip(".") in repo.forge("next").stdout
        assert [repo.git("rev-parse", "story/GIFT"), repo.git("rev-parse", "story/CARD")] == heads

    refused(codex_question(codex_payload, digest),
            "The approved plan matches 2 story docs, so nothing was recorded.")
    (card / "plans" / "CARD.md").write_text(shared.replace("2. The basket", "2. The card"),
                                            encoding="utf-8")
    assert repo.forge("read", "CARD").returncode == 0  # the next round passes
    # FORGE-READLOOP-1: a passing round commits the doc and its notes, so CARD's head moves here.
    heads[1] = repo.git("rev-parse", "story/CARD")
    cancelled = codex_question(codex_payload, digest)
    cancelled["tool_response"]["status"] = "cancelled"
    refused(cancelled, "The approval question was cancelled or failed, so nothing was recorded.")
    refused(codex_question(codex_payload, digest, answer="Request changes"),
            'The answer was "Request changes", not "Approve plan", so nothing was recorded.')
    no_match = ("The approved plan matches no story doc waiting for approval; it may have changed "
                "since it was shown.")
    refused(codex_question(codex_payload, "0" * 64), no_match)  # a stale digest
    refused(claude_plan(claude_payload, "# A plan\n\nIt is no story doc.\n"), no_match)
    refused(codex_payload("PostToolUse", "ExitPlanMode", {"plan": shared}, {"status": "success"}),
            "ExitPlanMode is not Codex's approval tool, so nothing was recorded.")
    refused(claude_approval, "This approval was already recorded once; a replay records nothing.")

    recorded = hook(repo, codex_question(codex_payload, digest, cwd=gift))
    assert recorded.returncode == 0, recorded.stderr
    assert repo.git("rev-parse", "story/GIFT") != heads[0]
    assert "the last answer was not recorded" not in repo.forge("next").stdout


def _decision(repo, rel, status):
    repo.write(rel, f'---\nstatus: {status}\nconfirmed_by: "A Client"\n---\n\n# The client signed off\n')
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", f"{rel} is {status}")
    repo.git("push", "-q", "origin", "main")


def test_32_client_signoff(repo, claude_payload):
    setup(repo, kind="client", keys=("SHOP", "OWN", "PIN"))
    # This story predates the new creation gate; its approval still needs the sign-off check.
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\n{GRILL}')
    shop = ready(repo, "SHOP")
    (shop / "forge.toml").write_text(
        f'version = "{version}"\nrepo = "client"\nstage = "prototype"\n{GRILL}', encoding="utf-8")
    head = repo.git("rev-parse", "story/SHOP")
    approval = claude_plan(claude_payload, DOC)

    refused = hook(repo, approval)
    assert refused.returncode == 1
    assert refused.stderr == (
        "This client's sign-off isn't recorded yet, so the approval was not recorded.\n"
        'Next: forge decision new client-signoff, then forge decision accept client-signoff '
        '--by "<client name>"\n')
    shown = repo.forge("next").stdout
    assert "can't be approved until the client's sign-off is recorded" in shown
    assert "forge decision accept client-signoff" in shown
    assert repo.git("rev-parse", "story/SHOP") == head

    # Forge's own repo needs no sign-off.
    repo.git("commit", "-q", "-am", "This is Forge's own repo")
    own = DOC.replace("save a basket", "own a basket").replace("src/basket.py", "src/own.py")
    ready(repo, "OWN", own)
    assert hook(repo, claude_plan(claude_payload, own)).returncode == 0

    # Once the client's sign-off decision is accepted, the same approval records.
    # ponytail: RECORDS' `forge decision accept` isn't in this branch; this is the file it writes.
    repo.write("docs/decisions/0001-client-signoff.md",
               '---\nstatus: accepted\nconfirmed_by: "A Client"\n---\n\n# The client signed off\n')
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "The client signed off")
    repo.git("push", "-q", "origin", "main")  # as when the decision's fix merges
    # Constitution decisions already exist; this sign-off is still found only on the default branch.
    assert not (shop / "docs/decisions/0001-client-signoff.md").exists()
    recorded = hook(repo, approval)
    assert recorded.returncode == 0, recorded.stderr
    assert "Next: forge task start SHOP/SAVE" in repo.forge("next").stdout

    # forge.toml's signoff pins the client's sign-off record, and approval needs exactly that one
    # accepted: the other accepted sign-off decision above doesn't count.
    pin = "docs/decisions/0002-client-signoff.md"
    pinned = DOC.replace("save a basket", "pin a basket")
    pin_story = ready(repo, "PIN", pinned)
    (pin_story / "forge.toml").write_text(
        f'version = "{version}"\nrepo = "client"\nstage = "prototype"\nsignoff = "{pin}"\n{GRILL}',
        encoding="utf-8")
    repo.write("forge.toml", f'version = "{version}"\nrepo = "client"\nstage = "prototype"\nsignoff = "{pin}"\n{GRILL}')
    _decision(repo, pin, "proposed")
    approval = claude_plan(claude_payload, pinned)
    refused = hook(repo, approval)
    assert refused.returncode == 1
    assert refused.stderr.startswith(
        "This client's sign-off isn't recorded yet, so the approval was not recorded.\n")
    _decision(repo, pin, "accepted")
    recorded = hook(repo, approval)
    assert recorded.returncode == 0, recorded.stderr

    # A pin that isn't a sign-off record is refused before anything runs.
    repo.write("forge.toml", f'version = "{version}"\nrepo = "client"\n'
                             f'signoff = "docs/decisions/0003-use-postgres.md"\n{GRILL}')
    bad = repo.forge("story", "new", "OWN", "Shoppers own a basket")
    assert bad.returncode == 1 and bad.stderr.startswith(
        "forge.toml is not usable: signoff must name the client's sign-off record, "
        "docs/decisions/NNNN-client-signoff.md.\n"), bad.stderr
