"""The comparison record accounts for the approved cases and decision checks."""
from pathlib import Path

STORY = "FORGE-LEANINSTR-1"


def test_20_the_comparison_record_names_three_families_and_the_exit_checks():
    record = Path(__file__).resolve().parents[1] / "plans" / "FORGE-LEANINSTR-1-comparison.md"
    assert record.is_file(), "The instruction comparison needs a written record"
    text = record.read_text(encoding="utf-8")

    for ref in ("f5febb90d", "8d4d65a93", "50e6a76f9", "2c3b4dcdd", "fd8b32470", "fd8ef10cc"):
        assert ref in text, f"The comparison omits {ref}"
    assert "Sample-data prototype" in text

    exit_checks = text.split("## Exit checks", 1)[1].split("\n## ", 1)[0]
    rows = [tuple(cell.strip() for cell in line.strip("|").split("|"))
            for line in exit_checks.splitlines() if line.startswith("|")]
    decisions = {row[0]: row[1:] for row in rows[2:]}
    for model in ("GPT-6.2 Sol", "Claude Sonnet 5.5 low", "Claude Sonnet 5.5 high", "Gemini 4 Neon high"):
        assert model in decisions
        lower_input, acceptance, defects, safeguards = decisions[model]
        for outcome in (lower_input, acceptance, defects, safeguards):
            assert outcome in {"Pass", "Fail"}, f"{model} needs an exit decision for every check"
