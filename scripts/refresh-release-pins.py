"""Refresh the current release pins in Forge's source checkout."""

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VERSION = r"[0-9]+\.[0-9]+\.[0-9]+"


def one_match(text, pattern, path):
    matches = list(re.finditer(pattern, text, re.MULTILINE))
    if len(matches) != 1:
        raise SystemExit(f"{path}: expected one match for {pattern}, found {len(matches)}. No pins were written.")
    return matches[0]


def refresh():
    source = "src/forge/__init__.py"
    version = one_match((ROOT / source).read_text(encoding="utf-8"),
                        rf'^__version__ = "({VERSION})"$', source)[1]
    fields = {
        "scripts/install-mac.sh": [(r"^FORGE_VERSION=({version})(?=\r?$)", "")],
        "scripts/install-windows.ps1": [(r"^\$ForgeVersion = '({version})'(?=\r?$)", "")],
        ".claude-plugin/marketplace.json": [
            (r'^\s*"version": "({version})",', ""),
            (r'^\s*"ref": "(v{version})"', "v"),
        ],
        "src/forge/mod/.claude-plugin/plugin.json": [(r'^  "version": "({version})",', "")],
        "forge.toml": [(r'^version = "(v{version})"(?=\r?$)', "v")],
        "companions/legacy-shim/pyproject.toml": [(r'^dependencies = \["symphonyforge==({version})"\]$', "")],
        "uv.lock": [(r'^version = "({version})"(?=\r?$)', "")],
        "README.md": [
            (r"^See the \[(v{version}) release notes\]", "v"),
            (r"^See the \[v{version} release notes\]\(src/forge/release-notes/(v{version})\.md\)", "v"),
        ],
        "docs/guide.md": [(r"^uv tool install symphony-forge==({version})(?=\r?$)", "")],
    }
    sections = {
        ".claude-plugin/marketplace.json": r'^    \{\r?\n      "name": "symphony-forge",[\s\S]*?^    \}',
        "uv.lock": r'^\[\[package\]\]\r?\nname = "symphonyforge"\r?\n[\s\S]*?(?=^\[\[package\]\]|\Z)',
    }
    updates = {}
    for path, pins in fields.items():
        target = ROOT / path
        original = target.read_bytes().decode("utf-8")
        start, end = (one_match(original, sections[path], path).span()
                      if path in sections else (0, len(original)))
        section = original[start:end]
        for pattern, prefix in pins:
            first, last = one_match(section, pattern.replace("{version}", VERSION), path).span(1)
            section = section[:first] + prefix + version + section[last:]
        updated = original[:start] + section + original[end:]
        if updated != original:
            updates[target] = updated

    for target, updated in updates.items():
        target.write_bytes(updated.encode("utf-8"))


if __name__ == "__main__":
    refresh()
