"""Read the coordinator guide and the topic references used in guide text checks."""


def guide_with_references(guide, read=None):
    if read is None:
        read = lambda path: path.read_text(encoding="utf-8")
    return "\n".join(read(path) for path in (
        guide, *(guide.with_name(f"{topic}-reference.md")
                 for topic in ("slow-ci", "prototype", "adopt", "settings", "close", "run")),
    ))
