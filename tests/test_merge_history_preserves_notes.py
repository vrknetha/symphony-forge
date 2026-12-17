"""Refreshing merge history preserves the owner's sections in the published squash."""
import json

import pytest

from test_close import body, env, finding, report  # noqa: F401
from test_last_task_records_story_outcome import github_merge

STORY = "FIX-WHERE-TIME-WENT"


def test_18_merge_refreshes_only_managed_history_and_keeps_handwritten_sections(env):
    # A handwritten heading identical to Forge's must survive both the PR edit and squash.
    # Existing squash coverage has no owner text surrounding the managed block.
    config = env.repo.path / "forge.toml"
    env.commit(env.repo.path, "forge.toml", config.read_text("utf-8") + 'merge = "agent"\n')
    env.repo.git("push", "-q", "origin", "main")
    item, _ = env.start_fix(round=1)
    env.reviews({"exit": 0, "report": report(finding("P2", "Use clearer basket copy"))})
    closed = env.close(item)
    assert closed.returncode == 0, closed.stderr
    generated = body(env.gh_calls("pr", "edit")[-1])
    before = "## How it went\n\nThe owner tested the basket with Ana.\n\n"
    after = "\n\n## How it went\n\nThe owner will check back next Tuesday.\n"
    published = (before + generated + after).replace("\n", "\r\n")
    last_edit = github_merge(env, f"fix/{item}", body=published)
    merged = env.repo.forge("merge", item)
    assert merged.returncode == 0, merged.stderr
    refreshed = last_edit()
    committed = env.repo.git("log", "-1", "--format=%B", "origin/main")
    assert refreshed.startswith(before)
    assert refreshed.endswith(after)
    assert before in committed and after.strip() in committed
    assert refreshed.count("<!-- forge:begin -->") == 1
    assert refreshed.count("<!-- forge:end -->") == 1
    assert refreshed.count("<summary>Forge run details</summary>") == 1
    assert refreshed.count("<details>") == refreshed.count("</details>") == 1
    managed = refreshed.split("<!-- forge:begin -->", 1)[1].split("<!-- forge:end -->", 1)[0]
    for marker in ("## How it went", "<!-- forge:history ", "<!-- forge:time-record "):
        assert managed.count(marker) == 1
    assert "Review: clean" in managed
    assert "Use clearer basket copy" in managed
    assert "CI passed, then passed" in managed
    assert "CI passed, then passed" in committed


@pytest.mark.parametrize("legacy_details", ["missing", "findings", "empty", "unfinished"],
                         ids=["legacy-no-fold", "legacy-findings", "fold-without-history", "fold-without-proof-or-functional"])
def test_19_merge_adds_history_to_an_already_ready_pre_upgrade_pull_request(env, legacy_details):
    # Audit: extend this real merge path for four distinct legacy body shapes. Existing close
    # coverage only publishes the new format. A missing fold needs one added; an empty fold needs
    # history inserted inside it; and an unfinished section with no proof or functional evidence
    # must retain its closing tag during replacement. Only GitHub is faked.
    config = env.repo.path / "forge.toml"
    env.commit(env.repo.path, "forge.toml", config.read_text("utf-8") + 'merge = "agent"\n')
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_fix(status="waiting for checks")
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    env.repo.git("push", "-q", "origin", f"fix/{item}", cwd=where)
    ready = env.repo.path / ".git" / "forge" / "ready" / f"{item}.json"
    ready.parent.mkdir(parents=True, exist_ok=True)
    ready.write_text(json.dumps({"commit": head, "review": "clean"}) + "\n", "utf-8")
    before = "## How it went\n\nThe owner tested the basket with Ana.\n\n"
    managed = "<!-- forge:begin -->\nReview: clean, 0 dismissed, 0 advice."
    if legacy_details == "findings":
        managed += ("\n\n<details>\n<summary>Dismissed and advisory findings</summary>\n\n"
                    "- Use a shorter label.\n\n</details>\n\n## How it went\n\nEarlier totals.\n\n"
                    "Functional check: Saved a basket.")
    elif legacy_details == "empty":
        managed += ("\n\n<details>\n<summary>Forge run details</summary>\n\n"
                    "Proof list:\n- Done when: check: the basket keeps its rows\n\n"
                    "Before coding:\nNeed: Keep basket rows visible.\n"
                    "Simplest option: Reuse the existing table.\n"
                    "Existing code reused: Basket table.\n</details>")
    elif legacy_details == "unfinished":
        managed += ("\n\n<details>\n<summary>Forge run details</summary>\n\n"
                    "## How it went\n\nThe old run summary.\n</details>")
    managed += "\n<!-- forge:end -->"
    after = "\n\n## Owner notes\n\nCheck back next Tuesday.\n"
    published = before + managed + after
    if legacy_details == "findings":
        published = published.replace("\n", "\r\n")
    last_edit = github_merge(env, f"fix/{item}", body=published)

    merged = env.repo.forge("merge", item)
    assert merged.returncode == 0, merged.stdout + merged.stderr
    edits = env.gh_calls("pr", "edit")
    assert len(edits) == 1, "Merge must publish history on the already-ready legacy pull request"
    refreshed = last_edit()
    assert refreshed.startswith(before) and refreshed.endswith(after)
    generated = refreshed.split("<!-- forge:begin -->", 1)[1].split("<!-- forge:end -->", 1)[0]
    assert "Review: clean, 0 dismissed, 0 advice." in generated
    assert generated.count("## How it went") == 1
    assert generated.count("<summary>Forge run details</summary>") == 1
    assert generated.count("<details>") == generated.count("</details>") == 1
    assert generated.index("## How it went") < generated.index("</details>")
    if legacy_details == "findings":
        folded = generated.split("<details>", 1)[1].split("</details>", 1)[0]
        assert "Earlier totals." in folded
        assert "Use a shorter label." in folded and "Functional check: Saved a basket." in folded
    elif legacy_details == "empty":
        assert "Proof list:\n- Done when: check: the basket keeps its rows" in generated
        assert "Existing code reused: Basket table." in generated
    elif legacy_details == "unfinished":
        assert "The old run summary." in generated
    assert "<!-- forge:history " in generated and "<!-- forge:time-record " in generated
    assert "waiting for CI:" in generated and "CI passed" in generated
    committed = env.repo.git("log", "-1", "--format=%B", "origin/main")
    assert refreshed.rstrip() in committed
    assert not env.gh_calls("pr", "create")
