"""The test harness: a temp repo with a bare remote, a stub gh, and hook payload builders.

Subprocess tests drive the real `forge` command and check its output, git, files a
human reads and calls the stubs recorded (spec criterion 4). Pure scoring tests
can import from `forge.score` and check deterministic return values.
"""
from __future__ import annotations

import json
import os
import re
import runpy
import shutil
import signal
import stat
import subprocess
import sys
import textwrap
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Callable, TypeVar

import pytest
import _pytest.pathlib
import _pytest.tmpdir

ROOT = Path(__file__).resolve().parents[1]
REAL_UV = shutil.which("uv")  # Capture before any test adds a command stub to PATH.
REAL_CODEX_HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
CODEX_PIN = "0.179.0"
CLAUDE_PIN = "0.2.201"
CODEX_SDK = Path("forge/codex-sdk") / f"openai-codex-{CODEX_PIN}"
CLAUDE_SDK = Path("forge/claude-sdk") / f"claude-agent-sdk-{CLAUDE_PIN}"


def source_version() -> str:
    source = (ROOT / "src/forge/__init__.py").read_text(encoding="utf-8")
    return re.search(r'^__version__\s*=\s*"([^"]+)"', source, re.MULTILINE).group(1)


_prepared_tools: dict[str, str] = {}
_case_needs_process_scan: bool | None = None


class _ForegroundExecutable(str):
    """Mark the exact executable passed by an approved foreground call."""


def _track_process_launch(event: str, args: tuple[Any, ...]) -> None:
    global _case_needs_process_scan
    if _case_needs_process_scan is not False:
        return
    if event == "subprocess.Popen":
        _case_needs_process_scan = not isinstance(args[0], _ForegroundExecutable)
    elif event in ("os.system", "os.fork", "os.forkpty", "os.posix_spawn", "os.spawn", "os.exec", "pty.spawn"):
        _case_needs_process_scan = True


def pytest_configure(config: pytest.Config) -> None:
    if os.name == "posix":
        sys.addaudithook(_track_process_launch)
    for marker, description in (
        ("forge_companion", "a test of an optional Forge companion"),
        ("forge_starters", "starter and feature companion checks"),
        ("forge_setup", "optional setup delivery checks"),
        ("forge_ui", "UI companion checks"),
        ("forge_aws", "AWS companion checks"),
        ("forge_wheels", "installed-wheel integration checks"),
    ):
        config.addinivalue_line("markers", f"{marker}: {description}")
    directory = os.environ.get("FORGE_TEST_TOOLS_DIR")
    if directory is None:
        return
    setup = runpy.run_path(str(ROOT / "scripts/prepare_test_tools.py"))
    path = Path(directory).expanduser().resolve()
    try:
        prepared = setup["prepared_environment"](path)
    except ValueError as error:
        raise pytest.UsageError(f"FORGE_TEST_TOOLS_DIR={path}: {error}. "
                                f'Run {setup["SETUP"]} "{path}" with network access.') from error
    environment = pytest.MonkeyPatch()
    config.add_cleanup(environment.undo)
    for name, value in prepared.items():
        environment.setenv(name, value)
        environment.setitem(_prepared_tools, name, value)


# Use suite names without the test module prefix. The picker treats module names in
# conftest as shared fixture dependencies, even when they appear in string literals.
_STARTER_FILES = {
    "starter_app", "python_starter", "polish_parts",
    "libs_layout", "starter_lint_settings", "one_company",
    "feature_projects", "feature_command", "feature_access",
    "starter_tree", "module_schemas", "mcp", "agent_ready",
    "request_log", "mcp_resources", "proxy_error_pages",
    "noscreens_rules", "notifications", "member_removal",
    "mcp_guide", "mcp_resources_guide", "member_removal_guide",
    "request_log_guide", "noscreens_guide", "react_starter",
    "python_feature_service_source", "feature_remove",
    "feature_nx_project_files", "feature_member_default",
    "affected_ts_starter", "affected_py_starter",
    "database_starters", "database_money", "database_kinds",
    "defaults_soft_delete", "one_company_guide", "noscreens_starters",
    "starter_timed_groups", "gencommit_starter", "calm_parts",
    "javascript_test_changes_choose_one_group", "chromium_package_refresh",
    "shipped_scripts_lint", "release_bench_steps",
    "pnpm_bootstrap_order", "zod_starter", "render_check",
    "close_refuses_owner_design_rules",
}
_SETUP_FILES = {
    "live_adopt", "client_setup_and_migration", "client_setup_matches_stack",
    "init_ships_playwright_rules", "init_uses_signed_in_tools",
    "init_requires_git_identity", "host_setup", "setup_proposes_a_fast_test",
}
_UI_FILES = {"polish_checks", "theme_check", "theme_guide"}
_AWS_FILES = {"aws_setup", "aws_switch", "aws_webhook"}
_COMPANION_TESTS = {
    ("companion_starters", "test_2_starters_install_on_use_and_generate_features_offline"): "forge_starters",
    ("design_skills", "test_8_a_client_repo_gets_the_design_skills_and_the_installers_install_them"): "forge_setup",
    ("design_skills", "test_9_installed_ui_wheel_supports_setup_sync_and_offline_doctor"): "forge_ui",
    ("design_skill_selection", "test_2_setup_installs_only_the_companion_skills_for_the_app"): "forge_setup",
    ("upgrade_to_installed_release", "test_2_earlier_starter_repos_upgrade_and_sync_with_the_installed_ui_wheel"): "forge_ui",
    ("fix_app_baseline", "test_1_installed_sync_ships_app_baseline_to_both_agents"): "forge_ui",
    ("trim_skills", "test_2_sync_ships_one_source_copy_in_wheel_sdist_and_editable"): "forge_ui",
    ("setup", "test_28_sync"): "forge_setup",
    ("client_package_cache", "test_1_new_client_reuses_packages_and_dependency_layers"): "forge_starters",
    ("companion_release", "test_4_built_wheels_support_core_and_all_companion_entry_points"): "forge_wheels",
}


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]):
    """Assign each companion test before pytest applies its marker selection."""
    for item in items:
        module = item.path.stem.removeprefix("test_")
        test_name = item.originalname or item.name
        group = _COMPANION_TESTS.get((module, test_name))
        if module == "companion_starters" and test_name == "test_3_core_closes_work_offline":
            if getattr(item, "callspec", None) and item.callspec.params.get("flow") == "canvas-signoff":
                group = "forge_starters"
        if module == "setup" and test_name == "test_29_doctor":
            if getattr(item, "callspec", None) and item.callspec.params.get("case") in {
                    "no impeccable", "impeccable only for codex",
                    "impeccable only in the repo's .agents", "impeccable in CLAUDE_CONFIG_DIR"}:
                group = "forge_ui"
        if module == "upgrade_skips_model_review" and test_name == "test_2_pure_upgrade_in_a_repo_with_a_lockfile_skips_review":
            if getattr(item, "callspec", None) and item.callspec.params.get("case") == "starter-pnpm":
                group = "forge_setup"
        if module == "services_list" and test_name == "test_1_new_apps_list_one_main_service":
            if getattr(item, "callspec", None) and item.callspec.params.get("kind") in {"react", "python"}:
                group = "forge_starters"
        if module == "faster_checks_suggestions" and test_name == "test_3_doctor_and_sync_name_only_faster_checks_the_repo_lacks":
            if getattr(item, "callspec", None) and item.callspec.params.get("init_args"):
                group = "forge_starters"
        if module == "calm_guidance" and test_name == "test_1_starter_guidance_adds_controls_only_when_needed":
            group = "forge_starters"
        if module == "calm_guidance" and test_name in {
                "test_2_close_accepts_a_folding_shell_without_search_and_delivers_skill_rules",
                "test_3_guide_explains_three_rules_and_review_gets_the_one_motion_standard"}:
            group = "forge_ui"
        if module.startswith(("defaults_", "assistant_")) or module in _STARTER_FILES:
            group = "forge_starters"
        if module in _SETUP_FILES:
            group = "forge_setup"
        if module in _UI_FILES:
            group = "forge_ui"
        if module in _AWS_FILES:
            group = "forge_aws"
        if group:
            item.add_marker("forge_companion")
            item.add_marker(group)
    yield


def prepared_npm_environment(tmp_path: Path) -> dict[str, str]:
    if not _prepared_tools:
        return {}
    cache = tmp_path / "npm-cache"
    cache.mkdir(exist_ok=True)
    downloads = cache / "_cacache"
    if not downloads.exists():
        source = Path(_prepared_tools["npm_config_cache"]) / "_cacache"
        if os.name == "nt":
            shutil.copytree(source, downloads)
        else:
            downloads.symlink_to(source, target_is_directory=True)
    if os.name == "nt":  # Match the keys in os.environ before merging into a child environment.
        return {"NPM_CONFIG_CACHE": str(cache), "NPM_CONFIG_OFFLINE": "true"}
    return {"npm_config_cache": str(cache), "npm_config_offline": "true"}


def prepared_pnpm_environment(store_key: str) -> dict[str, str]:
    if not _prepared_tools:
        return {}
    return {"COREPACK_HOME": _prepared_tools["COREPACK_HOME"],
            store_key: _prepared_tools["npm_config_store_dir"]}

IDLE_MACHINE = """from forge import machine
machine.memory = lambda: dict(total_bytes=16_000_000_000, available_bytes=8_000_000_000)
machine.busy_runners = lambda: 0
"""

# `forge` on PATH runs this checkout's src/forge, whatever else is installed.
FORGE_SHIM = """#!{python}
import os, signal, sys
# Work rounds wait while the machine is busy; tests that need a load set their own.
if hasattr(os, "getloadavg"):
    os.getloadavg = lambda: (0.0, 0.0, 0.0)
signal.signal(signal.SIGINT, signal.default_int_handler)
sys.path.insert(0, {src!r})
from forge.cli import main
sys.exit(main())
""".replace("from forge.cli import main", IDLE_MACHINE + "from forge.cli import main")
REPO_FORGE_SHIM = FORGE_SHIM.format(python=sys.executable, src=str(ROOT / "src")).replace(
    "from forge.cli import main",
    "if sys.argv[1:2] in (['next'], ['upgrade']):\n    import forge_test_pypi\n"
    "from forge.cli import main",
)


def idle_land_children(repo):
    """Multi-item land starts Python directly, bypassing the Forge shim's idle machine."""
    (repo.bin / "sitecustomize.py").write_text(
        "import os, sys\nif hasattr(os, 'getloadavg'):\n"
        "    os.getloadavg = lambda: (0.0, 0.0, 0.0)\n"
        "if sys.argv[:2] == ['-c', 'land']:\n"
        f"    sys.path.insert(0, {(ROOT / 'src').as_posix()!r})\n"
        + textwrap.indent(IDLE_MACHINE, "    "), encoding="utf-8")


def machine_cores(repo, count, system_count=None):
    """Report a machine's CPU count at the command boundary, without a production test flag."""
    override = (f"import os\nos.cpu_count = lambda: {count if system_count is None else system_count!r}\n"
                f"os.process_cpu_count = lambda: {count!r}\n")
    shim = repo.bin / "forge"
    source = shim.read_text("utf-8")
    shim.write_text(source.replace("from forge.cli import main",
        override + "from forge.cli import main"), "utf-8")
    # Inline Python test commands inherit PYTHONPATH, but do not use the Forge launcher.
    startup = repo.bin / "sitecustomize.py"
    startup.write_text((startup.read_text("utf-8") if startup.exists() else "") + override, "utf-8")


def machine_runners(repo, count: int | Path = 0):
    """Supply runner inventory to inline Python too; keep process identity queries real."""
    command = "tasklist" if os.name == "nt" else "ps"
    real = shutil.which(command)
    args = ["/FO", "CSV", "/NH"] if os.name == "nt" else ["-axo", "comm="]
    reading = (f"int(pathlib.Path({count.as_posix()!r}).read_text('utf-8'))"
               if isinstance(count, Path) else repr(count))
    worker = ('"Runner.Worker.exe","101","Console","1","100 K"\n'
              if os.name == "nt" else "/runner/bin/Runner.Worker\n")
    _install(repo.bin, command, f'''#!{sys.executable}
import pathlib, subprocess, sys
if sys.argv[1:] == {args!r}:
    sys.stdout.write({worker!r} * {reading})
else:
    sys.exit(subprocess.call([{json.dumps(real)}, *sys.argv[1:]], timeout=60))
''')

GH_STUB = """#!{python}
# Stub gh: records each call's arguments; the newest matching response answers.
import json, pathlib, subprocess, sys
from json_log import append_json
here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
append_json(here / "gh-calls.jsonl", args)
if "query=@-" in args:
    append_json(here / "gh-queries.jsonl", sys.stdin.read())
if "--body-file" in args:  # the body as sent: the next call may rewrite the same file
    path = args[args.index("--body-file") + 1]
    body = sys.stdin.read() if path == "-" else pathlib.Path(path).read_text("utf-8")
    append_json(here / "gh-bodies.jsonl", body)
responses = here / "gh-responses.json"
rules = json.loads(responses.read_text("utf-8")) if responses.exists() else []
queue_query = args[:2] == ["api", "graphql"] and any("mergeQueue(branch:" in arg for arg in args)
for rule in reversed(rules):
    if queue_query and rule["args"] in (["api"], ["api", "graphql"]):
        continue
    if args[:len(rule["args"])] == rule["args"]:
        if rule.get("then"):  # answers for the next calls, in order; the last one repeats
            rule["stdout"] = rule["then"].pop(0) if len(rule["then"]) > 1 else rule["then"][0]
            responses.write_text(json.dumps(rules))
        sys.stdout.write(rule["stdout"])
        sys.stderr.write(rule["stderr"])
        sys.exit(rule["exit"])
if queue_query:
    # Ordinary merge command fixtures have no configured queue. Queue-specific tests replace this
    # at the GitHub edge with the queue and pull request data they exercise.
    sys.stdout.write(json.dumps({{"data": {{"repository": {{"mergeQueue": None}}}}}}))
    sys.exit(0)
if args[:2] == ["pr", "view"] and args[-2] == "--json" and args[-1] in (
        "mergeable,headRefOid", "mergeable,headRefOid,number,headRefName"):
    # Ordinary close fixtures have a mergeable pull request on the real pushed head.
    # Explicit responses above still own API errors and conflicting/unknown states.
    head = subprocess.check_output(["git", "ls-remote", "--heads", "origin",
                                    "refs/heads/" + args[2]], text=True,
                                   stdin=subprocess.DEVNULL, timeout=60).split()[0]
    sys.stdout.write(json.dumps({{"mergeable": "MERGEABLE", "headRefOid": head,
                                 "number": 7, "headRefName": args[2]}}))
    sys.exit(0)
sys.stderr.write("stub gh: no response for: gh " + " ".join(args) + "\\n")
sys.exit(1)
"""


def _install(bin_dir: Path, name: str, text: str) -> None:
    path = bin_dir / name
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    if os.name == "nt":  # Windows finds commands by extension; a .cmd hands off to Python.
        (bin_dir / f"{name}.cmd").write_text(f'@"{sys.executable}" "%~dp0{name}" %*\n',
                                             encoding="utf-8")


def _sdk_ready(env: Path) -> bool:
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if (env / "forge-sdk-ready").is_file():
        try:
            return subprocess.run([python, "-I", "-c", "pass"], capture_output=True,
                                  timeout=10).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            pass  # A restart can remove the Python that this cached venv points to.
    return False


@contextmanager
def _cached_sdk(env: Path, pin: str):
    """Build privately; only the publisher may replace a cache that is still broken."""
    if _sdk_ready(env):
        yield None
        return
    env.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="building-", dir=env.parent) as folder:
        build = Path(folder)
        yield build
        (build / "forge-sdk-ready").write_text(pin + "\n", encoding="utf-8")
        # Keep the lock outside the directory being replaced, and never unlink it:
        # other workers must lock the same file even after a publication.
        with env.with_suffix(".lock").open("a+b") as lock:
            lock.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                if not _sdk_ready(env):
                    if env.exists():
                        shutil.rmtree(env)
                    build.rename(env)
            finally:
                if os.name == "nt":
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock, fcntl.LOCK_UN)


def _claude_sdk_env(data: Path, pin: str = CLAUDE_PIN) -> None:
    """The Claude Agent SDK's separate Python environment under this XDG_DATA_HOME."""
    env = data / "forge" / "claude-sdk" / f"claude-agent-sdk-{pin}"
    with _cached_sdk(env, pin) as build:
        if build is not None:
            subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(build)], check=True,
                           stdin=subprocess.DEVNULL, timeout=120)


def _install_claude_sdk(bin_dir: Path, data: Path) -> None:
    """A separate Python environment, with only the SDK's external edge replaced."""
    pin = CLAUDE_PIN
    _claude_sdk_env(data, pin)
    package = bin_dir / "claude_agent_sdk"
    package.mkdir(exist_ok=True)
    shutil.copyfile(ROOT / "tests/stubs/claude_agent_sdk.py", package / "__init__.py")
    metadata = bin_dir / f"claude_agent_sdk-{pin}.dist-info"
    metadata.mkdir(exist_ok=True)
    (metadata / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: claude-agent-sdk\nVersion: {pin}\n", encoding="utf-8")


PROGRAM = """import os
import shutil
from pathlib import Path


def bundled_codex_path():
    return Path(os.environ.get("CODEX_BIN") or shutil.which("codex-app-server"))
"""


@pytest.fixture(scope="session")
def sdk_data(pytestconfig: pytest.Config) -> Path:
    """An XDG_DATA_HOME holding Forge's SDK environment: the pinned SDK and the libraries its
    METADATA requires, but not its Codex program. Built once, then kept in pytest's cache."""
    PIN = CODEX_PIN
    uv = REAL_UV
    if uv is None:
        pytest.skip("uv is missing, so the Codex SDK test environment can't be built")
    data = pytestconfig.cache.mkdir(f"codex-sdk-{PIN}-sync")
    # Forge checks both SDKs under one XDG_DATA_HOME, and many tests point it here directly.
    _claude_sdk_env(data)
    env = data / CODEX_SDK
    with _cached_sdk(env, PIN) as build:
        if build is None:
            return data
        python = build / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        # The cache outlives repo fixtures and their private uv Python install homes.
        subprocess.run([uv, "venv", "-q", "--python", sys.executable, str(build)], check=True)
        subprocess.run([uv, "pip", "install", "-q", "--python", str(python), "--no-deps",
                        f"openai-codex=={PIN}"], check=True)
        site = Path(subprocess.run([python, "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
                                   capture_output=True, text=True, check=True).stdout.strip())
        metadata = (next(site.glob("openai_codex-*.dist-info")) / "METADATA").read_text(encoding="utf-8")
        needs = [line.split(":", 1)[1].strip() for line in metadata.splitlines()
                 if line.startswith("Requires-Dist:") and "openai-codex-cli-bin" not in line]
        subprocess.run([uv, "pip", "install", "-q", "--python", str(python), *needs], check=True)
        (site / "codex_cli_bin.py").write_text(PROGRAM, encoding="utf-8")
        info = site / f"openai_codex_cli_bin-{PIN}.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(f"Name: openai-codex-cli-bin\nVersion: {PIN}\n", encoding="utf-8")
    return data


T = TypeVar("T")


_inside = threading.local()


def patient(action: Callable[[], T]) -> T:
    """Run a file action, retrying a PermissionError for up to five seconds: on Windows a process
    renaming a file over this one, or a moment late to exit, holds it briefly. An action inside
    another's retry runs once, since the outer one retries it."""
    if getattr(_inside, "retrying", False):
        return action()
    _inside.retrying = True
    try:
        for _ in range(100):
            try:
                return action()
            except PermissionError:
                time.sleep(0.05)
        return action()
    finally:
        _inside.retrying = False


def _patiently(owner: Any, name: str) -> None:
    real = getattr(owner, name)

    def retried(*args: Any, **kwargs: Any) -> Any:
        return patient(lambda: real(*args, **kwargs))
    setattr(owner, name, retried)


# Every test helper reads, writes, copies and deletes files through these, so each one waits out a
# lock. copytree copies each file with the retried copy2 instead of retrying the whole tree.
for _owner, _names in ((Path, ("read_text", "read_bytes", "write_text", "write_bytes", "touch",
                               "unlink", "rename", "replace", "chmod")),
                       (shutil, ("copy", "copy2", "copyfile", "move")),
                       (os, ("unlink", "remove", "rename", "replace", "chmod"))):
    for _name in _names:
        _patiently(_owner, _name)
_copytree = shutil.copytree


def _copy_tree(src: Any, dst: Any, *args: Any, **kwargs: Any) -> Any:
    if len(args) < 3:  # copytree passes copy_function by position to its subfolders
        kwargs.setdefault("copy_function", shutil.copy2)
    return _copytree(src, dst, *args, **kwargs)


shutil.copytree = _copy_tree


_rmtree = shutil.rmtree


def _remove_tree(path: Any, ignore_errors: bool = False, *args: Any, **kwargs: Any) -> Any:
    if not ignore_errors:
        return patient(lambda: _rmtree(path, ignore_errors, *args, **kwargs))
    # Best-effort cleanup must not wait five seconds for every read-only or locked file.
    nested = getattr(_inside, "retrying", False)
    _inside.retrying = True
    try:
        return _rmtree(path, ignore_errors, *args, **kwargs)
    finally:
        _inside.retrying = nested


shutil.rmtree = _pytest.tmpdir.rmtree = _remove_tree
_rm_error = _pytest.pathlib.on_rm_rf_error


def _skip_locked(func: Any, path: Any, excinfo: Any, **kwargs: Any) -> Any:
    try:
        error = excinfo if isinstance(excinfo, BaseException) else excinfo[1]
        if isinstance(error, PermissionError) and func in (os.unlink, os.remove):
            mode = os.lstat(path).st_mode
            if stat.S_ISREG(mode) and not mode & stat.S_IWUSR:
                # Windows Git objects need only their own read-only bit cleared.
                # Pytest's fallback chmods every ancestor for each object.
                try:
                    os.chmod(path, mode | stat.S_IWUSR)
                    func(path)
                    return True
                except PermissionError:
                    pass  # Retain pytest's parent-permission recovery when needed.
        return _rm_error(func, path, excinfo, **kwargs)
    except FileNotFoundError:
        return False
    except PermissionError:
        # Pytest already retries read-only files after chmod; a persistent lock is skipped.
        return False


_pytest.pathlib.on_rm_rf_error = _skip_locked

def default_forge_timeout() -> int:
    """Default Repo.forge subprocess timeout, with headroom for release-map tracing."""
    if os.name == "nt":
        return 240
    return 180 if os.environ.get("_FORGE_MAP_TRACE") else 60


class Repo:
    """A git repo on main whose origin is a bare remote, with forge and a stub gh on PATH."""

    def __init__(self, path: Path, bin_dir: Path, request: pytest.FixtureRequest | None = None):
        self.path, self.bin = path, bin_dir
        self._request = request

    def at(self, path: Path) -> Repo:
        return Repo(path, self.bin, self._request)

    def enable_codex_sdk(self, source: Path | None = None) -> None:
        data = self.bin.parent / "data"
        target = data / CODEX_SDK
        if not target.exists():
            if source is None:
                assert self._request is not None
                source = self._request.getfixturevalue("sdk_data") / CODEX_SDK
            shutil.copytree(source, target, symlinks=True)

    def enable_claude_sdk(self) -> None:
        data = self.bin.parent / "data"
        if not (data / CLAUDE_SDK).exists() and self._request is not None:
            seed = self._request.getfixturevalue("empty_claude_sdk")
            shutil.copytree(seed / CLAUDE_SDK, data / CLAUDE_SDK, symlinks=True)
        if not (self.bin / "claude_agent_sdk").exists():
            _install_claude_sdk(self.bin, data)

    def enable_sdks(self) -> None:
        self.enable_codex_sdk()
        self.enable_claude_sdk()

    def git(self, *args: str, cwd: Path | None = None, _fixture_remote: bool = False) -> str:
        git = _ForegroundExecutable("git") if os.name == "posix" and _fixture_remote else "git"
        try:
            return subprocess.run([git, *args], cwd=cwd or self.path, check=True, capture_output=True,
                                  text=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=60).stdout.strip()
        except subprocess.CalledProcessError as error:
            error.add_note(error.stdout + error.stderr)
            raise

    def forge(self, *args: str, input: str = "", cwd: Path | None = None,
              timeout: float | None = None) -> subprocess.CompletedProcess[str]:
        """Run the real forge command; stdin is empty unless given. Windows gets four minutes: its
        heaviest commands (init, migrate, close) start hundreds of git processes, and on a hosted
        Windows runner under a parallel run's load one took past two minutes."""
        data = self.bin.parent / "data"
        if args[:1] in (("read",), ("sync",)) and os.environ.get("XDG_DATA_HOME") == str(data):
            # A probe that removed a private environment must reach Forge with it absent.
            if args[0] == "sync" and self._request is not None and not (data / CODEX_SDK.parent).exists():
                self.enable_codex_sdk()
            if not (data / CLAUDE_SDK.parent).exists():
                self.enable_claude_sdk()
        python, launcher = sys.executable, self.bin / "forge"
        if (os.name == "posix" and args == ("--version",) and cwd is None
                and self.path == self.bin.parent / "repo" and self._request is not None
                and launcher.is_file() and launcher.read_bytes() == REPO_FORGE_SHIM.encode()):
            python = _ForegroundExecutable(python)
        return subprocess.run([python, str(launcher), *args],
                              cwd=cwd or self.path, input=input, capture_output=True, text=True,
                              encoding="utf-8", timeout=timeout or default_forge_timeout())

    def write(self, rel: str, text: str) -> Path:
        path = self.path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def pypi(self, *answers: str | int) -> None:
        (self.bin / "pypi-responses.json").write_text(json.dumps(answers), encoding="utf-8")

    def pypi_calls(self) -> list[float]:
        log = self.bin / "pypi-calls.jsonl"
        return [json.loads(line) for line in log.read_text("utf-8").splitlines()] if log.exists() else []


class StubGh:
    """Tell the stub gh what to answer, and read back the calls it got."""

    def __init__(self, bin_dir: Path):
        self.responses, self.log = bin_dir / "gh-responses.json", bin_dir / "gh-calls.jsonl"

    def respond(self, *args: str, stdout: str = "", stderr: str = "", exit: int = 0) -> None:
        """Answer any call starting with args. The newest matching response wins."""
        rules = json.loads(self.responses.read_text("utf-8")) if self.responses.exists() else []
        rules.append({"args": list(args), "stdout": stdout, "stderr": stderr, "exit": exit})
        pending = self.responses.with_suffix(".tmp")
        pending.write_text(json.dumps(rules), encoding="utf-8")
        pending.replace(self.responses)

    def calls(self, *prefix: str, path: str | None = None,
              query: str | None = None) -> list[list[str]]:
        if not self.log.exists():
            return []
        calls = [json.loads(line) for line in self.log.read_text("utf-8").splitlines()]
        # Keep tests tied to the route or query they own, not GitHub call order.
        return [call for call in calls
                if call[:len(prefix)] == list(prefix)
                and (path is None or any(path in arg for arg in call))
                and (query is None or any(query in arg for arg in call))]


@pytest.fixture(autouse=True)
def isolated_forge_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Every Forge subprocess must write its per-machine repo list inside this test's temp folder.
    monkeypatch.setenv("APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME",
                       str(tmp_path / "config"))
    monkeypatch.setenv("FORGE_TEST_ROOT", str(tmp_path.resolve()))


def _left(tmp_path: Path) -> list[str]:
    """This test's processes still running or stopped: every process a test starts names its temp
    folder in its command/environment or records its identity before it can outlive the worker."""
    recorded = []
    markers = [Path(folder, name) for folder, _, names in os.walk(tmp_path)  # skips vanished folders
               for name in names if name.endswith(".owned-process.json")]
    for marker in markers:
        from test_lanes_agents import alive

        try:
            process = json.loads(marker.read_text("utf-8"))
        except FileNotFoundError:  # its test removed it while this scan ran
            continue
        # Windows process creation times use 100-nanosecond ticks since 1601; Python 3.11's clock
        # there moves in 15.6 ms steps, so allow one step before the recorded time.
        before = (process["at_ns"] // 100 + 116444736000000000 + 160_000 if os.name == "nt"
                  else process["at_ns"] // 1000000000)
        if process["pid"] != os.getpid() and alive(process["pid"], before):
            recorded.append(f'{process["pid"]} {marker}')
    if os.name == "nt":
        return recorded
    listed = subprocess.run(["ps", "axeww", "-o", "pid=,stat=,command="], capture_output=True,
                            text=True, env={"PATH": "/bin:/usr/bin"}).stdout  # ps's own env is clean
    mark = f"{tmp_path}{os.sep}"
    return recorded + [" ".join(line.split()[:1] + line.split()[2:]) for line in listed.splitlines()
            if mark in line and not line.split()[1].startswith("Z")
            and int(line.split()[0]) != os.getpid()]


def _end_left(path: Path) -> list[str]:
    """Wait for the processes that name path to go, end any still there, and return those."""
    grace_seconds = float(os.environ.get("PYTEST_PROCESS_GRACE_SECONDS", "10"))
    for _ in range(int(grace_seconds * 2)):  # a process the test just ended may take a moment to go
        left = _left(path)
        if not left:
            return []
        time.sleep(0.5)
    for line in left:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", line.split()[0]],
                               capture_output=True, timeout=10)
            else:
                os.kill(int(line.split()[0]), signal.SIGKILL)  # SIGKILL ends a stopped process too
        except ProcessLookupError:
            pass
    for _ in range(20):
        if not _left(path):
            break
        time.sleep(0.05)
    return left


def _check_processes(name: str, path: Path) -> None:
    left = _end_left(path)
    if left:
        pytest.fail(f"{name} left processes running: "
                    + "; ".join(line[:200] for line in left), pytrace=False)


@pytest.fixture(autouse=True)
def no_process_left(request: pytest.FixtureRequest, tmp_path: Path) -> Any:
    yield
    if os.name != "posix":
        _check_processes(request.node.name, tmp_path)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item: pytest.Item, nextitem: pytest.Item | None):
    global _case_needs_process_scan
    if os.name == "posix":
        _case_needs_process_scan = False
    try:
        return (yield)
    finally:
        _case_needs_process_scan = None


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item: pytest.Item, nextitem: pytest.Item | None):
    path = item.funcargs.get("tmp_path") if os.name == "posix" else None
    try:
        return (yield)
    finally:
        if path is not None and _case_needs_process_scan:
            _check_processes(item.name, path)


def pytest_sessionfinish(session: pytest.Session) -> None:
    """At the end of the run, once more over every test's temp folder: a test whose worker crashed
    never reached its own check. Each folder is named after its test."""
    if hasattr(session.config, "workerinput"):  # the controller checks once
        return
    base = session.config._tmp_path_factory.getbasetemp()  # type: ignore[attr-defined]
    left = _end_left(base)
    if not left:
        return
    folder = re.compile(re.escape(f"{base}{os.sep}")
                        + rf"(?:popen-gw\d+{re.escape(os.sep)})?([^/\\\s]+)")
    report = session.config.pluginmanager.get_plugin("terminalreporter")
    report.line("")
    for line in left:
        found = folder.search(line)
        report.line(f"The test with temp folder {found[1] if found else base} left processes "
                    f"running: {line[:200]}")
    session.exitstatus = pytest.ExitCode.TESTS_FAILED


# The environment Forge reads at run time, pinned for every test so none inherits it from the
# shell, a git hook or the agent session running the suite:
# - Codex coordinates: CODEX_THREAD_ID is set and CLAUDECODE is unset. `forge read` needs a
#   coordinating app, and from Codex a cold read runs on the stub claude, as most tests expect.
#   A Codex round would run as the session's own subagent, so a test that builds on Codex through
#   the kit says so with the `claude_session` fixture; a test that needs no session deletes both.
# - No Forge run around it: every FORGE_ variable (worker marker, test budget, pinned release,
#   checkout forwarding, waits) is unset, then CI polling defaults to 0.01 seconds for tests.
#   Interval and controlled-clock tests select their own value. FORGE_LIVE_CODEX stays:
#   it is the real-Codex opt-in, set only by the codex-smoke workflow.
# - No tool overrides: CODEX_BIN, CLAUDE_BIN and AUTOREVIEW are unset; a stub sets its own.
# - No outer git: every GIT_ variable is unset (they leak in when tests run inside a git hook);
#   the `repo` fixture gives git its own config.
# - Machine lanes: the forge shim reports an idle machine; `machine_cores` sets a core count.
# Time zones need no pin: Forge writes UTC times and runs `ps` with TZ=UTC itself.
@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # Outer test-selection flags must not change a client's own pytest command.
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    # The checkout launcher exposes src through PYTHONPATH; clients and released tools must not.
    monkeypatch.delenv("PYTHONPATH", raising=False)
    # Private _FORGE_MAP_* settings carry release coverage across the child launcher.
    for name in list(os.environ):
        if name.startswith(("GIT_", "FORGE_")) and name not in ("FORGE_LIVE_CODEX", "FORGE_TEST_ROOT") or name in (
                "CLAUDECODE", "CODEX_BIN", "CLAUDE_BIN", "AUTOREVIEW", "ANTIGRAVITY_CONVERSATION_ID",
                "ANTIGRAVITY_APP_DATA_DIR"):
            monkeypatch.delenv(name)
    # Set this after isolation, which would remove a session-level FORGE_ default.
    # Autouse covers commands in tests that do not use the repo fixture too.
    monkeypatch.setenv("FORGE_CHECKS_POLL", "0.01")
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    # cmd.exe expands %CI% in a .cmd stub's arguments, case-insensitively: git's
    # --format=%x00%cI%x00 would reach git as %x00truex00 on CI runners.
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    # Workflow fixtures choose their own attempt; a host CI retry is not a client retry.
    monkeypatch.delenv("GITHUB_RUN_ATTEMPT", raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")


@pytest.fixture(scope="session")
def seed_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("seed-repo")
    remote, path = folder / "remote.git", folder / "repo"
    path.mkdir()
    (path / "README.md").write_text("# A test repo\n", encoding="utf-8")
    # Session fixtures run before per-test isolation. Ignore the host's Git config
    # and any outer hook/worktree variables while constructing this plain repo.
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    for args in (
        ["init", "-q", "--bare", "-b", "main", str(remote)],
        ["init", "-q", "-b", "main", str(path)],
        ["add", "README.md"],
        ["commit", "-q", "-m", "First commit"],
        ["remote", "add", "origin", str(remote)],
        ["push", "-q", "-u", "origin", "main"],
        ["remote", "set-head", "origin", "main"],
    ):
        subprocess.run(["git", "-c", "user.name=Forge Test", "-c",
                        "user.email=forge-test@example.com", "-c", "commit.gpgsign=false", *args],
                       cwd=path, env=env, check=True, capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=60)
    # The stub Codex's accepted requests write these; a worker would not leave them uncommitted.
    (path / ".git" / "info" / "exclude").write_text("ran-stub-ask-*\n", encoding="utf-8")
    return folder


@pytest.fixture(scope="session")
def empty_claude_sdk(tmp_path_factory: pytest.TempPathFactory) -> Path:
    data = tmp_path_factory.mktemp("empty-claude-sdk")
    _claude_sdk_env(data)
    return data


@pytest.fixture
def fake_clock(repo, tmp_path, monkeypatch, request):
    """Advance sleeps without waiting; Forge and its gh children share elapsed time.

    An indirect parameter can jump the 60-second check polls across queue boundaries.
    Subprocess deadlines and OS wait polling retain real time.
    """
    monkeypatch.setenv("FORGE_CHECKS_POLL", "60")
    folder = tmp_path / "clock"
    folder.mkdir()
    offset = folder / "elapsed"
    offset.write_text("0", encoding="utf-8")
    (folder / "sitecustomize.py").write_text(f'''import os, subprocess, sys, threading, time
from pathlib import Path
from types import SimpleNamespace
subprocess.time = SimpleNamespace(sleep=time.sleep)
real = time.monotonic
real_cond_wait = threading.Condition.wait
offset = Path({offset.as_posix()!r})
poll_seconds = {getattr(request, "param", None)!r}
poll_interval = float(os.environ.get("FORGE_CHECKS_POLL", "60"))

def monotonic():
    for _ in range(20):
        try:
            text = offset.read_text("utf-8").strip()
            if text:
                return real() + float(text)
        except (OSError, ValueError):
            pass
    return real()

def sleep(seconds):
    if poll_seconds is not None and any(
        abs(seconds - poll_interval * factor) <= max(0.005, poll_interval * 0.05)
        for factor in (1, 2, 4)
    ):
        seconds = max(seconds, poll_seconds)
    current = 0.0
    for _ in range(20):
        try:
            text = offset.read_text("utf-8").strip()
            if text:
                current = float(text)
                break
        except (OSError, ValueError):
            pass
    tmp = offset.with_name(f"elapsed.{{os.getpid()}}.{{threading.get_ident()}}.tmp")
    tmp.write_text(str(current + seconds), encoding="utf-8")
    for _ in range(20):
        try:
            os.replace(tmp, offset)
            break
        except PermissionError:
            pass
    else:
        tmp.unlink(missing_ok=True)

def cond_wait(self, timeout=None):
    if timeout is None or timeout <= 0:
        return real_cond_wait(self, timeout)
    if sys._getframe(1).f_code.co_filename.endswith("runner_events.py"):
        if real_cond_wait(self, min(timeout, 0.02)):
            return True
        time.sleep(timeout)
        return False
    return real_cond_wait(self, timeout)

time.sleep = sleep
time.monotonic = monotonic
threading.Condition.wait = cond_wait
''', encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(folder) + os.pathsep + os.environ.get("PYTHONPATH", ""))


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seed_repo: Path,
         request: pytest.FixtureRequest) -> Repo:
    # A launcher's marker and test budget, again: a module fixture may set them as a launcher would.
    monkeypatch.delenv("FORGE_WORKER", raising=False)
    monkeypatch.delenv("FORGE_TEST_CPUS", raising=False)
    gitconfig = tmp_path / "gitconfig"
    # Wait for automatic GC and maintenance (which uses gc.autoDetach as its fallback) before
    # a helper removes a temporary clone; detached maintenance can still write its objects.
    gitconfig.write_text("[user]\n\tname = Forge Test\n\temail = forge-test@example.com\n"
                         "[init]\n\tdefaultBranch = main\n[commit]\n\tgpgsign = false\n"
                         "[gc]\n\tautoDetach = false\n[core]\n\tlongpaths = true\n",
                         encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shutil.copyfile(ROOT / "tests/stubs/json_log.py", bin_dir / "json_log.py")
    _install(bin_dir, "forge", REPO_FORGE_SHIM)
    shutil.copyfile(ROOT / "tests/stubs/pypi.py", bin_dir / "forge_test_pypi.py")
    _install(bin_dir, "gh", GH_STUB.format(python=sys.executable))
    # Sync manages Claude's user-scope plugins. Never let a command test touch
    # the developer's real plugin install or contact its marketplace.
    _install(bin_dir, "claude", f'''#!{sys.executable}
import sys
args = sys.argv[1:]
if args == ["--version"]:
    print("2.1.291 (Claude Code)")
elif args == ["plugin", "marketplace", "list", "--json"]:
    print('[{{"name":"symphonyforge","source":"github","repo":"knacklabs/symphonyforge"}}]')
elif args == ["plugin", "list", "--json"]:
    print('[{{"id":"symphonyforge@symphonyforge","scope":"user","enabled":true,"version":"1.2.6"}}]')
''')
    # forge upgrade updates the Codex CLI. Its stub sits in its own folder, outside any
    # installer's folder, so a test that drops "folders with a codex" from PATH keeps bin_dir.
    codex_dir = tmp_path / "codex-bin"
    codex_dir.mkdir()
    _install(codex_dir, "codex", f'#!{sys.executable}\nprint("codex-cli 0.1.0")\n')
    monkeypatch.setenv("PATH", os.pathsep.join([str(bin_dir), str(codex_dir), os.environ["PATH"]]))
    data = tmp_path / "data"
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    _install(bin_dir, "codex-app-server",
             (ROOT / "tests/stubs/codex-app-server").read_text(encoding="utf-8"))
    monkeypatch.setenv("PYTHONPATH", str(bin_dir) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    # Host hooks find forge through uv's tool folders, so those name this one too.
    monkeypatch.setenv("XDG_BIN_HOME", str(bin_dir))
    monkeypatch.delenv("UV_TOOL_BIN_DIR", raising=False)

    remote, path = tmp_path / "remote.git", tmp_path / "repo"
    # copytree uses independent files, including Git objects; no clone hardlinks.
    shutil.copytree(seed_repo / "remote.git", remote)
    shutil.copytree(seed_repo / "repo", path)
    made = Repo(path, bin_dir, request)
    if "sdk_data" in request.fixturenames:
        made.enable_sdks()
    made.git("remote", "set-url", "origin", str(remote), _fixture_remote=True)
    return made


@pytest.fixture
def claude_session(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    """Claude Code coordinates instead: Codex workers run through the kit, a cold read on Codex."""
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")


@pytest.fixture
def gh(repo: Repo) -> StubGh:
    return StubGh(repo.bin)


def _payload(event: str, cwd: Path, tool: str | None, tool_input: dict[str, Any] | None,
             tool_response: dict[str, Any] | None) -> dict[str, Any]:
    payload: dict[str, Any] = {"session_id": uuid.uuid4().hex, "cwd": str(cwd),
                               "transcript_path": str(cwd / "transcript.jsonl"),
                               "hook_event_name": event}
    if event == "SessionStart":
        payload["source"] = "startup"
    if tool:
        payload.update(tool_name=tool, tool_use_id=uuid.uuid4().hex, tool_input=tool_input or {})
    if tool_response is not None:
        payload["tool_response"] = tool_response
    return payload


Builder = Callable[..., dict[str, Any]]


@pytest.fixture
def isolated_codex_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "isolated-codex-home"
    home.mkdir(mode=0o700)
    monkeypatch.setenv("CODEX_HOME", str(home))
    return home


@pytest.fixture
def claude_payload(repo: Repo) -> Builder:
    """A Claude Code hook payload: claude_payload("PreToolUse", "Bash", {"command": "ls"})."""
    def build(event: str, tool: str | None = None, tool_input: dict[str, Any] | None = None,
              tool_response: dict[str, Any] | None = None, cwd: Path | None = None,
              ) -> dict[str, Any]:
        return _payload(event, cwd or repo.path, tool, tool_input, tool_response)
    return build


@pytest.fixture
def codex_payload(repo: Repo) -> Builder:
    """A Codex hook payload: codex_payload("PostToolUse", "request_user_input", {...}, {...})."""
    def build(event: str, tool: str | None = None, tool_input: dict[str, Any] | None = None,
              tool_response: dict[str, Any] | None = None, cwd: Path | None = None,
              ) -> dict[str, Any]:
        payload = _payload(event, cwd or repo.path, tool, tool_input, tool_response)
        payload["model"] = "gpt-5-codex"
        if tool:
            payload["turn_id"] = uuid.uuid4().hex
        return payload
    return build


def assert_next_follows(report: str, advice: str, next_line: str) -> None:
    """The report has the advice line, with the Next line right after it; position in the report is free."""
    lines = report.splitlines()
    at = [i for i, line in enumerate(lines) if line == advice]
    assert at, report
    assert lines[at[0] + 1:at[0] + 2] == [next_line], report
