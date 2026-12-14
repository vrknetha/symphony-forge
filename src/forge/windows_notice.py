"""Display one owner stop on the Windows desktop without blocking the runner."""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from uuid import UUID

CLSID_USER_NOTIFICATION = UUID("0010890e-8789-413c-adbc-48f5b511b3af")
IID_USER_NOTIFICATION = UUID("ba9711ba-5893-4787-a7e1-41277151550b")
CLSCTX_INPROC_SERVER = 1
COINIT_APARTMENTTHREADED = 2
NIIF_INFO = 1
DISPLAY_MS = 5000


def show(title: str, body: str) -> None:
    ole = ctypes.OleDLL("ole32")
    ole.CoUninitialize.restype = None
    ole.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    try:
        clsid = (ctypes.c_uint32 * 4).from_buffer_copy(CLSID_USER_NOTIFICATION.bytes_le)
        iid = (ctypes.c_uint32 * 4).from_buffer_copy(IID_USER_NOTIFICATION.bytes_le)
        notice = ctypes.c_void_p()
        ole.CoCreateInstance(ctypes.byref(clsid), None, CLSCTX_INPROC_SERVER,
                             ctypes.byref(iid), ctypes.byref(notice))
        table = ctypes.cast(notice, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        # Slots follow IUnknown and IUserNotification in the Windows SDK header.
        release = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(table[2])
        try:
            set_balloon = ctypes.WINFUNCTYPE(
                ctypes.HRESULT, ctypes.c_void_p, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            )(table[3])
            display = ctypes.WINFUNCTYPE(
                ctypes.HRESULT, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
            )(table[6])
            set_balloon(notice, title, body, NIIF_INFO)
            display(notice, None, DISPLAY_MS)
        finally:
            release(notice)
    finally:
        ole.CoUninitialize()


if __name__ == "__main__":
    try:
        show(*sys.argv[1:])
    except OSError:
        # Windows can refuse delivery when the runner has no interactive desktop.
        pass
