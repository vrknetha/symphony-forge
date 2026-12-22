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


def _parse_svg(rel: str) -> tuple[str, ET.Element]:
    text = (ASSETS / rel).read_text(encoding="utf-8")
    root = ET.fromstring(text)
    assert root.tag == f"{SVG_NS}svg", f"{rel} root tag is {root.tag}"
    return text, root


def _has_badge_path(root: ET.Element) -> bool:
    return any(elem.attrib.get("d") == BADGE_PATH for elem in root.iter(f"{SVG_NS}path"))


def test_4_branding_assets():
    for rel in LOGO_SVGS:
        text, root = _parse_svg(rel)
        assert root.attrib.get("aria-label") == "SymphonyForge", f"{rel} missing aria-label"
        assert _has_badge_path(root), f"{rel} missing Forge Monolith badge path"
        assert "symphony forge" not in text.lower(), f"{rel} has stale 'Symphony Forge' text"
        assert "ember to steel" not in text.lower(), f"{rel} has stale 'Ember to Steel' text"
        if rel.startswith("logo/mark-"):
            assert root.attrib.get("viewBox") == "0 0 160 160", f"{rel} unexpected viewBox"
        else:
            wordmark_text = "".join(
                "".join(el.itertext()) for el in root.iter(f"{SVG_NS}text")
            )
            assert wordmark_text == "SymphonyForge", f"{rel} wordmark text is {wordmark_text!r}"

    for rel in HERO_SVGS:
        text, root = _parse_svg(rel)
        title = root.find(f"{SVG_NS}title")
        assert title is not None and title.text == "SymphonyForge — A software factory for your repository", rel
        assert _has_badge_path(root), f"{rel} missing Forge Monolith badge path"
        assert "SYMPHONYFORGE · SOFTWARE FACTORY" in text, f"{rel} missing updated eyebrow"
        assert "symphony forge" not in text.lower(), f"{rel} has stale 'Symphony Forge' text"
        assert "ember to steel" not in text.lower(), f"{rel} has stale 'Ember to Steel' text"

    expected_titles = {
        "factory-floor-dark.svg": "The SymphonyForge factory floor",
        "factory-floor-light.svg": "The SymphonyForge factory floor",
        "family-pairing-dark.svg": "Builder and reviewer family pairing in SymphonyForge",
        "family-pairing-light.svg": "Builder and reviewer family pairing in SymphonyForge",
    }
    for rel in OTHER_DIAGRAM_SVGS:
        text, root = _parse_svg(rel)
        title = root.find(f"{SVG_NS}title")
        assert title is not None and title.text == expected_titles[rel], f"{rel} title mismatch"
        assert "symphony forge" not in text.lower(), f"{rel} has stale 'Symphony Forge' text"
