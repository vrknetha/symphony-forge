"""Scheduled and manual starter smoke runs launch the same independent jobs."""
import re
from pathlib import Path

STORY = "FIX-STARTER-SMOKE-STILL-RUNS-A-SEPARATE-SELE"
ROOT = Path(__file__).resolve().parents[1]


def test_1_starter_smoke_runs_all_jobs_independently():
    workflow = (ROOT / ".github/workflows/starter-smoke.yml").read_text("utf-8")
    events, jobs = workflow.split("\njobs:\n", 1)
    events = events.split("\non:\n", 1)[1].split("\n\n", 1)[0]
    assert set(re.findall(r"^  (\w+):", events, re.M)) == {"schedule", "workflow_dispatch"}
    assert not re.search(r"^\s*concurrency:", workflow, re.M)
    assert len(re.findall(r"^  [\w-]+:", jobs, re.M)) == 1
    assert not re.search(r"^    (needs|if):", jobs, re.M)
    strategy = jobs.split("\n    strategy:\n", 1)[1].split("\n    steps:", 1)[0]
    assert re.search(r"^      fail-fast: false$", strategy, re.M)
    names = re.findall(r"^          - name: ([\w-]+)$", strategy, re.M)
    assert len(set(names)) == len(names) == 8
