"""Coordinate remote rounds and dispatch requests in an installed Forge guest."""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from forge import box, codex, machine, repo


@dataclass
class Request:
    operation: str
    item: str
    tool: str
    model: str
    effort: str
    source: str
    base: str
    inputs: dict[str, Any]


@dataclass
class Result:
    outcome: str
    output: str
    head: str
    uncommitted: str
    nudged: str = ""
    receipt: str = ""
    files: dict[str, str] | None = None


def record(top: Path, item: str, **fields: Any) -> None:
    codex._record(codex._item_file(top, item, ".json", "Build"), **fields)


def pending(top: Path, item: str) -> dict[str, Any] | None:
    return codex._json(codex._item_file(top, item, ".json", "Build")).get("box_round")


def require_recovered(top: Path, item: str) -> None:
    if found := pending(top, item):
        raise repo.Refused(f"A build on {found['host']} still needs to be checked before using this branch.",
                           f"forge work {item}")


def candidate(top: Path, config: dict[str, Any], family: str, merge_first: str, *,
              operation: str = "work", paths: tuple[str, ...] = ()) -> dict[str, Any] | None:
    if config["boxes"] != "ssh":
        return None
    from forge import box_ssh_rounds

    saved = box.record(top)
    try:
        if not saved:
            raise box.ProviderError("setup", "this clone has no Linux machine set up")
        if merge_first or repo.git("status", "--porcelain", "-uall", "--no-renames", "--",
                                   *(f":(exclude,literal){path}" for path in paths), cwd=top):
            raise box.ProviderError("checkout", "this checkout has local changes or needs a merge")
        if any(line.startswith("160000 ") for line in repo.git("ls-files", "--stage", cwd=top).splitlines()):
            raise box.ProviderError("checkout", "this repo has submodules")
        box_ssh_rounds.ready(saved, config["version"], family)
    except (box.ProviderError, OSError, repo.Refused) as error:
        reason = error.message if isinstance(error, box.ProviderError) else str(error)
        action = "build" if operation == "work" else "run this plan turn"
        print(f"Forge will {action} on this laptop because {reason}.", flush=True)
        return None
    return {**saved, "round_id": uuid.uuid4().hex, "tool": family, "operation": operation}


def prepare(top: Path, remote: dict[str, Any]) -> dict[str, Any] | None:
    from forge import box_ssh_rounds

    saved = {**remote, "source": repo.git("rev-parse", "HEAD", cwd=top),
             "branch": repo.current_branch(top)}
    try:
        saved["base"] = box_ssh_rounds.prepare(top, saved)
    except (box.ProviderError, OSError, subprocess.CalledProcessError) as error:
        reason = error.message if isinstance(error, box.ProviderError) else str(error)
        action, label = ("build", "build") if saved["operation"] == "work" else ("run this plan turn", "plan")
        print(f"Forge will {action} on this laptop because it could not send the {label} to {saved['host']}: {reason}.",
              flush=True)
        return None
    return saved


def run(top: Path, request: Request, saved: dict[str, Any], admission: dict[str, Any]) -> Result:
    launch(top, request, saved, admission, f"forge work {request.item} to check the round and bring back its commits")
    result = recover(top, request.item)
    assert result is not None
    return result


def launch(top: Path, request: Request, saved: dict[str, Any], admission: dict[str, Any], retry: str) -> None:
    from forge import box_ssh_rounds

    record(top, request.item, box_round=saved, round_location=saved["host"])
    path = repo.work_log(top, request.item)
    admission["output_path"] = path.as_posix()
    try:
        with path.open("a", encoding="utf-8", buffering=1) as log:
            def emit(line: str) -> None:
                log.write(line)
                print(line, end="", flush=True)

            box_ssh_rounds.launch(request, saved, lambda pid: machine.started(admission, pid), emit)
    except (box.ProviderError, OSError) as error:
        reason = error.message if isinstance(error, box.ProviderError) else str(error)
        label = "build" if request.operation == "work" else "plan turn"
        raise repo.Refused(f"Forge lost contact with the {label} on {saved['host']}: {reason}.", retry) from error


def _file_bytes(top: Path, name: str) -> str | None:
    path = top / name
    if not stat.S_ISDIR(path.parent.lstat().st_mode):
        raise ValueError(f"Forge expected a regular directory at {path.parent}.")
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise ValueError(f"Forge expected a regular file at {path}.")
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _replace(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        staged = Path(temporary.name)
    try:
        staged.write_bytes(data)
        staged.chmod(stat.S_IMODE(path.lstat().st_mode) if path.exists() else 0o644)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def _receipt(request: Request) -> str:
    return hashlib.sha256(json.dumps(asdict(request), sort_keys=True).encode("utf-8")).hexdigest()


def prepared_turn(top: Path, item: str, config: dict[str, Any], family: str, chosen: dict[str, str],
                  operation: str, prompt: str, paths: tuple[str, ...]) -> str | None:
    from forge import box_ssh_rounds

    retry = "Run forge next to resume the plan."
    if previous := pending(top, item):
        if previous.get("operation") != operation:
            require_recovered(top, item)
        # An interrupted caller no longer owns the result. Start with the current draft.
        box_ssh_rounds.prepared_result(previous, retry, discard=True)
        record(top, item, box_round=None)
    remote = candidate(top, config, family, "", operation=operation, paths=paths)
    if remote is None or (saved := prepare(top, remote)) is None:
        return None
    files = {name: _file_bytes(top, name) for name in paths}
    request = Request(operation, item, family, chosen["model"], chosen["effort"],
                      saved["source"], saved["base"],
                      {"round_id": saved["round_id"], "prompt": prompt, "files": files})
    with machine.agent_slot(top, "work", item, **chosen, remote=saved) as admission:
        launch(top, request, saved, admission, retry)
        result = box_ssh_rounds.prepared_result(saved, retry)
    record(top, item, box_round=None)
    if (result is None or result.outcome != "completed" or result.receipt != _receipt(request)
            or result.head != request.source or not isinstance(result.output, str)
            or not isinstance(result.files, dict) or not result.files.keys() <= files.keys()):
        raise repo.Refused("Forge received an unexpected result for this plan turn.", retry)
    try:
        edits = {name: base64.b64decode(content, validate=True) for name, content in result.files.items()}
        for data in edits.values():
            data.decode("utf-8")
    except (TypeError, ValueError) as error:
        raise repo.Refused("Forge received an invalid file for this plan turn.", retry) from error
    if (repo.git("rev-parse", "HEAD", cwd=top) != request.source
            or repo.current_branch(top) != saved["branch"]
            or any(_file_bytes(top, name) != content for name, content in files.items())):
        raise repo.Refused("The plan, notes or story branch changed during the Linux turn. Forge kept the local version.",
                           retry)
    for name, data in edits.items():
        _replace(top / name, data)
    return result.output


def recover(top: Path, item: str) -> Result | None:
    """Check and collect under the item lock, before merging the default branch."""
    saved = pending(top, item)
    if not saved:
        return None
    from forge import box_ssh_rounds

    host = saved["host"]
    retry = f"forge work {item}"
    try:
        result, ref = box_ssh_rounds.collect(top, saved)
    except (box.ProviderError, OSError) as error:
        reason = error.message if isinstance(error, box.ProviderError) else str(error)
        raise repo.Refused(f"Forge cannot collect the build on {host}: {reason}.", retry) from error
    git = repo.git
    head = git("rev-parse", "HEAD", cwd=top)
    if (git("rev-parse", ref, cwd=top) != result.head
            or repo.run("git", "merge-base", "--is-ancestor", saved["source"], ref, cwd=top).returncode):
        raise repo.Refused(f"The build on {host} returned an unexpected commit. Forge kept it in {ref}.",
                           f"check {top} before running {retry}")
    if (repo.current_branch(top) != saved["branch"]
            or repo.run("git", "merge-base", "--is-ancestor", ref, head, cwd=top).returncode
            and (git("status", "--porcelain", "-uall", cwd=top)
                 or repo.run("git", "merge", "--ff-only", "--no-overwrite-ignore", ref, cwd=top).returncode)):
        raise repo.Refused(f"Forge kept the build from {host} in {ref} because it could not update {top} safely.",
                           f"resolve the changes there, then run {retry}")
    if result.uncommitted:
        print(f"The build left uncommitted changes on {host} in {box_ssh_rounds.folder(saved)}/worktree:\n"
              f"{result.uncommitted}", flush=True)
    record(top, item, box_round=None)
    return result


def execute(request: Request, top: Path) -> Result:
    """Run the requested operation with the existing tool driver."""
    from forge import worker

    if request.operation not in ("work", "plan") or request.tool not in ("codex", "claude", "antigravity"):
        raise ValueError("This Forge installation cannot run the requested operation and tool.")
    git = repo.git
    if (git("rev-parse", "HEAD", cwd=top) != request.source
            or git("rev-parse", f"origin/{repo.default_branch(top)}", cwd=top) != request.base):
        raise ValueError("The checkout does not match its requested commits.")
    if request.operation == "plan":
        return _plan(request, top)
    item, inputs = request.item, request.inputs
    brief = inputs["brief"].replace("{forge-checkout}", top.as_posix()).replace(
        "{forge-install}", Path(__file__).parent.as_posix())
    if "{forge-related-tests}" in brief:
        path = codex._item_file(top, item, ".related-tests.txt", "Build")
        path.write_text(inputs["related_tests"], encoding="utf-8")
        brief = brief.replace("{forge-related-tests}", path.as_posix())
    state = repo.read_state(item, top) or {}
    options = {"design": inputs["design"], "model": request.model, "effort": request.effort}
    final = ""
    with machine.agent_slot(top, "work", item, request.model, request.effort):
        try:
            if request.tool == "codex":
                first = codex.run(top, item, inputs["kind"], inputs["name"], brief, "full-access",
                                  approval=inputs["approval"], note=inputs["note"], **options)
                outcome = "completed" if first["status"] == "completed" else "failed"
                output = (first.get("text") or "") if outcome == "completed" else ""
            else:
                kind = inputs["kind"]
                budget = repo.subagent_budget(repo.config(top), "build" if inputs["design"] else kind.lower())
                models = ["--model", request.model, "--effort", request.effort]
                chosen = {"model": request.model, "effort": request.effort}
                output = worker._session_round(item, top, brief, None, models, None, None, None,
                                               budget, None, family=request.tool, chosen=chosen, kind=kind)
                outcome = "completed"
            worker._restore_settings(item, top, state)
            if outcome == "completed" and git("status", "--porcelain", "-uall", cwd=top):
                print(worker.NUDGING, flush=True)
                nudge = worker.commit_nudge(top)
                if request.tool == "codex":
                    again = codex.run(top, item, inputs["kind"], inputs["name"], nudge,
                                      "full-access", first["conversation"], "", inputs["approval"], **options)
                    if again["status"] == "completed":
                        final = (again.get("text") or "").strip()
                    else:
                        outcome = "failed"
                else:
                    session = codex.record(top, item)[request.tool]["id"]
                    final = (worker._agy_turn(item, top, nudge, chosen, kind, session)
                             if request.tool == "antigravity"
                             else worker._run(item, top, nudge, models, budget, resume=session))
        except (repo.Refused, OSError) as error:
            print(str(error), flush=True)
            outcome, output = "failed", ""
        finally:
            worker._restore_settings(item, top, state)
    return Result(outcome, output,
                  git("rev-parse", "HEAD", cwd=top),
                  git("status", "--porcelain", "-uall", cwd=top), final)


def _plan(request: Request, top: Path) -> Result:
    from forge import planrun, story

    item = request.item
    paths = (f"plans/{item}.md", f"plans/{item}.read.md")
    files = request.inputs["files"]
    if not story.KEY.fullmatch(item) or files.keys() != set(paths) or files[paths[0]] is None:
        raise ValueError("Forge received unexpected plan paths.")
    for name, content in files.items():
        if _file_bytes(top, name) != content:
            if content is None:
                (top / name).unlink()
            else:
                _replace(top / name, base64.b64decode(content, validate=True))
    with machine.agent_slot(top, "work", item, request.model, request.effort):
        output = planrun.planner(item, top, request.tool, repo.config(top),
                                 {"model": request.model, "effort": request.effort}, request.inputs["prompt"])
    edits = {}
    for name, content in files.items():
        current = _file_bytes(top, name)
        if current is None and content is not None:
            raise ValueError(f"The planner removed {name}.")
        if current != content:
            edits[name] = current
    return Result("completed", output, repo.git("rev-parse", "HEAD", cwd=top), "",
                  receipt=_receipt(request), files=edits)


if __name__ == "__main__":
    if sys.argv[1:] == ["--version"]:
        from forge import __version__

        print(__version__)
    else:
        os.environ["FORGE_BOX_GUEST"] = "1"
        request = Request(**json.load(sys.stdin))
        with contextlib.redirect_stdout(sys.stderr):
            result = execute(request, Path.cwd())
        print(json.dumps(asdict(result)))
