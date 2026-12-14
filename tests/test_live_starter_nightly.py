"""Forge's live starter checks have a nightly home outside generated CI."""
from pathlib import Path
import re
import tomllib

from test_testplace_workflow import _jobs

STORY = "FIX-WINDOWS-AND-LIVE-TESTS-NIGHTLY"
ROOT = Path(__file__).resolve().parents[1]


def test_1_live_starter_checks_run_nightly_outside_the_full_suite():
    smoke = (ROOT / ".github/workflows/starter-smoke.yml").read_text("utf-8")
    invite = re.search(r"^          - name: organisation-invites-smoke\n(.*?)(?=^          -|\Z)",
                       smoke, re.M | re.S)
    assert invite and ("tests/test_defaults_organisations.py::"
                       "test_2_admins_invite_by_email_and_members_cannot_change_roles_or_invite"
                       in invite[1])
    assert "FORGE_STARTER_LIVE: '1'" in smoke
    full = (ROOT / ".github/workflows/forge.yml").read_text("utf-8")
    assert "FORGE_STARTER_LIVE" not in full
    settings = tomllib.loads((ROOT / "forge.toml").read_text("utf-8"))
    checks = settings.get("checks", [])
    place = settings.get("test_place", "ci" if any(
        check != "forge-pr-check" for check in checks) else "local")
    if place == "ci":
        jobs = _jobs(full)
        assert "timeout-minutes:" not in jobs["full-suite"]
        assert "    timeout-minutes: 45\n" in jobs["tests"]
