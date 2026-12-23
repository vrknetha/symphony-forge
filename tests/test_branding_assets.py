"""Contract checks for SymphonyForge logo and diagram SVGs."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

STORY = "FORGE-REBRAND-1"

ASSETS = Path(__file__).resolve().parents[1] / "docs" / "assets"
BADGE_PATH = "M12 0 L46 0 L54 8 L54 42 L42 54 L8 54 L0 46 L0 12 Z"

LOGO_SVGS = (
    "logo/mark-dark.svg",
    "logo/mark-light.svg",
    "logo/wordmark-dark.svg",
    "logo/wordmark-light.svg",
)
HERO_SVGS = (
    "hero-dark.svg",
    "hero-light.svg",
)
OTHER_DIAGRAM_SVGS = (
    "factory-floor-dark.svg",
    "factory-floor-light.svg",
    "family-pairing-dark.svg",
    "family-pairing-light.svg",
)
SVG_NS = "{http://www.w3.org/2000/svg}"
THEME_PALETTES = {
    "dark": {
        "badge_fill": "#1E293B",
        "badge_stroke": "#475569",
        "badge_stroke_width": "1.5",
        "middle_bar_fill": "#F0F6FC",
        "wordmark_fills": ("#F8FAFC", "#94A3B8"),
        "card_fill": "#0D1117",
        "eyebrow_fill": "#E3B341",
    },
    "light": {
        "badge_fill": "#0F172A",
        "badge_stroke": None,
        "badge_stroke_width": None,
        "middle_bar_fill": "#FFFFFF",
        "wordmark_fills": ("#0F172A", "#64748B"),
        "card_fill": "#FFFFFF",
        "eyebrow_fill": "#B45309",
    },
}


def _theme_for(rel: str) -> str:
    if rel.endswith("-dark.svg"):
        return "dark"
    if rel.endswith("-light.svg"):
        return "light"
    raise AssertionError(f"{rel} missing -dark.svg or -light.svg suffix")


def _expected_bars(theme: str) -> list[tuple[str | None, ...]]:
    middle_fill = THEME_PALETTES[theme]["middle_bar_fill"]
    return [
        ("9.5", "29", "5", "13", "1.2", "#FF5A14"),
        ("17", "21", "5", "21", "1.2", "#FF9A24"),
        ("24.5", "12", "5", "30", "1.2", middle_fill),
        ("32", "19", "5", "23", "1.2", "#60A5FA"),
        ("39.5", "25", "5", "17", "1.2", "#3B82F6"),
    ]


def _parse_svg(rel: str) -> tuple[str, ET.Element]:
    text = (ASSETS / rel).read_text(encoding="utf-8")
    root = ET.fromstring(text)
    assert root.tag == f"{SVG_NS}svg", f"{rel} root tag is {root.tag}"
    return text, root


def _assert_no_stale_brand(rel: str, text: str) -> None:
    lowered = text.lower()
    assert "symphony forge" not in lowered, f"{rel} has stale 'Symphony Forge' text"
    assert "ember to steel" not in lowered, f"{rel} has stale 'Ember to Steel' text"


def _assert_forge_monolith_emblem(rel: str, root: ET.Element, theme: str) -> None:
    palette = THEME_PALETTES[theme]
    badge_groups = [
        (parent, path)
        for parent in root.iter()
        for path in parent
        if path.tag == f"{SVG_NS}path" and path.attrib.get("d") == BADGE_PATH
    ]
    assert badge_groups, f"{rel} missing Forge Monolith badge path"
    matched = False
    for parent, path in badge_groups:
        if path.attrib.get("fill") != palette["badge_fill"]:
            continue
        if path.attrib.get("stroke") != palette["badge_stroke"]:
            continue
        if path.attrib.get("stroke-width") != palette["badge_stroke_width"]:
            continue
        bars = [
            tuple(rect.attrib.get(k) for k in ("x", "y", "width", "height", "rx", "fill"))
            for rect in parent
            if rect.tag == f"{SVG_NS}rect"
        ]
        if bars == _expected_bars(theme):
            matched = True
            break
    assert matched, f"{rel} missing {theme}-theme Forge Monolith badge and 5 stepped bars"


def _assert_visible_brand_text(
    rel: str,
    root: ET.Element,
    expected_fill: str,
    required_exact: str | None = None,
) -> None:
    for el in root.iter(f"{SVG_NS}text"):
        content = "".join(el.itertext()).strip()
        if el.attrib.get("fill") != expected_fill:
            continue
        if required_exact is not None and content == required_exact:
            return
        if required_exact is None and ("SYMPHONYFORGE" in content or "SymphonyForge" in content):
            return
    target = required_exact or "SYMPHONYFORGE/SymphonyForge"
    raise AssertionError(f"{rel} missing visible {target} <text> with fill {expected_fill}")


def test_4_branding_assets():
    for rel in LOGO_SVGS:
        theme = _theme_for(rel)
        palette = THEME_PALETTES[theme]
        text, root = _parse_svg(rel)
        assert root.attrib.get("aria-label") == "SymphonyForge", f"{rel} missing aria-label"
        _assert_forge_monolith_emblem(rel, root, theme)
        _assert_no_stale_brand(rel, text)
        if rel.startswith("logo/mark-"):
            assert root.attrib.get("viewBox") == "0 0 160 160", f"{rel} unexpected viewBox"
        else:
            spans = [
                ("".join(el.itertext()), el.attrib.get("fill"))
                for el in root.iter(f"{SVG_NS}tspan")
            ]
            assert spans == [
                ("Symphony", palette["wordmark_fills"][0]),
                ("Forge", palette["wordmark_fills"][1]),
            ], f"{rel} wordmark spans mismatch: {spans!r}"

    for rel in HERO_SVGS:
        theme = _theme_for(rel)
        palette = THEME_PALETTES[theme]
        text, root = _parse_svg(rel)
        title = root.find(f"{SVG_NS}title")
        assert title is not None and title.text == "SymphonyForge — A software factory for your repository", rel
        card = root.find(f"{SVG_NS}rect")
        assert card is not None and card.attrib.get("fill") == palette["card_fill"], f"{rel} card fill mismatch"
        _assert_forge_monolith_emblem(rel, root, theme)
        _assert_visible_brand_text(rel, root, palette["eyebrow_fill"], "SYMPHONYFORGE · SOFTWARE FACTORY")
        _assert_no_stale_brand(rel, text)

    expected_titles = {
        "factory-floor-dark.svg": "The SymphonyForge factory floor",
        "factory-floor-light.svg": "The SymphonyForge factory floor",
        "family-pairing-dark.svg": "Builder and reviewer family pairing in SymphonyForge",
        "family-pairing-light.svg": "Builder and reviewer family pairing in SymphonyForge",
    }
    for rel in OTHER_DIAGRAM_SVGS:
        theme = _theme_for(rel)
        palette = THEME_PALETTES[theme]
        text, root = _parse_svg(rel)
        title = root.find(f"{SVG_NS}title")
        assert title is not None and title.text == expected_titles[rel], f"{rel} title mismatch"
        card = root.find(f"{SVG_NS}rect")
        assert card is not None and card.attrib.get("fill") == palette["card_fill"], f"{rel} card fill mismatch"
        _assert_forge_monolith_emblem(rel, root, theme)
        _assert_visible_brand_text(rel, root, palette["eyebrow_fill"])
        _assert_no_stale_brand(rel, text)

    repo_root = Path(__file__).resolve().parents[1]
    rebranded_files = (
        "README.md",
        "docs/guide.md",
        "docs/start.md",
        "docs/start-a-prototype.md",
        "docs/slack-pilot.md",
        "pyproject.toml",
        "companions/starters/pyproject.toml",
        "companions/ui/pyproject.toml",
        "companions/aws/pyproject.toml",
        "scripts/install-mac.sh",
        "scripts/install-windows.ps1",
        "src/forge/templates/skill.md",
        "src/forge/templates/run-reference.md",
        "src/forge/templates/settings-reference.md",
    )
    expected_destinations = {
        "README.md": ("https://github.com/knacklabs/symphonyforge/pull/105",),
        "docs/start.md": (
            "https://github.com/knacklabs/symphonyforge/blob/main/docs/start.md",
        ),
        "docs/start-a-prototype.md": (
            "https://raw.githubusercontent.com/knacklabs/symphonyforge/main/scripts/install-mac.sh",
            "https://raw.githubusercontent.com/knacklabs/symphonyforge/main/scripts/install-windows.ps1",
        ),
        "src/forge/templates/skill.md": (
            "https://github.com/knacklabs/symphonyforge/blob/main/docs/guide.md#what-a-read-only-turn-gets",
            "gh api repos/knacklabs/symphonyforge/contents/.github/ISSUE_TEMPLATE/forge-bug.md",
            "gh issue create --repo knacklabs/symphonyforge ",
            "https://raw.githubusercontent.com/knacklabs/symphonyforge/main/scripts/install-mac.sh",
            "https://raw.githubusercontent.com/knacklabs/symphonyforge/main/scripts/install-windows.ps1",
            "https://github.com/knacklabs/symphonyforge/blob/main/docs/guide.md#recovering-upgrades-from-the-retired-github-repository",
        ),
        "src/forge/templates/settings-reference.md": (
            "https://github.com/knacklabs/symphonyforge/blob/main/docs/guide.md#what-a-read-only-turn-gets",
        ),
    }
    retired_repos = ("vrknetha/symphony-forge", "knacklabs/symphony-forge")
    for rel in rebranded_files:
        text = (repo_root / rel).read_text(encoding="utf-8")
        assert "symphony forge" not in text.lower(), f"{rel} has stale 'Symphony Forge' text"
        check_text = text
        if rel == "src/forge/templates/run-reference.md":
            # PLUGIN updates '## Installing the mod' alongside src/forge/workflows/sync_output.py.
            before, _, after = text.partition("\n## Installing the mod\n")
            _, _, tail = after.partition("\n## ")
            check_text = before + ("\n## " + tail if tail else "")
        lowered_check = check_text.lower()
        for retired in retired_repos:
            assert retired not in lowered_check, f"{rel} has stale {retired!r} reference"
        for expected in expected_destinations.get(rel, ()):
            assert expected in check_text, f"{rel} missing expected destination {expected!r}"
