"""Exercise Forge's real Windows console path through ConPTY.

Test audit:
1. Protects Windows console rendering, live refresh, both exit keys, and console-mode restore.
2. A Win32 console or msvcrt regression can break this path while Linux pseudo-terminal proof passes.
3. Extend tests/test_runner_terminal_view.py::test_2_terminal_view_follows_runner_activity.
   Its Linux pseudo-terminal path cannot exercise Win32 console APIs.
4. No production seam is needed; this test launches the Forge CLI in a real ConPTY.
"""
from __future__ import annotations

import ctypes
import json
import queue
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")


class _Coord(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class _StartupInfo(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(wintypes.BYTE)),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class _StartupInfoEx(ctypes.Structure):
    _fields_ = [("StartupInfo", _StartupInfo), ("lpAttributeList", ctypes.c_void_p)]


class _ProcessInfo(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class _ConPTY:
    """A real Windows pseudo console, backed by the operating system's ConPTY APIs."""

    def __init__(self, command: list[str], cwd: Path):
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._configure_api()
        self.input_write = wintypes.HANDLE()
        self.output_read = wintypes.HANDLE()
        self.input_read = wintypes.HANDLE()
        self.output_write = wintypes.HANDLE()
        self.pseudo = wintypes.HANDLE()
        self.process = _ProcessInfo()
        self.attributes = None
        self.attribute_list = ctypes.c_void_p()
        self.attributes_initialized = False
        self.output: queue.Queue[bytes | None] = queue.Queue()
        self.collected = bytearray()
        self.reader = None
        try:
            self._check(self.kernel.CreatePipe(ctypes.byref(self.input_read), ctypes.byref(self.input_write), None, 0),
                        "create the console input pipe")
            self._check(self.kernel.CreatePipe(ctypes.byref(self.output_read), ctypes.byref(self.output_write), None, 0),
                        "create the console output pipe")
            result = self.kernel.CreatePseudoConsole(_Coord(100, 30), self.input_read, self.output_write, 0,
                                                     ctypes.byref(self.pseudo))
            self._check(result == 0, "open a Windows pseudo console")
            self.kernel.CloseHandle(self.input_read)
            self.input_read = wintypes.HANDLE()
            self.kernel.CloseHandle(self.output_write)
            self.output_write = wintypes.HANDLE()

            required = ctypes.c_size_t()
            self.kernel.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(required))
            self.attributes = ctypes.create_string_buffer(required.value)
            self.attribute_list = ctypes.cast(self.attributes, ctypes.c_void_p)
            self._check(self.kernel.InitializeProcThreadAttributeList(
                self.attribute_list, 1, 0, ctypes.byref(required)), "prepare the console process")
            self.attributes_initialized = True
            self._check(self.kernel.UpdateProcThreadAttribute(
                self.attribute_list, 0, 0x00020016, self.pseudo, ctypes.sizeof(self.pseudo), None, None),
                "attach the console to Forge")

            startup = _StartupInfoEx()
            startup.StartupInfo.cb = ctypes.sizeof(startup)
            startup.lpAttributeList = self.attribute_list
            info = _ProcessInfo()
            command_line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
            self._check(self.kernel.CreateProcessW(
                command[0], command_line, None, None, False, 0x00080000, None, str(cwd),
                ctypes.byref(startup), ctypes.byref(info)), "start the terminal check")
            self.process = info
            self.kernel.CloseHandle(info.hThread)

            self.reader = threading.Thread(target=self._read_output, daemon=True)
            self.reader.start()
        except BaseException:
            self.close()
            raise

    def _configure_api(self) -> None:
        kernel = self.kernel
        kernel.CreatePipe.argtypes = (ctypes.POINTER(wintypes.HANDLE), ctypes.POINTER(wintypes.HANDLE),
                                      ctypes.c_void_p, wintypes.DWORD)
        kernel.CreatePipe.restype = wintypes.BOOL
        kernel.CreatePseudoConsole.argtypes = (_Coord, wintypes.HANDLE, wintypes.HANDLE,
                                                wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
        kernel.CreatePseudoConsole.restype = ctypes.c_long
        kernel.ClosePseudoConsole.argtypes = (wintypes.HANDLE,)
        kernel.InitializeProcThreadAttributeList.argtypes = (ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                                              ctypes.POINTER(ctypes.c_size_t))
        kernel.InitializeProcThreadAttributeList.restype = wintypes.BOOL
        kernel.UpdateProcThreadAttribute.argtypes = (ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t,
                                                      ctypes.c_void_p, ctypes.c_size_t,
                                                      ctypes.c_void_p, ctypes.c_void_p)
        kernel.UpdateProcThreadAttribute.restype = wintypes.BOOL
        kernel.DeleteProcThreadAttributeList.argtypes = (ctypes.c_void_p,)
        kernel.CreateProcessW.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p,
                                          ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p,
                                          wintypes.LPCWSTR, ctypes.POINTER(_StartupInfoEx),
                                          ctypes.POINTER(_ProcessInfo))
        kernel.CreateProcessW.restype = wintypes.BOOL
        kernel.ReadFile.argtypes = (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                    ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p)
        kernel.ReadFile.restype = wintypes.BOOL
        kernel.WriteFile.argtypes = (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                     ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p)
        kernel.WriteFile.restype = wintypes.BOOL
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)

    @staticmethod
    def _check(ok: bool, action: str) -> None:
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error(), f"Could not {action}")

    def _read_output(self) -> None:
        try:
            while True:
                buffer = ctypes.create_string_buffer(8192)
                count = wintypes.DWORD()
                if not self.kernel.ReadFile(self.output_read, buffer, len(buffer), ctypes.byref(count), None):
                    break
                if not count.value:
                    break
                self.output.put(buffer.raw[:count.value])
        finally:
            self.output.put(None)

    def send(self, value: bytes) -> None:
        data = ctypes.create_string_buffer(value)
        written = wintypes.DWORD()
        self._check(self.kernel.WriteFile(self.input_write, data, len(value), ctypes.byref(written), None),
                    "send a terminal key")
        assert written.value == len(value)

    def text(self) -> str:
        return _ANSI.sub("", self.collected.decode("utf-8", errors="replace"))

    def wait_for(self, predicate, what: str, timeout: float = 25) -> str:
        deadline = time.monotonic() + timeout
        while True:
            current = self.text()
            if predicate(current):
                return current
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(f"timed out waiting for {what}; terminal output: {current[-2000:]}")
            try:
                chunk = self.output.get(timeout=remaining)
            except queue.Empty:
                raise AssertionError(f"timed out waiting for {what}; terminal output: {self.text()[-2000:]}")
            if chunk is None:
                raise AssertionError(f"terminal closed before {what}; terminal output: {self.text()[-2000:]}")
            self.collected.extend(chunk)

    def wait_for_exit(self, timeout: float = 20) -> int:
        result = self.kernel.WaitForSingleObject(self.process.hProcess, int(timeout * 1000))
        assert result == 0, f"terminal process did not exit; output: {self.text()[-2000:]}"
        code = wintypes.DWORD()
        self._check(self.kernel.GetExitCodeProcess(self.process.hProcess, ctypes.byref(code)),
                    "read the terminal exit status")
        return code.value

    def close(self) -> None:
        if self.process.hProcess:
            if self.kernel.WaitForSingleObject(self.process.hProcess, 1000) != 0:
                try:
                    self.send(b"q")
                except OSError:
                    pass
            if self.kernel.WaitForSingleObject(self.process.hProcess, 5000) != 0:
                self.kernel.TerminateProcess(self.process.hProcess, 1)
                self.kernel.WaitForSingleObject(self.process.hProcess, 5000)
            self.kernel.CloseHandle(self.process.hProcess)
            self.process.hProcess = wintypes.HANDLE()
        if self.pseudo:
            self.kernel.ClosePseudoConsole(self.pseudo)
            self.pseudo = wintypes.HANDLE()
        for handle in (self.input_read, self.output_write, self.input_write, self.output_read):
            if handle:
                self.kernel.CloseHandle(handle)
        if self.attribute_list and self.attributes_initialized:
            self.kernel.DeleteProcThreadAttributeList(self.attribute_list)
        if self.reader is not None:
            self.reader.join(timeout=2)


def check_windows_console_view(repo, tmp_path: Path, exit_key: bytes) -> None:
    """Run the real Windows console view and verify a refresh and terminal restoration."""
    wrapper = tmp_path / "run-watch.py"
    mode_record = tmp_path / "console-mode.json"
    wrapper.write_text(
        "import ctypes, json, msvcrt, os, pathlib, runpy, sys\n"
        "from ctypes import wintypes\n"
        "kernel = ctypes.WinDLL('kernel32', use_last_error=True)\n"
        # Windows Python gets terminal dimensions through the Win32 standard handles for fds 0–2.
        "console_streams = []\n"
        "for fd, device, access in [(0, 'CONIN$', 'r'), (1, 'CONOUT$', 'w'), (2, 'CONOUT$', 'w')]:\n"
        "    console = open(device, access, encoding='utf-8')\n"
        "    console_streams.append(console)\n"
        "    if console.fileno() != fd:\n"
        "        os.dup2(console.fileno(), fd)\n"
        "    handle = ctypes.c_void_p(msvcrt.get_osfhandle(fd))\n"
        "    if not kernel.SetStdHandle(-10 - fd, handle):\n"
        "        raise ctypes.WinError(ctypes.get_last_error())\n"
        "sys.stdin = open(0, encoding='utf-8', closefd=False)\n"
        "sys.stdout = open(1, 'w', encoding='utf-8', buffering=1, closefd=False)\n"
        "sys.stderr = open(2, 'w', encoding='utf-8', buffering=1, closefd=False)\n"
        "handle = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdout.fileno()))\n"
        "def mode():\n"
        "    value = wintypes.DWORD()\n"
        "    return value.value if kernel.GetConsoleMode(handle, ctypes.byref(value)) else None\n"
        "original = mode()\n"
        "if original is None or not kernel.SetConsoleMode(handle, original & ~4):\n"
        "    raise ctypes.WinError(ctypes.get_last_error())\n"
        "before = mode()\n"
        f"command = {json.dumps(str(repo.bin / 'forge'))}\n"
        "sys.argv = [command, 'next', '--watch']\n"
        "try:\n"
        "    runpy.run_path(command, run_name='__main__')\n"
        "finally:\n"
        f"    pathlib.Path({json.dumps(str(mode_record))}).write_text(\n"
        "        json.dumps({'before': before, 'after': mode()}), encoding='utf-8')\n",
        encoding="utf-8",
    )

    terminal = _ConPTY([sys.executable, str(wrapper)], repo.path)
    try:
        first = terminal.wait_for(lambda screen: "Nothing is running. Nothing needs you." in screen
                                  and "Ctrl+C close" in screen, "the idle view")
        assert "Last merge:" not in first

        repo.git("switch", "-q", "-c", "runview-windows-merge")
        repo.write("runview-windows-merge.txt", "Local merge for the Windows terminal view.\n")
        repo.git("add", "runview-windows-merge.txt")
        repo.git("commit", "-q", "-m", "Add local merge evidence")
        repo.git("switch", "-q", "main")
        repo.git("merge", "--no-ff", "-q", "-m", "Windows terminal proof",
                 "-m", "Forge-merged: runner-view-windows-proof", "runview-windows-merge")
        refreshed = terminal.wait_for(lambda screen: "Last merge: Windows terminal proof" in screen,
                                      "the live merge refresh")
        assert "Nothing is running." in refreshed

        terminal.send(exit_key)
        exit_code = terminal.wait_for_exit()
        assert exit_code == (0 if exit_key == b"q" else 130)
        result = json.loads(mode_record.read_text("utf-8"))
        assert result["before"] is not None
        assert result["before"] & 4 == 0
        assert result["before"] == result["after"]
    finally:
        terminal.close()
