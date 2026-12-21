"""Read the laptop's runner progress in an interactive terminal."""
import os
import re
import sys
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from textwrap import wrap
from typing import Any, Callable, Iterator

from forge.workflows import repo_runtime as repo
from forge.workflows import machine, stops
from forge.state import item_records as task


_OPEN_HERE = "Run forge next --watch in a terminal from a Forge repo."
_GROUPS = {"work": "BUILDING", "test": "TESTS", "review": "REVIEW", "read": "REVIEW"}
_TITLES = {"work": "A build", "test": "A test run", "review": "A review", "read": "A plan read"}


def _age(seconds: float) -> str:
    seconds = max(1, int(seconds))
    hours, minutes = divmod(seconds // 60, 60)
    if hours:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    return f"{minutes} min" if minutes else f"{seconds} s"


def _fit(line: str, width: int) -> str:
    line = "".join(char if char.isprintable() else " " for char in line)
    used = 0
    end = 0
    for index, char in enumerate(line):
        used += (2 if unicodedata.east_asian_width(char) in "WF" else 1) if not unicodedata.combining(char) else 0
        if used < width:
            end = index + 1
        if used > width:
            return line[:end] + "…"
    return line


def _last_merge(top: Path, now: datetime) -> str:
    branch = repo.default_branch(top)
    candidates = {f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"}
    refs = candidates.intersection(repo.git("for-each-ref", "--format=%(refname)",
                                            *sorted(candidates), cwd=top).splitlines())
    if not refs:
        return ""
    found = repo.git("log", "-1", "--first-parent", "--grep=^Forge-merged: ", "--format=%ct%x00%s",
                     *sorted(refs), "--", cwd=top)
    if not found:
        return ""
    stamp, title = found.split("\0", 1)
    title = re.sub(r" \(#\d+\)$", "", title)
    return f"Last merge: {title}, {_age(now.timestamp() - int(stamp))} ago."


def _stop_lines(top: Path) -> list[str]:
    rows = []
    for root in dict.fromkeys([*machine.remembered(), top]):
        for item, reason, step in stops.open_list(root):
            tree = stops._worktree(root, item)
            title = machine._title(tree, item, repo.read_state(item, tree) or {}, read=True)
            rows.append((f"{title or 'Work item'} · {root.name}", reason, step))
    if not rows:
        return []
    label = "1 item needs you" if len(rows) == 1 else f"{len(rows)} items need you"
    lines = [label]
    for number, (title, reason, step) in enumerate(rows, 1):
        lines.extend([f"{number} {title}", *(f"  {line}" for line in reason.splitlines()), f"  {step}"])
    return lines


def _run_detail(run: dict[str, Any]) -> str:
    details = []
    key, _, part = (run.get("item") or "").partition("/")
    if part and run.get("checkout_root"):
        plan = Path(run["checkout_root"]) / "plans" / f"{key}.md"
        if plan.is_file():
            parts = list(task.rows(task.sections(plan.read_text(encoding="utf-8"))))
            if part in parts:
                details.append(f"Part {parts.index(part) + 1} of {len(parts)}")
    if run.get("round"):
        details.append(f"Round {run['round']}")
    progress = run.get("progress") or {}
    if run["waiting"]:
        details.append("Waiting for its tests" if run.get("suspended_by") else "Waiting for a free place")
    elif progress.get("total") and progress.get("done") is not None:
        details.append(f"{progress['done']} of {progress['total']} tests")
    details.append(_age(run["elapsed"]))
    if run.get("step"):
        details.append(run["step"])
    return "  " + " · ".join(details)


def _snapshot(top: Path) -> tuple[str, list[str], str, int]:
    now = datetime.now().astimezone()
    last_merge = _last_merge(top, now)
    lanes = machine.lane_snapshot(read_only=True)
    agents, tests = lanes["agents"], lanes["tests"]
    runs = sorted(agents["entries"] + tests["entries"], key=lambda run: run["joined_at"])
    lines = _stop_lines(top)
    stop_rows = len(lines)
    groups: dict[str, list[str]] = {name: [] for name in ("BUILDING", "TESTS", "REVIEW", "WAITING")}
    for run in runs:
        group = "WAITING" if run["waiting"] else _GROUPS.get(run["kind"])
        if group:
            mark = "○" if run["waiting"] else "●"
            title = run.get("title") or _TITLES.get(run["kind"], "Work item")
            if run.get("host"):
                title += f" on {run['host']}"
            elif Path(run["repo_root"]) != top:
                title += f" in {run['repo_name']}"
            groups[group].extend([f"{mark} {title}", _run_detail(run)])
    meters = ""
    if any(groups.values()):
        if not stop_rows:
            lines.append("Nothing needs you.")
        for group, rows in groups.items():
            if rows:
                lines.extend(["", group, *rows])
        occupied = sum(not run.get("free") and not run["waiting"] for run in agents["entries"])
        meters = f"Builds and reviews {occupied} of {agents['size']} · Tests {tests['used']} of {tests['size']}"
    else:
        lines.append("Nothing is running." if stop_rows else "Nothing is running. Nothing needs you.")
        if last_merge:
            lines.append(last_merge)
    return now.strftime("%H:%M"), lines, meters, stop_rows


@contextmanager
def _keys() -> Iterator[Callable[[float], bool]]:
    if os.name == "nt":
        import ctypes
        import msvcrt

        console = ctypes.windll.kernel32
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdout.fileno()))
        mode = ctypes.c_ulong()
        # Enable VT output for the alternate screen and restore the console's original mode.
        if not console.GetConsoleMode(handle, ctypes.byref(mode)) or not console.SetConsoleMode(handle, mode.value | 5):
            raise repo.Refused(_OPEN_HERE, "")

        def ready(timeout: float) -> bool:
            if msvcrt.kbhit():
                return True
            time.sleep(min(timeout, 0.05))
            return False

        try:
            yield lambda timeout: ready(timeout) and msvcrt.getwch() in ("q", "\x03")
        finally:
            console.SetConsoleMode(handle, mode.value)
    else:
        import select
        import termios
        import tty

        fd = sys.stdin.fileno()
        mode = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            yield lambda timeout: bool(select.select([fd], [], [], timeout)[0]) and os.read(fd, 1) in (b"q", b"")
        finally:
            termios.tcsetattr(fd, termios.TCSANOW, mode)


def watch(args: Any, checkout: str) -> int:
    if args.wait:
        raise repo.Refused("Choose --wait or --watch.", "")
    if args.queue or args.offline:
        raise repo.Refused("Use --watch on its own.", "")
    if not (checkout and (Path(checkout) / "forge.toml").is_file()
            and sys.stdin.isatty() and sys.stdout.isatty()):
        raise repo.Refused(_OPEN_HERE, "")
    top = machine.main_checkout(Path(checkout))
    header = f"Forge · {top.name} · this laptop"
    frame = ("", [], "", 0)
    last_good = None
    with _keys() as quit_pressed:
        try:
            print("\x1b[?1049hLoading Forge…", end="", flush=True)
            while True:
                began = time.monotonic()
                status = ""
                try:
                    with repo.command_cache():
                        frame = _snapshot(top)
                    last_good = time.monotonic()
                except Exception:
                    status = ("Forge did not answer." if last_good is None else
                              f"Last update {_age(time.monotonic() - last_good)} ago. Forge did not answer.")
                size = os.get_terminal_size(sys.stdout.fileno())
                width = max(1, size.columns - 1)
                body_limit = max(0, size.lines - 1)
                clock, lines, meters, stop_rows = frame
                gap = width - len(header) - len(clock)
                screen = [_fit(header if gap < 2 else header + " " * gap + clock, width)]
                if status:
                    screen.extend(wrap(status, width=width))
                for index, line in enumerate(lines):
                    remaining_rows = body_limit - len(screen)
                    if remaining_rows <= 0:
                        break
                    if index >= stop_rows:
                        # Leave room for the first run under a heading and both lines of each run.
                        if (not line and remaining_rows < 4) or (line.startswith(("● ", "○ ")) and remaining_rows < 2):
                            break
                    if index < stop_rows and line.startswith("  "):
                        wrapped = wrap(line.strip(), width=max(1, width - 2))
                        screen.extend(_fit(f"  {part}", width) for part in wrapped[:remaining_rows])
                    else:
                        fitted = _fit(line, width)
                        if 0 < index < stop_rows and fitted != line:
                            title, _, checkout_name = line.rpartition(" · ")
                            if (title_width := width - len(checkout_name) - 3) >= 5:
                                fitted = _fit(f"{_fit(title, title_width)} · {checkout_name}", width)
                        screen.append(f"\x1b[1m{fitted}\x1b[0m" if stop_rows and index == 0 else fitted)
                else:
                    if meters and width >= len(meters) and len(screen) + 2 <= body_limit:
                        screen.extend(["", meters])
                del screen[body_limit:]
                screen.append(_fit("q close · Ctrl+C close", width))
                print("\x1b[H\x1b[2J" + "\n".join(screen), end="", flush=True)
                while (remaining := began + 5 - time.monotonic()) > 0:
                    if quit_pressed(remaining):
                        return 0
        finally:
            print("\x1b[?1049l", end="", flush=True)
