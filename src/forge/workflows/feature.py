"""Copy a named feature from the installed starter, then wire its API into the app."""
from __future__ import annotations

import re

from forge.git import transport

from . import companion
from .feature_fields import RESERVED, _fields, _refuse

KEYWORDS = set("break case catch class const continue debugger default delete do else enum export extends false finally for function if import in instanceof new null return super switch this throw true try typeof var void while with yield let static await implements interface package private protected public".split())


def build(args) -> int:
    root = transport.root()
    plural, one = args.plural, args.one
    for name in (plural, one):
        if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", name):
            _refuse("Feature names need lower-case words separated by hyphens.")
    if one in KEYWORDS:
        _refuse(f"The singular name {one!r} is a reserved TypeScript word.", "choose another singular name.")
    if (root / "libs" / plural).exists():
        _refuse(f"The feature folder libs/{plural} already exists.", "choose a new feature name.")
    return companion.load("starters").build(args, root)
