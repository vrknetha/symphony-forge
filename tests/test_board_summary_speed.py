"""The live board reads releases and insights quickly with a long finished history."""

import json
from time import monotonic

from test_board_server import client, clone, get, live, pushed  # noqa: F401

STORY = "FIX-INSIGHTS-AND-RELEASES-REBUILD-DETAILED-R"


def test_1_board_summaries_stay_fast_as_finished_work_accumulates(client, tmp_path, monkeypatch):
    teammate = clone(client, tmp_path)

    def fix(number):
        slug = f"change-{number:04d}"
        return {f".factory/fixes/{slug}.json": json.dumps({
            "kind": "fix", "branch": f"fix/{slug}", "why": f"Improve part {number}",
            "status": "merged", "steps": [{"step": "start", "at": "2020-01-01T12:00:00Z"}],
            "review": {"id": f"{slug}-final", "findings": []},
        })}

    files = {path: body for number in range(1000) for path, body in fix(number).items()}
    with monkeypatch.context() as dated:
        dated.setenv("GIT_AUTHOR_DATE", "2020-01-02T12:00:00Z")
        dated.setenv("GIT_COMMITTER_DATE", "2020-01-02T12:00:00Z")
        pushed(teammate, "Finish a thousand changes", files)
        teammate.git("tag", "-a", "v1.0.0", "-m", "First release")
        teammate.git("push", "-q", "origin", "v1.0.0")
    client.git("fetch", "-q", "--tags", "origin")
    # An established repo can carry older review events that predate saved reviewer severity.
    events = [{"event": "review result", "id": f"early-{n}", "item": f"change-{n:04d}",
               "at": "2020-01-01T13:00:00Z", "round": 1, "outcome": "blocked",
               "findings": [{"title": "Fix the failing check", "priority": "P0", "file": "app.py"}]}
              for n in range(1000)]
    client.write(".git/forge/events.jsonl", "".join(json.dumps(event) + "\n" for event in events))

    def page(url, name, count):
        start = monotonic()
        status, _, body = get(url, f"/board.json?page={name}")
        elapsed = monotonic() - start
        assert status == 200, body
        # A thousand summary rows should fit without shipping their item timelines.
        assert len(body) < 512 * 1024, f"{name} sent {len(body):,} bytes"
        assert elapsed < 5, f"{name} took {elapsed:.2f} seconds"
        view = json.loads(body)
        assert view["team"]["counts"]["fixes"]["done"] == count
        assert [release["tag"] for release in view["releases"]] == ["v1.0.0"]
        assert view["releases"][0]["items"] == [f"change-{n:04d}" for n in range(1000)]
        assert sum(row["stage"] == "merged" and not row["released_in"] for row in view["items"]
                   if row["kind"] == "fix") == count - 1000

    for name, other in (("insights", "releases"), ("releases", "insights")):
        with live(client) as url:
            page(url, name, 1000)
            page(url, other, 1000)
    with live(client) as url:
        page(url, "releases", 1000)
        teammate.git("push", "-q", "origin", "HEAD:refs/heads/fix/builder")
        client.git("fetch", "-q", "origin")
        page(url, "insights", 1000)
        pushed(teammate, "Finish another change", fix(1000))
        client.git("fetch", "-q", "origin")
        page(url, "insights", 1001)
        page(url, "releases", 1001)
