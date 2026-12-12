"""Antigravity's newline-delimited Agent Client Protocol."""
from __future__ import annotations

from contextlib import contextmanager, nullcontext, suppress
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Timer
from typing import Any, Callable

from forge import __version__, codex, deny, machine, repo

MINIMUM = (1, 5, 12)
PROGRAM = os.environ.get("AGY_BIN") or "agy"
INSTALL = "install Antigravity CLI 1.5.12 or newer (https://antigravity.google/docs/getting-started), then run agy and sign in"
OLD = "Antigravity {version} is installed, and Forge needs 1.5.12 or newer."
SIGNED_OUT = "Antigravity is not signed in."
REVIEW_TOOL_REFUSED = "Antigravity could not finish the review after this tool was refused"
# Keep evidence preparation on the pinned review helper's Git settings.
SAFE_GIT_CONFIG_ARGS = (
    "core.fsmonitor=false", "core.pager=cat", "diff.external=", "diff.renames=false",
    "pager.diff=cat", "pager.log=cat", "pager.show=cat", "diff.suppressBlankEmpty=false",
)
_GIT_PREPARATION_ENV = "FORGE_AGY_GIT_PREPARATION_ENV"


class NoSession(Exception):
    """The server no longer has the requested conversation."""


def _key(path: Path) -> str:
    return hashlib.sha256(os.fsencode(path.resolve())).hexdigest()[:12]


def _data_folder(top: Path) -> Path:
    common = repo.forge_dir(top).parent
    main = common.parent if common.name == ".git" else top
    default = Path.home() / ".local/share"
    for data in (Path(os.environ.get("XDG_DATA_HOME") or default), default):
        folder = (data / "forge" / "antigravity" / _key(main)).resolve()
        if not any((parent / ".git").exists() for parent in (folder, *folder.parents)):
            return folder
    raise ValueError("Forge needs an Antigravity data folder outside Git checkouts")


def home(top: Path) -> Path:
    folder = _data_folder(top)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt":
        folder.chmod(0o700)  # Also protect copies made by earlier releases.
    return folder


def _remove_readonly(remove, path, error):
    if os.name != "nt" or not isinstance(error[1], PermissionError):
        raise error[1]
    os.chmod(path, stat.S_IWRITE)
    remove(path)


def _remove_data(root: Path, paths) -> None:
    shared = os.environ.get("FORGE_BOX_AGY_PROFILE")
    shared = Path(shared).resolve() if shared else None
    for path in paths:
        with suppress(OSError):
            # Stay in this repo's data, even if a folder was replaced with a link.
            if path.resolve() == path and path.is_relative_to(root) and (
                    shared is None or not shared.is_relative_to(path) and not path.is_relative_to(shared)):
                shutil.rmtree(path, onerror=_remove_readonly)


def _item_branches(item: str) -> tuple[str, ...]:
    if "/" in item:
        return (f"task/{item.replace('/', '-')}",)
    if item[0].isupper():
        return (f"story/{item}",)
    return f"fix/{item}", f"forge/{item}"


def _branch_folder(main: Path, branch: str) -> Path:
    name = branch.removeprefix("task/").replace("/", "-")
    return main.parent / f"{main.name}-{name}"


def clean_item(top: Path, item: str, checkout: Path | None = None) -> None:
    """Remove a finished item's copies, private worker profile and work log."""
    from forge import story

    if not repo.ITEM.fullmatch(item):
        return
    with suppress(OSError, ValueError, subprocess.SubprocessError, repo.Refused):
        root = _data_folder(top)
        branches = _item_branches(item)
        trees = story.worktrees(top) if checkout is None else {}
        folders = [checkout] if checkout is not None else [trees[b] for b in branches if b in trees]
        main = repo.forge_dir(top).parent.parent
        folders.extend(_branch_folder(main, branch) for branch in branches)
        paths = [root / "review" / item, root / "read" / item,
                 *(root / "full" / _key(folder) for folder in folders if folder != main)]
        if any(path.is_dir() for path in paths):
            _remove_data(root, paths)
            repo.work_log(top, item).unlink(missing_ok=True)


def clean_finished_data(top: Path, item: str, *, merged: bool) -> None:
    """Clear item data at the same finish points as its test output."""
    from forge import story, task

    if not repo.ITEM.fullmatch(item):
        return
    with suppress(OSError, ValueError, subprocess.SubprocessError, repo.Refused):
        if not _data_folder(top).is_dir():
            return
        landed = story.landed_ref(top)
        if story.KEY.fullmatch(item):
            if story.completed(top, item, landed).get("status") == "done":
                clean_item(top, item)
            return
        # The folder sweep calls before removal only for a confirmed merged PR.
        # After removal, a closed PR alone is insufficient evidence.
        if not (merged or task._merged(landed, item, top)
                or story.worktrees(top).keys() & _item_branches(item)):
            return
        clean_item(top, item)
        if "/" in item:
            key, part = item.split("/")
            # A direct merge can confirm the final part before origin/main is fetched again.
            plan = story.show(top, story.plan_ref(top, key), f"plans/{key}.md") or ""
            parts = {row["id"] for row in story.parse(plan)["tasks"]}
            if (part in parts and all(task._merged(landed, f"{key}/{other}", top)
                                      for other in parts - {part})):
                clean_item(top, key)


def clean_old_data(top: Path) -> None:
    """Clear old item data when a repo moves to a newer release."""
    from forge import records, story, task

    with suppress(OSError, ValueError, subprocess.SubprocessError, repo.Refused):
        root = _data_folder(top)
        if not root.is_dir():
            return
        main = repo.forge_dir(top).parent.parent
        landed = story.landed_ref(top)
        refs = set(repo.git("for-each-ref", "--format=%(refname:short)", "refs/heads", "refs/remotes/origin",
                            cwd=top).splitlines())
        branches = {ref.removeprefix("origin/") for ref in refs}
        live = {run["item"] for run in machine.entries()
                if run.get("repo_root") == main.as_posix() and run.get("item")}
        candidates = set()
        for kind in ("read", "review"):
            folder = root / kind
            if folder.resolve() == folder:
                candidates.update(path.relative_to(folder).as_posix() for path in folder.glob("*"))
                candidates.update(path.relative_to(folder).as_posix() for path in folder.glob("*/*")
                                  if repo.ITEM.fullmatch(path.relative_to(folder).as_posix()))
        entries = story.worktree_entries(top)
        full = root / "full"
        if full.resolve() == full:
            for entry in entries:
                folder = Path(entry["worktree"])
                branch = entry.get("branch", "").removeprefix("refs/heads/")
                if (full / _key(folder)).is_dir() and folder.is_dir():
                    if owned := task.branch_item(branch, folder):
                        candidates.add(owned[0])
        finished = set()
        for item in sorted(candidates - live, reverse=True):
            if not repo.ITEM.fullmatch(item):
                continue
            names = _item_branches(item)
            state = next((text
                          for name in names for ref in (f"origin/{name}", name)
                          if ref in refs and (text := repo.read_blob(top, f"{ref}:{repo.state_path(item)}"))),
                         None)
            record = story.json_of(state)
            parent = {}
            if "/" in item:
                key = item.partition("/")[0]
                parent = story.state_of(top, key, story.plan_ref(top, key))
            if (record.get("drop") or {}).get("later") or (parent.get("drop") or {}).get("later"):
                continue
            is_story = story.KEY.fullmatch(item)
            ended = (record.get("status") in ("dropped", "done")
                     or (story.completed(top, item, landed).get("status") == "done" if is_story
                         else task._merged(landed, item, top))
                     or parent.get("status") == "dropped")
            if not ended:
                if "/" not in item and any(other.startswith(item + "/") for other in candidates):
                    continue  # Keep the containing folder for the story's parts.
                if branches.intersection(names) or is_story and story.show(top, landed, f"plans/{item}.md"):
                    continue
                with suppress(repo.Refused):
                    records.read_path(top, item)  # A spec or decision can also have a read copy.
                    continue
            clean_item(top, item)
            finished.update(names)
        keep = {_key(Path(entry["worktree"])) for entry in entries
                if entry.get("branch", "").removeprefix("refs/heads/") not in finished}
        keep.update(_key(_branch_folder(main, branch)) for branch in branches - finished)
        if full.resolve() == full:
            _remove_data(root, (path for path in full.glob("*")
                                if re.fullmatch(r"[a-f0-9]{12}", path.name) and path.name not in keep))


FULL_FLAGS = ("--dangerously-skip-permissions",)
READ_BLOCKS = {
    "direct write tools": ("write_file(*)",),
    "built-in web tools": ("execute_url(*)", "read_url(*)"),
    "connected tool servers": ("mcp(*)",),
}


def profile(top: Path, mode: str, checkout: Path | None = None) -> Path:
    checkout = (checkout or top).resolve()
    root = home(top)
    folder = root / ("full" if mode == "full" else "read-profile")
    if shared := os.environ.get("FORGE_BOX_AGY_PROFILE"):
        folder = Path(shared)
    elif mode == "full":
        folder /= _key(checkout)

    def write(name: str, value: dict) -> None:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    guard = root / f"deny-{__version__}.py"
    if not guard.exists():
        root.mkdir(parents=True, exist_ok=True)
        # Publish once so another work round cannot replace the guard from its checkout.
        with TemporaryDirectory(dir=root) as temp:
            snapshot = Path(temp) / guard.name
            shutil.copyfile(deny.__file__, snapshot)
            try:
                os.link(snapshot, guard)
            except FileExistsError:
                pass
    python = Path(getattr(sys, "_base_executable", sys.executable)).resolve()
    words = [str(python), "-I", "-S", str(guard)]
    command = subprocess.list2cmdline(words) if os.name == "nt" else shlex.join(words)
    write("config/hooks.json", {"forge": {"PreToolUse": [{
        "matcher": tool, "hooks": [{"type": "command", "command": command, "timeout": 60}],
    } for tool in ("run_command", "manage_task")]}})
    settings = {}
    source_settings = Path.home() / ".gemini/antigravity-cli/settings.json"
    if source_settings.is_file():
        personal = json.loads(source_settings.read_text(encoding="utf-8-sig"))
        settings = {key: personal[key] for key in ("auth", "gcp", "modelProvider") if key in personal}
    if mode == "full":
        write("config/skills.json", {"entries": [{"path": str(checkout / ".codex/skills")}]})
    else:
        if shared:
            (folder / "config/skills.json").unlink(missing_ok=True)
        settings.update(toolPermission="strict", permissions={
            "deny": [tool for group in READ_BLOCKS.values() for tool in group],
            "ask": ["read_file(*)"],
        })
    write("antigravity-cli/settings.json", settings)
    return folder


def access(mode: str) -> str:
    if mode == "full":
        prompts = " skips permission prompts and" if "--dangerously-skip-permissions" in FULL_FLAGS else ""
        return (f"The full profile{prompts} allows file reads and writes beyond the checkout, built-in web "
                "tools and shell network access under Forge's command guard. Forge loads no "
                "connected tool servers.")
    blocked = list(READ_BLOCKS)
    return ("Forge starts in a disposable checkout copy. Antigravity can read files outside the copy. "
            f"Its {', '.join(blocked[:-1])} and {blocked[-1]} are blocked. "
            "Allowed shell commands can write files outside the copy and reach the network "
            "within host permissions and Forge's command guard.")


@contextmanager
def _profile_lock(again: str):
    if not (shared := os.environ.get("FORGE_BOX_AGY_PROFILE")):
        yield
        return
    folder = Path(shared)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (folder / ".lock").open("ab") as handle:
        if not codex._try_lock(handle):
            repo.refuse(("Antigravity's profile is busy.", again))
        try:
            yield
        finally:
            codex._unlock(handle)


def _version(text: str) -> tuple[int, ...]:
    match = re.search(r"\b(\d+)\.(\d+)\.(\d+)\b", text)
    return tuple(map(int, match.groups())) if match else ()


def version() -> str:
    try:
        result = subprocess.run([PROGRAM, "--version"], capture_output=True,
                                text=True, check=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip()


def problem(installed: str | None = None) -> str:
    installed = version() if installed is None else installed
    if not installed:
        return "Forge cannot run the Antigravity CLI (agy)."
    return OLD.format(version=installed) if _version(installed) < MINIMUM else ""


@contextmanager
def clean_git(tmp: Path, *, checkout: Path | None = None):
    """Keep personal Git configuration from running code while preparing evidence."""
    config, hooks = tmp / "gitconfig", tmp / "hooks"
    config.touch()
    hooks.mkdir()
    overrides = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(config)}
    for field in ("name", "email"):
        value = repo.run("git", "config", "--get", f"user.{field}", cwd=checkout).stdout.strip()
        if value:
            for role in ("AUTHOR", "COMMITTER"):
                key = f"GIT_{role}_{field.upper()}"
                overrides[key] = os.environ.get(key) or value
    options = [*SAFE_GIT_CONFIG_ARGS, f"core.hooksPath={hooks}"]
    if checkout is not None:
        # Keep declarative ignore and attribute rules, and disable executable filters.
        for key in ("core.excludesFile", "core.attributesFile"):
            setting = repo.run("git", "config", "--null", "--path", "--get", key, cwd=checkout)
            if setting.returncode == 0:
                options.append(f"{key}=" + setting.stdout.removesuffix("\0"))
        filters = repo.run("git", "config", "--null", "--name-only", "--get-regexp",
                           r"^filter\..*\.(clean|smudge|process|required)$", cwd=checkout)
        if filters.returncode not in (0, 1):
            filters.check_returncode()
        for key in filter(None, filters.stdout.split("\0")):
            options.append(f"{key}=" + ("false" if key.endswith(".required") else ""))
        options.append("commit.gpgSign=false")
    count = int(os.environ.get("GIT_CONFIG_COUNT", "0"))
    for index, option in enumerate(options, count):
        key, value = option.split("=", 1)
        overrides.update({f"GIT_CONFIG_KEY_{index}": key, f"GIT_CONFIG_VALUE_{index}": value})
    overrides["GIT_CONFIG_COUNT"] = str(count + len(options))
    previous = {key: os.environ.get(key) for key in overrides}
    inherited = os.environ.get(_GIT_PREPARATION_ENV)
    # A review can launch agy from a separate Forge process.
    overrides[_GIT_PREPARATION_ENV] = json.dumps(previous | json.loads(inherited or "{}"))
    previous[_GIT_PREPARATION_ENV] = inherited
    os.environ.update(overrides)
    try:
        yield hooks
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def clone_for_reading(source: Path, dest: Path, paths: list[str], drop: set[str]) -> None:
    source = source.resolve()
    drop = {os.path.normcase(name) for name in drop}
    listed = {os.path.normcase(name) for name in paths}

    def allowed(path: Path) -> bool:
        name = os.path.normcase(path.as_posix())
        return (name in listed and name not in drop
                and not {part.lower() for part in path.parts} &
                {".git", ".agents", ".agent", "_agents", "_agent", ".gemini"})

    if dest.exists():
        shutil.rmtree(dest, onerror=_remove_readonly)
    dest.mkdir(mode=0o700, parents=True)
    with TemporaryDirectory() as tmp, clean_git(Path(tmp), checkout=source):
        # Fill the index without materializing files that the overlay must exclude.
        repo.run("git", "clone", "-q", "--no-local", "--no-hardlinks", "--no-checkout",
                 str(source), str(dest)).check_returncode()
        head = repo.run("git", "rev-parse", "--verify", "HEAD", cwd=source)
        if head.returncode == 0:
            if repo.run("git", "symbolic-ref", "-q", "HEAD", cwd=source).returncode == 1:
                repo.run("git", "fetch", "-q", "origin", head.stdout.strip(), cwd=dest).check_returncode()
                repo.run("git", "update-ref", "--no-deref", "HEAD", "FETCH_HEAD", cwd=dest).check_returncode()
            repo.run("git", "read-tree", "HEAD", cwd=dest).check_returncode()
    for name in paths:
        path = Path(name)
        if path.anchor or ".." in path.parts or not allowed(path):
            continue
        try:
            resolved = (source / path).resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if not resolved.is_relative_to(source) or not allowed(resolved.relative_to(source)) or not resolved.is_file():
            continue
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(resolved, target, follow_symlinks=False)


def review_design_context(top: Path, cfg: dict, changes: str, user_facing: bool) -> tuple[str, str]:
    """Point reviewers to design files only after the review copy has been filtered."""
    from forge import roles, story, sync

    owned = ""
    if named := re.search(r"^Design: (docs/design/[^/\s]+/) \(", changes, re.M):
        owned = named[1]
    elif not changes and repo.is_prototype(top, cfg, ("HEAD", story.landed_ref(top))):
        owned = "docs/design/prototype/"
    parts = ["## Design context",
             "Read `PRODUCT.md` and `DESIGN.md` in the review copy if present."]
    if owned:
        parts.append(f"Approved design: read the screens and images in `{owned}` in the review copy.")
    elif re.search(r"^Design: none \(", changes, re.M):
        parts.append("Use `docs/design/prototype/` for context if present. Its components add no requirement.")
    if user_facing:
        parts.append("### Frontend\n\nUse impeccable for layout and copy and emil-design-eng for motion "
                     "and interactions. " + roles.ROLES["frontend"][2].removeprefix(roles.BUILD).strip())
    audit = sync._synced_text(".codex/skills/test-audit/SKILL.md", "skills/test-audit/SKILL.md")
    parts.append("### test-audit\n\n" + audit.split("## Authoring gate\n", 1)[1].split("## Junk patterns", 1)[0].strip())
    return "\n\n".join(parts), owned


def review_engine(top: Path, item: str, checkout: Path, copy: Path, prompt: str,
                  sensitive: Callable[[list[str]], set[str]], model: str, effort: str,
                  spent: Path, extract_json: Callable[[str], dict]) -> tuple[str, str]:
    paths = list(filter(None, repo.git("ls-files", "-z", cwd=checkout).split("\0")))
    paths.extend(path.relative_to(checkout).as_posix() for path in (checkout / "forge-screens").glob("*.png"))
    clone_for_reading(checkout, copy, paths, sensitive(paths))
    ran = {"model_kind": "review"}
    try:
        result = turn(top, item, prompt, cwd=copy, mode="read", model=model, effort=effort,
                      again=f"forge close {item}", ran=ran, group=False, extract_json=extract_json)
    except repo.Refused as error:
        problem, _, next_step = str(error).partition("\n")
        if next_step:
            print(next_step, file=sys.stderr, flush=True)
        raise SystemExit(problem) from None
    finally:
        if ran.get("model"):
            print(f"model: {ran['model']}", flush=True)
            if ran["effort"]:
                print(f"thinking: {ran['effort']}", flush=True)
        if chat := ran.get("chat"):
            spent.mkdir(exist_ok=True)
            (spent / f"{copy.name}.jsonl").write_text(json.dumps({
                "type": "forge.usage", "session_id": chat,
                "usage": {key: ran.get(key) for key in (
                    "input_tokens", "cached_input_tokens", "output_tokens",
                )},
            }) + "\n", encoding="utf-8")
    if tool := result.get("refused_tool"):
        refusal = f'{REVIEW_TOOL_REFUSED} "{tool}"'
        if result.get("report"):
            return result["report"], refusal
        raise SystemExit(f"{refusal}.")
    return result["text"], ""


def require_unfiltered(top: Path, paths: list[str]) -> None:
    """Do not publish a file whose filter might change what Git is allowed to store."""
    names = [name for name in paths if not (top / name).is_dir()]
    folders = [name for name in paths if (top / name).is_dir()]
    if folders:
        listing = repo.run("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                           "--", *folders, cwd=top)
        listing.check_returncode()
        names.extend(name for name in listing.stdout.split("\0") if name)
    if not names:
        return
    attrs = repo.run("git", "check-attr", "-z", "filter", "--", *names, cwd=top)
    attrs.check_returncode()
    fields = attrs.stdout.split("\0")
    for name, value in zip(fields[::3], fields[2::3]):
        if value not in ("unspecified", "unset", "set"):
            repo.refuse(("Forge cannot safely record an Antigravity read with a Git filter on {path}.",
                         "use a plan and read records that Git can store as written"), path=name)


def read(top: Path, target: str, models: dict, prompt: str, fresh: str, *,
         kind: str = "grill", again: str | None = None,
         exact_effort: bool = False, ask_key: str | None = None, resume: str | None = None,
         on_answer: Callable[[str], None] | None = None) -> subprocess.CompletedProcess[str]:
    """Run a read-only turn against a filtered copy of the checkout."""
    from forge import review, story
    helper = Path(__file__).with_name("review_process.py")
    pinned = review.helper().resolve()
    listed = repo.run("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", cwd=top)
    listed.check_returncode()
    paths = sorted(set(listed.stdout.split("\0")) - {""})
    sensitive = subprocess.run([sys.executable, str(helper), "sensitive", str(pinned)],
                               input=json.dumps(paths), encoding="utf-8",
                               capture_output=True, check=True)
    folder = home(top)
    suffix = ""
    if not ask_key:
        rules = story.agents_section(top, "Review rules")
        suffix = "\n\nThis repo's Review rules, from its AGENTS.md on the default branch:\n" + rules
    path = codex._item_file(top, target, ".json", "Grill")
    if kind == "grill":
        resume = (codex.record(top, target, "Grill").get("antigravity") or {}).get("id")
    temporary = kind in ("explore", "ask") and not ask_key
    with (TemporaryDirectory(dir=folder, prefix="explore-") if temporary else nullcontext()) as scratch, \
            repo.record_run(top, target, "ask" if kind == "ask" else "read",
                            family="antigravity", **models) as ran:
        if ask_key:
            cwd = folder / "ask" / ask_key
        else:
            cwd = Path(scratch) / "checkout" if scratch else folder / "read" / target
        clone_for_reading(top, cwd, paths, set(json.loads(sensitive.stdout)))
        ran["model_kind"] = kind
        kwargs = dict(cwd=cwd, mode="read", model=models["model"], effort=models["effort"],
                      again=again or f"forge read {target}", ran=ran, exact_effort=exact_effort)
        try:
            result = turn(top, target, (prompt if resume else fresh) + suffix, resume=resume, **kwargs)
        except NoSession:
            ran["model_kind"] = kind
            if kind == "grill" and resume:
                codex._record(path, antigravity=None)
            if resume:
                ran.pop("chat", None)
                print("Antigravity could not load the saved conversation. Starting a fresh read.", flush=True)
            result = turn(top, target, fresh + suffix, **kwargs)
        finally:
            if kind == "grill" and ran.get("chat"):
                codex._record(path, antigravity={"id": ran["chat"]})
        ran["outcome"] = "completed"
        if on_answer and ran.get("chat"):
            on_answer(ran["chat"])
    said = result["text"].replace(str(cwd), str(top)).replace(cwd.as_posix(), top.as_posix())
    return subprocess.CompletedProcess([PROGRAM], 0, said, "")


def signed_in(top: Path, *, mode: str = "read",
              again: str = "forge doctor") -> tuple[bool | None, str]:
    try:
        with TemporaryDirectory() as temp:
            turn(top, "doctor", "", cwd=Path(temp), mode=mode, model="default", effort="",
                 again=again, ran={}, probe=True)
    except (OSError, NoSession, repo.Refused) as error:
        if isinstance(error, repo.Refused) and error.entry and error.entry[0] == SIGNED_OUT:
            return False, str(error).partition("\nNext: ")[2]
        return None, str(error).partition("\n")[0].rstrip(".") or "Antigravity gave no reason"
    return True, ""


def ready(cfg: dict, kind: str, design: bool) -> dict:
    if message := problem():
        repo.refuse((message, INSTALL))
    return (repo.design_models(cfg, "antigravity") if design
            else repo.worker_models(cfg, kind.lower(), "antigravity"))


def _permission(params: dict, mode: str, questions: list[str], tool_kinds: dict[str, str]) -> dict:
    tool = params["toolCall"]
    options = params["options"]
    if tool.get("toolCallId", "").startswith("interaction_"):
        names = ", ".join(option["name"] for option in options)
        questions.append(f"\n\nQuestion: {tool['title']} (options: {names})")
        return {"outcome": "cancelled"}
    kind = tool.get("kind") or tool_kinds.get(tool.get("toolCallId"))
    allow = mode == "full" or kind in ("read", "search", "execute", "think")
    kinds = (("allow_always", "allow_once") if mode == "full" else ("allow_once",)) if allow else ("reject_once",)
    for option_kind in kinds:
        for option in options:
            if option["kind"] == option_kind:
                return {"outcome": "selected", "optionId": option["optionId"]}
    return {"outcome": "cancelled"}


def turn(top: Path, item: str, prompt: str, *, cwd: Path, mode: str, model: str,
         effort: str, again: str, ran: dict, resume: str | None = None, group: bool = True,
         probe: bool = False, extract_json: Callable[[str], dict] | None = None,
         exact_effort: bool = False) -> dict:
    with _profile_lock(again):
        return _turn(top, item, prompt, cwd=cwd.resolve(), mode=mode, model=model, effort=effort,
                     again=again, ran=ran, resume=resume, group=group, probe=probe,
                     extract_json=extract_json, exact_effort=exact_effort)


def _turn(top: Path, item: str, prompt: str, *, cwd: Path, mode: str, model: str,
          effort: str, again: str, ran: dict, resume: str | None, group: bool,
          probe: bool, extract_json: Callable[[str], dict] | None, exact_effort: bool) -> dict:
    log = cwd / "agy.log" if probe else repo.work_log(top, item)
    questions, chunks = [], []
    kind = ran.pop("model_kind", "build")
    refused_tools: list[str] = []
    message_id = None
    message_starts = [0]
    tool_names: dict[str, str] = {}
    tool_kinds: dict[str, str] = {}
    read_refusal = ("A tool was refused in read-only mode. File-writing tools, web tools, tool servers "
                    "and destructive commands are blocked. Continue the original request using the "
                    "supplied evidence and read-only commands and file tools in the repo copy.")
    unfinished = (("{detail}", "") if probe else
                  ("Antigravity ended its turn without finishing ({detail}); see {log}.", "{again}"))
    try:
        folder = profile(top, mode, top if probe else cwd)
        program = shutil.which(PROGRAM)
        if not program:
            raise FileNotFoundError(PROGRAM)
        command = [str(Path(program).absolute()), "acp", "--gemini-dir", str(folder)]
        if mode == "full":
            command.extend(FULL_FLAGS)
        env = machine.worker_env()
        if mode == "read":
            # Git settings used to prepare evidence must not change the agent's shell.
            for key, value in json.loads(env.pop(_GIT_PREPARATION_ENV, "{}")).items():
                if value is None:
                    env.pop(key, None)
                else:
                    env[key] = value
        with log.open("a", encoding="utf-8") as out, subprocess.Popen(
            command, cwd=cwd, env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=out, text=True, encoding="utf-8",
            **(codex.GROUP if group else {}),
        ) as process, machine.agent_process(process, log), _probe_deadline(process, probe):
            assert process.stdin is not None and process.stdout is not None
            serial = 0

            def send(message: dict) -> None:
                process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
                process.stdin.flush()

            def call(method: str, params: dict) -> dict:
                nonlocal serial, message_id
                serial += 1
                send({"id": serial, "method": method, "params": params})
                for line in process.stdout:
                    message = json.loads(line)
                    name = message.get("method")
                    data = message.get("params", {})
                    if name and "id" in message:
                        answer: dict[str, Any]
                        if name == "session/request_permission":
                            outcome = _permission(data, mode, questions, tool_kinds)
                            tool = data["toolCall"]
                            tool_id = tool.get("toolCallId")
                            id_only = (mode == "read" and tool_id and not tool.get("kind")
                                       and not tool_id.startswith("interaction_"))
                            if (kind == "review" or kind == "ask" and not (tool_id or "").startswith("interaction_")
                                    or tool_kinds.get(tool_id) == "execute"
                                    or id_only or mode == "read" and tool.get("kind") == "execute") and (
                                outcome["outcome"] == "cancelled" or any(
                                option["kind"] == "reject_once" and option["optionId"] == outcome.get("optionId")
                                for option in data["options"]
                            )):
                                refused_tools.append(tool.get("title") or tool_names.get(tool_id) or tool_id
                                                     or tool.get("name") or tool.get("kind") or "unknown tool")
                                message_starts.append(len(chunks))
                            answer = {"result": {"outcome": outcome}}
                        else:
                            answer = {"error": {"code": -32601, "message": "Method not found"}}
                        send({"id": message["id"], **answer})
                    elif name == "session/update":
                        update = data.get("update", {})
                        event = update.get("sessionUpdate")
                        if event == "agent_message_chunk":
                            if kind == "review" and (current_id := update.get("messageId")) != message_id:
                                message_starts.append(len(chunks))
                                message_id = current_id
                            chunks.append(update.get("content", {}).get("text", ""))
                        if mode == "read" and event in ("tool_call", "tool_call_update"):
                            tool_id = update.get("toolCallId")
                            tool_kind = update.get("kind") or (
                                "execute" if update.get("name") == "run_command" else None)
                            if tool_id and tool_kind:
                                tool_kinds[tool_id] = tool_kind
                            if event == "tool_call":
                                message_starts.append(len(chunks))
                                if tool_id and (title := update.get("title") or update.get("name")):
                                    tool_names[tool_id] = title
                            raw_output = update.get("rawOutput")
                            if ((kind in ("ask", "review") or tool_kinds.get(tool_id) == "execute")
                                    and update.get("status") == "failed" and isinstance(raw_output, str)
                                    and "permission check failed" in raw_output.lower()):
                                refused_tools.append(update.get("title") or tool_names.get(tool_id)
                                                     or update.get("name") or update.get("kind") or tool_id or "unknown tool")
                                message_starts.append(len(chunks))
                        if event == "tool_call":
                            raw = update.get("rawInput") or {}
                            action = update.get("kind")
                            if not probe and (run_id := ran.get("run_id")) and action in ("execute", "edit", "read"):
                                step = repo.worker_step("Edit" if action == "edit" else action,
                                    {"command": raw.get("CommandLine"), "path": raw.get("Path") or
                                     next(iter(update.get("locations", [])), {}).get("path")})
                                repo.record_progress(top, item, run_id, step=step)
                    elif message.get("id") == serial:
                        if "error" not in message:
                            return message.get("result") or {}
                        error = message["error"]
                        detail = str(error.get("message", error))
                        lowered = detail.lower()
                        if "trajectory not found" in lowered or (
                            method == "session/resume" and (error.get("code") == -32002
                            or "session not found" in lowered or "unknown session" in lowered)
                        ):
                            raise NoSession()
                        if any(word in lowered for word in (
                            "sign in", "signed in", "authenticate", "authentication required", "log in",
                        )):
                            step = "run agy and sign in with Google, or with a Gemini API key or Vertex AI"
                            if os.environ.get("SSH_CONNECTION"):
                                step += f" (over ssh, sign in for Forge's profile: agy acp --gemini-dir {repo.quote(folder)} --login)"
                            repo.refuse((SIGNED_OUT, f"{step}, then {{again}}"), again=again)
                        repo.refuse(unfinished, detail=detail, log=log, again=again)
                repo.refuse(unfinished, detail="no answer", log=log, again=again)

            init = call("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
            version = init.get("agentInfo", {}).get("version", "")
            if _version(version) < MINIMUM:
                repo.refuse((OLD, "run agy update, then {again}"), version=version, again=again)
            capabilities = init.get("agentCapabilities", {}).get("sessionCapabilities", {})
            if capabilities.get("resume") is None:
                repo.refuse(unfinished, detail="session resume is unavailable", log=log, again=again)
            context = {"cwd": str(cwd), "mcpServers": []}
            session = (call("session/resume", {**context, "sessionId": resume}) if resume
                       else call("session/new", context))
            if probe:
                if not session.get("sessionId"):
                    repo.refuse(unfinished, detail="Antigravity did not start a session")
                process.stdin.close()
                process.wait()
                if process.returncode:
                    repo.refuse(unfinished, detail="Antigravity did not finish the sign-in check")
                return session
            chat = resume or session["sessionId"]
            ran["chat"] = chat
            options = {option["id"]: option for option in session.get("configOptions", [])}

            def select(option_id: str, value: str) -> None:
                changed = call("session/set_config_option", {
                    "sessionId": chat, "configId": option_id, "value": value,
                })
                options.update({option["id"]: option for option in changed.get("configOptions", [])})

            def offered(option_id: str) -> list[str]:
                return [value["value"] for value in options.get(option_id, {}).get("options", [])]

            if model != "default":
                if model not in offered("model"):
                    repo.refuse(("Antigravity offers no model {model} on this account; it offers {values}.",
                                 "ask the owner, then set models.{kind}.antigravity in forge.toml, then {again}"),
                                model=model, values=", ".join(offered("model")), kind=kind, again=again)
                select("model", model)
            current = options["model"]["currentValue"]
            levels = offered("thought_level")
            if effort and effort in levels:
                select("thought_level", effort)
            elif exact_effort:
                repo.refuse(("Antigravity's {model} cannot use thinking level {effort}. Available levels: {values}.",
                             "{retry}. Use an available --effort level or omit --effort."),
                            model=current, effort=effort, values=", ".join(levels) or "none",
                            retry=again.replace(f" and --effort {effort}", ""))
            elif effort:
                print(f"Antigravity's {current} has no thinking level {effort}; it runs at its own level.")
            level = options.get("thought_level", {}).get("currentValue")
            print(f"Antigravity runs {current} at {level or 'its own level'}.", flush=True)
            ran.update(model=current, effort=level)
            usage: dict[str, int | None] = {
                "inputTokens": None, "cachedReadTokens": None,
                "outputTokens": None, "thoughtTokens": None,
            }
            tokens: dict[str, int | None] = {}

            def ask(text: str) -> dict:
                result = call("session/prompt", {
                    "sessionId": chat, "prompt": [{"type": "text", "text": text}],
                })
                reported = result.get("usage")
                for key in usage:
                    value = reported.get(key) if isinstance(reported, dict) else None
                    previous = usage[key]
                    if type(value) is int:
                        usage[key] = (previous if previous is not None else 0) + value
                cached = usage["cachedReadTokens"]
                input_tokens = usage["inputTokens"]
                total_input = (input_tokens + cached
                               if input_tokens is not None and cached is not None else input_tokens)
                tokens.update(input_tokens=total_input,
                              cached_input_tokens=cached, output_tokens=usage["outputTokens"],
                              reasoning_output_tokens=usage["thoughtTokens"])
                ran.update(tokens)
                return result

            def review_report(result: dict) -> str:
                if not (extract_json and refused_tools and result.get("stopReason") in ("end_turn", "cancelled")):
                    return ""
                # Tool calls can interrupt the text stream. Autoreview validates the report.
                messages = ["".join(chunks[start:end]) for start, end in
                            zip(message_starts, message_starts[1:] + [len(chunks)]) if start < end]
                for text in (*reversed(messages), "".join(chunks + questions)):
                    try:
                        completion = extract_json(text).get("review_completion")
                    except (SystemExit, ValueError, RecursionError):
                        continue
                    if completion in ("complete", "incomplete"):
                        return text
                return ""

            result = ask(prompt)
            report = review_report(result)
            # ACP permission requests can omit the tool kind.
            stop = result.get("stopReason")
            retry = (not report if extract_json else kind == "ask" or stop == "cancelled"
                     or not "".join(chunks[message_starts[-1]:]).strip())
            before_retry = len(refused_tools)
            if refused_tools and stop in ("end_turn", "cancelled") and retry:
                chunks.clear()
                questions.clear()
                message_starts[:] = [0]
                message_id = None
                result = ask(read_refusal
                             + (" Return the JSON review report specified in the original request." if extract_json else ""))
                report = review_report(result)
                if not extract_json and kind != "ask" and (
                    len(refused_tools) > before_retry or not "".join(chunks).strip()
                ):
                    repo.refuse(unfinished, detail="a tool was refused", log=log, again=again)
            stop = result.get("stopReason")
            if kind == "ask" and stop == "end_turn":
                if not "".join(chunks).strip():
                    raise repo.Refused("Antigravity finished without answer text.", again)
                if len(refused_tools) == before_retry:
                    refused_tools.clear()
                if refused_tools:
                    raise repo.Refused("Antigravity could not finish the answer.", again)
            if stop != "end_turn" and not (extract_json and refused_tools):
                repo.refuse(unfinished, detail=stop or "no answer", log=log, again=again)
            process.stdin.close()
            response = {"session": chat, "text": "".join(chunks + questions), "stop": stop,
                        "model": current, "tokens": tokens}
            if refused_tools:
                response["refused_tool"] = " ".join(refused_tools[-1].split()) or "unknown tool"
                response["report"] = report
            return response
    except repo.Refused as error:
        if kind == "ask" and refused_tools:
            names = dict.fromkeys(" ".join(name.split()) or "unknown tool" for name in refused_tools)
            raise repo.Refused(f"Refused calls: {', '.join(names)}.\n{error}", "", error.code) from None
        raise
    except (OSError, ValueError, KeyError, TypeError) as error:
        repo.refuse(unfinished, detail=str(error), log=log, again=again)


@contextmanager
def _probe_deadline(process: subprocess.Popen[str], probe: bool):
    if not probe:
        yield
        return
    def stop() -> None:
        if process.poll() is None:
            codex._stop(codex.identity(process.pid) or {"pid": process.pid}, True)
    timer = Timer(30, stop)
    timer.start()
    try:
        yield
    finally:
        timer.cancel()
        timer.join()
