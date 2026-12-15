"""The shipped job and live board use GitHub's run history and dispatch receipt."""
import json
import os
import subprocess
from datetime import datetime, timezone
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlsplit

import pytest
import yaml

from conftest import REAL_UV, ROOT
from test_board_server import client, live  # noqa: F401
from test_close import env  # noqa: F401
from test_story import worktree
from test_upgrade_command import NAME, RELEASE, unsynced_up  # noqa: F401

STORY = "FORGE-FULLRUNSTART-1"
FALLBACK = ".github/workflows/forge-nightly-fallback.yml"
BASE = "https://github.com/acme/shop"
ACTIONS = "repos/{owner}/{repo}/actions"

BROWSER = """
import os
import sys
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import expect, sync_playwright

url, state, target = sys.argv[1:]

def tab_to(page, link):
    for _ in range(40):
        page.keyboard.press("Tab")
        if link.evaluate("link => document.activeElement === link"):
            assert link.evaluate("link => getComputedStyle(link).outlineStyle !== 'none'")
            return
    raise AssertionError("Tab did not reach the nightly full test link")

with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", executable_path=os.environ.get("PLAYWRIGHT_CHROME_EXECUTABLE_PATH"),
                                headless=True, args=["--no-sandbox"])
    try:
        for theme in ("light", "dark"):
            page = browser.new_page(viewport={"width": 900, "height": 900}, color_scheme=theme)
            page.goto(url)
            expect(page.get_by_role("status").filter(has_text="Live")).to_be_visible(timeout=60000)
            if state in ("accepted", "retained"):
                link = page.get_by_role("link", name="View the full test run")
                expect(link).to_have_attribute("href", target)
                tab_to(page, link)
            elif state == "clear":
                expect(page.get_by_text("Nightly full tests are overdue")).to_have_count(0)
                expect(page.get_by_text("If no full test run appears", exact=False)).to_have_count(0)
            else:
                overdue = page.get_by_text("Nightly full tests are overdue", exact=True)
                if state in ("missing", "pending"):
                    expect(overdue).to_be_visible()
                if state == "list_error":
                    expect(overdue).to_have_count(0)
                guidance = page.get_by_text("If no full test run appears", exact=False)
                if state == "pending":
                    expect(guidance).to_have_count(0)
                else:
                    expect(guidance).to_be_visible()
                    actions = page.get_by_role("link", name="Open GitHub Actions")
                    expect(actions).to_have_attribute("href", target.split("/runs/")[0])
                    tab_to(page, actions)
            if state in ("accepted", "missing"):
                contrast = Axe().run(page, context="section:has([data-focus='nightly-full-run-link'])",
                                     options={"runOnly": ["color-contrast"]}).response["violations"]
                assert not contrast, (theme, contrast)
            page.close()
    finally:
        browser.close()
"""


def run(number, at="03:30:00", event="schedule", branch="main", status="queued"):
    return dict(id=number, created_at=f"2030-01-01T{at}Z", head_branch=branch, event=event,
                status=status, html_url=f"{BASE}/actions/runs/{number}", run_attempt=1)


class GitHub:
    """Answers the API at its HTTP edge and records every dispatch request."""
    def __init__(self):
        self.full = []
        self.checks = [run(42)]
        self.dispatches = []
        self.error = None
        self.list_error = None

    def open(self, request, *, timeout):
        path = urlsplit(request.full_url).path
        if path.endswith("/forge.yml/dispatches"):
            self.dispatches.append(json.loads(request.data))
            if self.error:
                raise self.error
            return BytesIO(b'{"workflow_run_id":99}')
        if path.endswith("/forge.yml/runs"):
            if self.list_error:
                raise self.list_error
            runs = self.full
        elif path.endswith("/forge-nightly-fallback.yml/runs"):
            runs = self.checks
        else:
            raise AssertionError(request.full_url)
        return BytesIO(json.dumps(dict(total_count=len(runs), workflow_runs=runs)).encode())

    def execute(self, root, tmp_path, at="03:31:00", number=42, attempt=1):
        workflow = yaml.safe_load((root / FALLBACK).read_text("utf-8"))
        assert workflow[True] == {"schedule": [{"cron": "30 3 * * *"}]}  # YAML 1.1 parses "on" as true.
        job, = workflow["jobs"].values()
        assert job["permissions"] == {"actions": "write"}
        step = next(step for step in job["steps"] if step.get("id") == "check")
        output = tmp_path / "github-output"
        output.write_text("", "utf-8")

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromisoformat(f"2030-01-01T{at}+00:00").astimezone(tz or timezone.utc)

        env = dict(GITHUB_API_URL="https://api.github.com", GITHUB_REPOSITORY="acme/shop", GH_TOKEN="fixture",
                   DEFAULT_BRANCH="main", GITHUB_EVENT_NAME="schedule", GITHUB_RUN_ATTEMPT=str(attempt),
                   GITHUB_RUN_ID=str(number), GITHUB_OUTPUT=str(output))
        with patch.dict(os.environ, env), patch("datetime.datetime", Clock), patch("urllib.request.urlopen", self.open):
            try:
                exec(compile(step["run"], FALLBACK, "exec"), {})
            except SystemExit as stopped:
                if stopped.code:
                    return stopped.code, output.read_text("utf-8")
        return 0, output.read_text("utf-8")


@pytest.mark.parametrize("result", ["accepted", "retained", "rejected", "unreadable", "pending", "missing",
                                    "clear", "list_error"])
def test_1_starts_the_overdue_run_and_shows_its_result(client, gh, tmp_path, monkeypatch, result):
    github = GitHub()
    if result in ("rejected", "clear"):
        github.error = HTTPError("https://api.github.com", 403, "Forbidden", {}, None)
    if result == "unreadable":
        github.error = TimeoutError()
    if result in ("accepted", "retained", "rejected", "unreadable", "clear"):
        status, output = github.execute(client.path, tmp_path)
        assert github.dispatches == [{"ref": "main", "return_run_details": True}]
        if result in ("accepted", "retained"):
            assert status == 0 and output == "run_id=99\n"
            job, = yaml.safe_load((client.path / FALLBACK).read_text("utf-8"))["jobs"].values()
            confirmation = next(step["name"] for step in job["steps"]
                                if "steps.check.outputs.run_id" in step.get("name", ""))
            steps = [{"name": confirmation.replace("${{ steps.check.outputs.run_id }}", "99"),
                      "conclusion": "success"}]
        else:
            assert status and not output
            steps = []
    else:
        steps = []
    if result in ("clear", "retained"):
        github.full = [run(100, "03:45:00", event="workflow_dispatch")]
    if result == "missing":
        github.checks = []
    for check in github.checks:
        check["status"] = "in_progress" if result == "pending" else "completed"
        check.update(path=FALLBACK, name="Forge nightly full test fallback", workflow_id=2)
        if result in ("rejected", "unreadable"):
            check["conclusion"] = "failure"
        if result == "retained":
            check["run_attempt"] = 2
    gh.respond("api", f"{ACTIONS}/runs", "--method", "GET",
               stdout=json.dumps({"workflow_runs": github.checks}))
    for workflow, runs, events in [("forge.yml", github.full, ("schedule", "workflow_dispatch")),
                                   ("forge-nightly-fallback.yml", github.checks, ("schedule",))]:
        for event in events:
            rows = [r for r in runs if r["event"] == event]
            unreadable = workflow == "forge.yml" and (result == "list_error" or (result == "clear" and event == "schedule"))
            gh.respond("api", f"{ACTIONS}/workflows/{workflow}/runs", "--method", "GET", "--raw-field",
                       f"event={event}", stdout=json.dumps({"workflow_runs": rows, "total_count": len(rows)}),
                       exit=int(unreadable))
    gh.respond("api", f"{ACTIONS}/runs/42/attempts/1/jobs",
               stdout=json.dumps({"jobs": [{"steps": steps}]}))
    gh.respond("repo", "view", "--json", "url", "--jq", ".url", stdout=BASE)
    monkeypatch.setenv("FORGE_NOW", "2030-01-01T04:00:00+00:00")
    if result == "rejected":
        next_step = client.forge("next")
        assert next_step.returncode == 0, next_step.stdout + next_step.stderr
        assert "forge-nightly-fallback.yml" not in next_step.stdout
    with live(client) as url:
        shown = subprocess.run([REAL_UV or "uv", "run", "--no-project", "--python", "3.11", "--with",
                                "playwright==1.55.0", "--with", "axe-playwright-python==0.1.4",
                                "python", "-c", BROWSER, url, result,
                                f"{BASE}/actions/runs/99"], capture_output=True, text=True, timeout=300)
    assert shown.returncode == 0, shown.stdout + shown.stderr


def test_2_skips_a_run_already_covered(client, tmp_path):
    github = GitHub()
    assert github.execute(client.path, tmp_path, at="03:29:59") == (0, "")
    for event, status in [("schedule", "queued"), ("workflow_dispatch", "in_progress"),
                          ("schedule", "completed")]:
        github.full = [run(43, "03:00:00", event, status=status)]
        assert github.execute(client.path, tmp_path) == (0, "")
    assert github.dispatches == []

    github.list_error = TimeoutError()
    status, receipt = github.execute(client.path, tmp_path)
    assert status and not receipt and github.dispatches == []
    github.list_error = None

    github.full = [run(43, "02:59:59"), run(44, event="pull_request"),
                   run(45, branch="feature"), {**run(46), "created_at": "2030-01-02T03:00:00Z"}]
    github.error = TimeoutError()
    status, receipt = github.execute(client.path, tmp_path, at="03:30:00")
    assert status and not receipt
    github.checks.append(run(47, "03:32:00"))
    assert github.execute(client.path, tmp_path, attempt=2) == (0, "")
    assert github.execute(client.path, tmp_path, at="03:33:00", number=47) == (0, "")
    assert github.dispatches == [{"ref": "main", "return_run_details": True}]


def test_3_ships_the_fallback_at_upgrade_and_removes_it_on_sync(unsynced_up):
    upgrade = unsynced_up
    source = ROOT / "tests/fixtures/adopted-v1.2.2/client/forge.toml"
    settings = source.read_text("utf-8")
    upgrade.on_main("forge.toml", 'runner = "custom-runner"\ntest_place = "ci"\n' + settings)
    assert not (upgrade.repo.path / FALLBACK).exists()
    result = upgrade.run(RELEASE)
    assert result.returncode == 0, result.stdout + result.stderr
    job, = yaml.safe_load(upgrade.show(FALLBACK))["jobs"].values()
    assert job["runs-on"] == "custom-runner"
    where = worktree(upgrade.repo, f"fix/{NAME}")
    config = where / "forge.toml"
    config.write_text('full_suite_workflow = "nightly.yml"\n' + config.read_text("utf-8"), "utf-8")
    synced = upgrade.repo.forge("sync", cwd=where)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    assert not (where / FALLBACK).exists()
