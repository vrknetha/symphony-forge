"""Live app CI contracts exercised through the forge command."""

from __future__ import annotations

import json

STORY = "FORGE-LIVE-1"


def _configured(repo, checks: list[str]) -> None:
    repo.write("forge.toml", f'version = "{repo.forge("--version").stdout.split()[-1]}"\n'
               'repo = "client"\nworkers = "claude"\ntest = "make check"\n'
               f"checks = {json.dumps(checks)}\ninterfaces = []\n")
    repo.git("add", "forge.toml")
    repo.git("commit", "--allow-empty", "-q", "-m", "Configure Forge")


def test_3_forge_branches_require_a_started_record(repo, tmp_path):
    _configured(repo, ["forge-pr-check"])
    base = repo.git("rev-parse", "HEAD")
    branch = "fix/untracked"
    where = tmp_path / branch.replace("/", "-")
    repo.git("worktree", "add", "-q", "-b", branch, str(where))
    (where / "README.md").write_text(f"# {branch}\n", encoding="utf-8")
    repo.git("add", "README.md", cwd=where)
    repo.git("commit", "--allow-empty", "-q", "-m", "Update readme", cwd=where)
    checked = repo.forge("hook", "pr-check", "--base", base, "--head",
                         repo.git("rev-parse", "HEAD", cwd=where), "--branch", branch)
    assert checked.returncode == 1
    assert "Forge did not start fix/untracked" in checked.stderr


def test_5_only_named_tests_job_ships_and_doctor_compares_protection(repo, gh, tmp_path,
                                                                     monkeypatch):
    _configured(repo, ["lint", "forge-pr-check"])
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    repo.git("checkout", "-q", "-b", "fix/ci-configuration")
    assert repo.forge("sync").returncode == 0
    workflow = (repo.path / ".github/workflows/forge.yml").read_text(encoding="utf-8")
    assert "\n  tests:\n" not in workflow
    review = (repo.path / ".github/workflows/forge-review.yml").read_text(encoding="utf-8")
    assert "\n  forge-pr-check:\n" in review

    endpoint = "repos/{owner}/{repo}/branches/main/protection"
    gh.respond("api", endpoint, stdout=json.dumps({"required_status_checks": {
        "checks": [{"context": "lint"}, {"context": "forge-pr-check"},
                   {"context": "security"}]}}))
    mismatch = repo.forge("doctor")
    assert "security" in mismatch.stdout
    assert "branch protection" in mismatch.stdout.lower()
    assert "forge.toml" in mismatch.stdout
    assert "impeccable is required" not in mismatch.stdout
    assert "emil-design-eng is required" not in mismatch.stdout

    gh.respond("api", endpoint, stdout=json.dumps({"required_status_checks": {
        "checks": [{"context": "lint"}, {"context": "forge-pr-check"}]}}))
    matching = repo.forge("doctor")
    assert "branch protection" not in matching.stdout.lower()

    gh.respond("api", endpoint, exit=1, stdout=json.dumps({
        "message": "Branch not protected", "status": "404"}))
    unprotected = repo.forge("doctor")
    assert unprotected.returncode == 1
    assert "protection requires none" in unprotected.stdout
    assert "reconcile checks in forge.toml with branch protection" in unprotected.stdout

    gh.respond("api", endpoint, stdout=json.dumps({"required_status_checks": {
        "checks": [{"context": "lint"}, {"context": "forge-pr-check"}]}}))
    (repo.path / "web").mkdir()
    backend = repo.forge("doctor")
    assert "impeccable is required" not in backend.stdout
    assert "emil-design-eng is required" not in backend.stdout

    repo.write("web/package.json", '{"name":"web"}\n')
    web = repo.forge("doctor")
    # This command test owns workflow/protection checks as a web app appears.
    # Sync already supplied the design skills, so detecting the web app must not
    # invent a missing dependency. Global discovery has its own doctor test;
    # retain this lifecycle case without adding a test or production seam.
    for name in ("impeccable", "emil-design-eng"):
        assert f"{name} is required for UI work" not in web.stdout

    repo.write("package.json", '{"dependencies":{"react":"*"}}\n')
    frontend = repo.forge("doctor")
    for name in ("impeccable", "emil-design-eng"):
        assert f"{name} is required for UI work" not in frontend.stdout

    repo.write("forge.toml", (repo.path / "forge.toml").read_text(encoding="utf-8").replace(
        '["lint", "forge-pr-check"]', '["tests", "forge-pr-check"]'))
    assert repo.forge("sync").returncode == 0
    workflow = (repo.path / ".github/workflows/forge.yml").read_text(encoding="utf-8")
    assert "\n  tests:\n" in workflow
    assert '- run: "forge test --change"' in workflow
