"""Owner-facing output from Forge's pull requests, board, and next command."""
import json
import re
import pytest
from test_close import CLEAN, STORY_DOC, blocked, body, env as env, finding, pr_section
from test_story import setup

STORY = "forge-s-pull-requests-and-status-output"

def _facts(tmp_path, repo):
    """Every item's facts by ID, finished ones included, as `forge board --out` writes them."""
    out = tmp_path / "board.json"
    result = repo.forge("board", "--out", str(out))
    assert result.returncode == 0, result.stderr
    return {row["id"]: row for parent in json.loads(out.read_text("utf-8"))["items"]
            for row in [parent, *parent["children"]]}


def test_1_pr_title_and_labeled_body(env):
    item, where = env.start_task()
    env.commit(where, "prices.py", "currency = '€'\n",
               "SHOP-T1: Show prices in euros abcdef123\n\nProof list:\n- 1: check: Read the price.")
    env.reviews(CLEAN)
    assert env.close(item).returncode == 0
    create = env.gh_calls("pr", "create")[-1]
    assert create[create.index("--title") + 1] == "Shoppers can save a basket: Save a basket"
    published = body(create)
    assert pr_section(published, "Summary").strip() == "Show prices in euros."
    changes = pr_section(published, "What changed")
    assert "Show prices in euros" in changes and "prices.py" in changes
    assert ".factory" not in changes and "plans/" not in changes
    assert ("Why: Shoppers lose their basket when they leave.\n"
            "Done when: Shoppers can save their basket with one click\n") in published


@pytest.mark.parametrize("why, expected", [
    ("The owner cannot tell which action to take from this very long pull request title "
     "when the first clause runs beyond the stated limit, with more details afterward",
     "The owner cannot tell which action to take from this very long pull"),
    ("Readers cannot tell what to do, because the title buries the action",
     "Readers cannot tell what to do, because the title buries the action"),
    ("x" * 80, "x" * 70),
])
def test_2_fix_title_is_at_most_seventy_characters(env, why, expected):
    item, _ = env.start_fix(why=why)
    env.reviews(CLEAN)
    assert env.close(item).returncode == 0
    create = env.gh_calls("pr", "create")[-1]
    title = create[create.index("--title") + 1]
    assert title == expected
    assert len(title) <= 70


@pytest.mark.parametrize("blocked_review", [False, True])
def test_3_review_block_opens_with_plain_verdict_and_no_hash(env, blocked_review):
    if blocked_review:
        env.use_local_tests()
    item, where = env.start_task()
    reviewed = env.repo.git("rev-parse", "HEAD", cwd=where)
    env.reviews(blocked(finding("P1", "A greeting is missing")) if blocked_review else CLEAN)
    assert env.close(item).returncode == (1 if blocked_review else 0)
    review = body(env.gh_calls("pr", "create")[-1]).split("<!-- forge:begin -->\n", 1)[1]
    review = re.sub(r"<!--.*?-->", "", review, flags=re.S)
    # A clean review now opens with one count line instead of "The review found no serious problems."
    verdict = ("The review found serious problems." if blocked_review
               else "Review: clean, 0 dismissed, 0 advice.")
    assert pr_section(review, "Verification").startswith(f"{verdict}\n")
    assert reviewed[:12] not in review


def test_4_promoted_spec_task_is_named_spec(repo):
    # Promotion no longer adds an entry; it inherits the committed roadmap entry.
    setup(repo, keys=("SHOP", "PRODUCT"))
    fix = repo.path.parent / "repo-fix-write-spec"
    repo.git("worktree", "add", "-q", "-b", "fix/write-spec", str(fix), "main")
    state = fix / ".factory/fixes/write-spec.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"why": "Write the product spec", "done_when": "The spec is ready"}))
    repo.git("add", "-A", cwd=fix)
    repo.git("commit", "-q", "-m", "Write spec", cwd=fix)
    result = repo.forge("story", "new", "PRODUCT", "--from-fix", "write-spec")
    assert result.returncode == 0, result.stderr
    assert "| SPEC |" in repo.git("show", "story/PRODUCT:plans/PRODUCT.md")
    assert repo.git("branch", "--list", "task/PRODUCT-SPEC")


def test_5_board_links_items_to_pull_requests(repo, gh, tmp_path):
    setup(repo)
    repo.write("forge.toml", (repo.path / "forge.toml").read_text(encoding="utf-8")
               + 'checks = ["tests"]\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "-q", "-m", "Check pull requests")
    repo.git("push", "-q", "origin", "main")
    fix = repo.path.parent / "repo-fix-tidy-up"
    repo.git("worktree", "add", "-q", "-b", "fix/tidy-up", str(fix), "main")
    state = fix / ".factory/fixes/tidy-up.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"branch": "fix/tidy-up", "why": "Tidy up",
                                 "status": "waiting for checks"}))
    head = repo.git("rev-parse", "HEAD", cwd=fix)
    gh.respond("pr", "list", "--state", "merged", "--limit", "1000", stdout="[]")
    gh.respond("pr", "list", "--state", "open", "--limit", "1000", stdout=json.dumps([{
                   "headRefName": "fix/tidy-up", "state": "OPEN", "title": "Tidy up",
                   "headRefOid": head,
                   "url": "https://github.com/acme/shop/pull/7"}]))
    # Open checks now come from the cached GraphQL query (FORGE-MOD-1), rather than
    # the old latest-25-of-all-states request. Links and ready-to-merge remain required.
    gh.respond("api", "graphql", stdout=json.dumps({"data": {"repository": {
        "pullRequests": {"nodes": [{"headRefName": "fix/tidy-up", "headRefOid": head,
            "title": "Tidy up", "url": "https://github.com/acme/shop/pull/7", "commits": {
            "nodes": [{"commit": {"oid": head, "statusCheckRollup": {"contexts": {"nodes": [
                {"__typename": "CheckRun", "databaseId": 7, "name": "tests",
                 "status": "COMPLETED", "conclusion": "SUCCESS",
                 "completedAt": "2026-09-27T10:00:00Z"}]}}}}]}}]}}}}))
    gh.respond("pr", "list", "--state", "merged", "--limit", "25", "--json",
               "headRefName,headRefOid,state,title,body,mergedAt,mergedBy,url,files,statusCheckRollup", exit=1,
               stderr="GitHub timed out on the detailed bulk request")
    fix = _facts(tmp_path, repo)["tidy-up"]
    assert (fix["title"], fix["pr"]["url"]) == ("Tidy up", "https://github.com/acme/shop/pull/7")
    calls = [call for call in gh.calls() if call[:2] == ["pr", "list"]]
    # One board snapshot: one open list and seven weekly searches.
    assert len(calls) == 8
    assert len(gh.calls("api", "graphql", query="pullRequests(first: 25")) == 1


def test_6_next_requires_a_close_receipt_and_names_findings(repo, gh):
    setup(repo)
    fix = repo.path.parent / "repo-fix-tidy-up"
    repo.git("worktree", "add", "-q", "-b", "fix/tidy-up", str(fix), "main")
    state = fix / ".factory/fixes/tidy-up.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"branch": "fix/tidy-up", "why": "Tidy up", "status": "ready"}))
    gh.respond("pr", "list", "--state", "merged", stdout="[]")
    gh.respond("pr", "list", "--state", "open", stdout=json.dumps([{
        "headRefName": "fix/tidy-up", "url": "https://github.com/acme/shop/pull/7"}]))
    result = repo.forge("next")
    assert result.returncode == 0, result.stderr
    # A saved ready label formerly granted readiness. The coordinator now requires
    # a matching close receipt; successful close is exercised by test_7 below.
    assert "The fix tidy-up is waiting for its checks.\nNext: forge close tidy-up" in result.stdout
    assert "ready to merge" not in result.stdout
    state.write_text(json.dumps({"branch": "fix/tidy-up", "why": "Tidy up", "status": "fixing",
                                 "review": {"findings": [{"priority": "P1", "title": "Missing greeting"}],
                                            "dismissals": []}}))
    result = repo.forge("next")
    assert "Missing greeting" in result.stdout


def test_7_next_names_pr_after_successful_close(env):
    item, _ = env.start_fix()
    env.reviews(CLEAN)
    assert env.close(item).returncode == 0
    env.gh.respond("pr", "list", "--state", "open", stdout=json.dumps([{
        "headRefName": "fix/tidy-readme", "url": "https://github.com/acme/shop/pull/7",
        "isDraft": False, "statusCheckRollup": [
            {"name": name, "conclusion": "SUCCESS", "completedAt": "2026-09-27T10:00:00Z"}
            for name in ("tests", "forge-pr-check")]}]))
    result = env.repo.forge("next")
    assert result.returncode == 0, result.stderr
    assert "ready to merge: https://github.com/acme/shop/pull/7" in result.stdout


def test_8_next_names_finding_after_close_stops(env):
    item, _ = env.start_approved_task(STORY_DOC)
    env.reviews(blocked(finding("P1", "A greeting is missing")))
    assert env.close(item).returncode == 1
    result = env.repo.forge("next")
    assert result.returncode == 0, result.stderr
    assert "Close stopped on SHOP/T1: A greeting is missing." in result.stdout


def test_9_board_keeps_finished_fixes_with_their_pull_requests_beside_active_work(repo, gh, tmp_path):
    setup(repo, keys=("OLD", "LIVE"))
    repo.write("plans/roadmap.json", json.dumps({"items": [
        {"key": "OLD", "title": "An earlier story"},
        {"key": "LIVE", "title": "A current story"}]}))
    repo.write(".factory/stories/OLD/story.json", json.dumps({
        "title": "An earlier story", "status": "done", "finished": "2026-09-26T10:00:00Z"}))
    repo.write(".factory/stories/LIVE/story.json", json.dumps({
        "title": "A current story", "status": "planning"}))
    repo.write(".factory/fixes/finished-fix.json", json.dumps({
        "branch": "fix/finished-fix", "why": "A finished fix", "status": "ready"}))
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Track current work")
    repo.git("push", "-q", "origin", "main")
    active = repo.path.parent / "repo-fix-active-fix"
    repo.git("worktree", "add", "-q", "-b", "fix/active-fix", str(active), "main")
    state = active / ".factory/fixes/active-fix.json"
    state.write_text(json.dumps({"branch": "fix/active-fix", "why": "An active fix",
                                 "status": "working"}))
    gh.respond("pr", "list", stdout=json.dumps([{
        "headRefName": "fix/finished-fix", "state": "MERGED", "title": "A finished fix",
        "url": "https://github.com/acme/shop/pull/8",
        "mergedAt": "2026-09-26T10:00:00Z"}]))
    rows = _facts(tmp_path, repo)
    finished, active = rows["finished-fix"], rows["active-fix"]
    assert (finished["title"], finished["state"], finished["pr"]["url"]) == (
        "A finished fix", "done", "https://github.com/acme/shop/pull/8")
    assert (active["title"], active["state"]) == ("An active fix", "in progress")
    assert (rows["LIVE"]["state"], rows["OLD"]["state"]) == ("planning", "done")
