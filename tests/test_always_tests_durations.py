"""Every always-tests entry has valid recorded timings in .test_durations."""
import json
import tomllib
from pathlib import Path

STORY = "FIX-ALWAYS-TESTS-DURATIONS"
ROOT = Path(__file__).resolve().parents[1]
ONE_GROUP_LIMIT_SECONDS = 8 * 60


def test_1_always_tests_are_covered_by_test_durations():
    cfg = tomllib.loads((ROOT / "forge.toml").read_text(encoding="utf-8"))
    listing = ROOT / ".forge" / "always-tests.txt"
    entries = list(dict.fromkeys(
        cfg.get("always_test", [])
        + [line.strip() for line in listing.read_text(encoding="utf-8").splitlines() if line.strip()]
    ))
    assert entries, "Expected at least one entry in .forge/always-tests.txt"

    durations = json.loads((ROOT / ".test_durations").read_text(encoding="utf-8"))
    assert isinstance(durations, dict), ".test_durations must be a JSON object"

    selected = {name: (name + "::", name + "[") for name in entries}
    covered: set[str] = set()
    invalid: list[str] = []
    total = 0.0
    for node, seconds in durations.items():
        matches = {name for name, prefixes in selected.items()
                   if node == name or node.startswith(prefixes)}
        if not matches:
            continue
        if type(seconds) not in (int, float) or not 0 <= seconds < ONE_GROUP_LIMIT_SECONDS:
            invalid.append(f"{node}={seconds!r}")
            continue
        covered.update(matches)
        total += seconds

    uncovered = sorted(selected.keys() - covered)
    assert not invalid, f"Invalid .test_durations entries for always-tests: {invalid}"
    assert not uncovered, (
        "Refresh .test_durations: these always-tests entries have no recorded duration "
        f"(so short_pytest_selection returns False): {uncovered}"
    )
    assert total < ONE_GROUP_LIMIT_SECONDS, (
        f"Always-tests recorded durations total {total:.1f}s, "
        f"at or above the {ONE_GROUP_LIMIT_SECONDS}s one-group limit"
    )
