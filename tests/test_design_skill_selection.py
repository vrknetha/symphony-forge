"""Setup commits the design skills relevant to the app."""
import pytest

from test_setup import _fresh_client

STORY = "FORGE-DESIGNSKILLS-1"
WEB = set("""
animate choreograph gestures remove-animations animation-performance fix-layout-shift
mobile-native break-ui review-animations improve-animations find-animation-opportunities pick-ui-library
""".split())
BASE = {"impeccable", "emil-design-eng"}


# Unlike test_design_skills, this catches wrong stack selection in the committed
# client paths after init and adoption. It needs no production seam.
@pytest.mark.platform
@pytest.mark.parametrize("stack", ["plain", "web", "expo", "swift", "both"])
def test_2_setup_installs_only_the_companion_skills_for_the_app(repo, gh, tmp_path, stack):
    expected = BASE.copy()
    inputs = {}
    if stack in ("plain", "web"):
        args = ("--starter", "python") if stack == "web" else ()
        client, result = _fresh_client(repo, gh, tmp_path, *args)
        if stack == "web":
            expected |= WEB
    else:
        inputs = {"node_modules/dependency/package.json": '{"dependencies":{"expo":"*"}}',
                  "dist/Generated.swift": "// build output",
                  "apps/invalid/package.json": "invalid",
                  "apps/example/keep.txt": "live app content"}
        if stack in ("expo", "both"):
            inputs["apps/mobile/package.json"] = '{"dependencies":{"expo":"*"}}'
            expected |= WEB | {"animate-expo"}
        if stack in ("swift", "both"):
            inputs["apps/ios/App.swift"] = "struct App {}"
            expected.add("write-swift")
        for path, content in inputs.items():
            repo.write(path, content)
        repo.git("add", "-f", "--", *inputs)
        repo.git("commit", "-qm", "Add live app")
        base = repo.git("rev-parse", "HEAD")
        repo.git("push", "origin", "main")
        gh.respond("api", stdout="{}")
        result = repo.forge("init", "--actions", "yes", "--test", "echo ok", "--checks", "tests",
                            "--interfaces", "api/routes/**", "--approver", "Owner", "--merger", "Owner")
        client = repo.path.parent / f"{repo.path.name}-fix-adopt-forge"
        assert repo.git("rev-parse", "main", "origin/main").split() == [base, base]
    assert result.returncode == 0, result.stdout + result.stderr
    for path, content in inputs.items():
        assert repo.git("show", f"HEAD:{path}", cwd=client) == content
    for host in (".claude", ".codex"):
        paths = repo.git("ls-tree", "-r", "--name-only", "HEAD", "--", f"{host}/skills", cwd=client).splitlines()
        seen = {path.split("/")[2] for path in paths if path.endswith("/SKILL.md")}
        assert seen & (BASE | WEB | {"animate-expo", "write-swift", "prototype"}) == expected
        for name in expected - BASE:
            folder = f"{host}/skills/{name}"
            notice = repo.git("show", f"HEAD:{folder}/FORGE-NOTICE.md", cwd=client)
            assert f"skills/{name}" in notice and "f2a50de0df80919bea4a498af1c7d2b38bce5ebf" in notice
            assert "Permission is hereby granted" in repo.git("show", f"HEAD:{folder}/LICENSE.md", cwd=client)
    ignored = set(repo.git("show", "HEAD:.gitignore", cwd=client).splitlines())
    if "fix-layout-shift" in expected:
        assert {"auth.json", "**/out/layout-shift/"} <= ignored
        assert repo.git("check-ignore", "auth.json", "out/layout-shift/before/report.md",
                        "apps/web/out/layout-shift/before/report.md", cwd=client).splitlines() == [
            "auth.json", "out/layout-shift/before/report.md", "apps/web/out/layout-shift/before/report.md"
        ]
    else:
        assert not ({"auth.json", "**/out/layout-shift/"} & ignored)
