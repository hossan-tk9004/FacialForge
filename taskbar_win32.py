"""Give the browser's Facial Forge window its own Windows taskbar icon."""
import ctypes
from ctypes import wintypes as wt
from functools import lru_cache
import threading
import time
from uuid import UUID


_user = ctypes.WinDLL("user32", use_last_error=True)
_shell = ctypes.WinDLL("shell32")
_ole = ctypes.WinDLL("ole32")
_enum = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
_user.EnumWindows.argtypes = (_enum, wt.LPARAM)
_user.IsWindowVisible.argtypes = (wt.HWND,)
_user.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
_user.GetWindowTextW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
_user.LoadImageW.argtypes = (wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT)
_user.LoadImageW.restype = wt.HANDLE
_user.SendMessageTimeoutW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT,
                                    wt.UINT, ctypes.POINTER(ctypes.c_size_t))
_user.SendMessageTimeoutW.restype = wt.LPARAM

_TITLE = "Facial Forge — Blender / Loopcut Workspace"
_APP_ID = "FacialForge.Workspace"


class _PropertyKey(ctypes.Structure):
    _fields_ = [("guid", ctypes.c_ubyte * 16), ("pid", wt.DWORD)]


class _StringVariant(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ushort), ("reserved", ctypes.c_ushort * 3),
                ("value", wt.LPCWSTR), ("padding", ctypes.c_void_p)]


def _set_taskbar_properties(window, icon):
    iid = (ctypes.c_ubyte * 16).from_buffer_copy(UUID("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99").bytes_le)
    store = ctypes.c_void_p()
    get_store = _shell.SHGetPropertyStoreForWindow
    get_store.argtypes = (wt.HWND, ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(ctypes.c_void_p))
    get_store.restype = ctypes.c_long
    if get_store(window, iid, ctypes.byref(store)) < 0:
        return
    vtable = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    set_value = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_PropertyKey),
                                   ctypes.POINTER(_StringVariant))(vtable[6])
    release = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)(vtable[2])
    guid = (ctypes.c_ubyte * 16).from_buffer_copy(UUID("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3").bytes_le)
    try:
        for pid, value in ((3, f"{icon},0"), (5, _APP_ID)):
            key = _PropertyKey(guid, pid)
            string = _StringVariant(31, (ctypes.c_ushort * 3)(), value, None)
            set_value(store, ctypes.byref(key), ctypes.byref(string))
    finally:
        release(store)


def browser_windows():
    windows = {}

    @_enum
    def collect(window, _):
        name = ctypes.create_unicode_buffer(64)
        _user.GetClassNameW(window, name, len(name))
        if name.value == "Chrome_WidgetWin_1":
            title = ctypes.create_unicode_buffer(256)
            _user.GetWindowTextW(window, title, len(title))
            windows[window] = title.value
        return True

    _user.EnumWindows(collect, 0)
    return windows


@lru_cache(maxsize=None)
def _load_icon(path, size):
    # HWNDs can use these handles for the rest of the Blender session.
    return _user.LoadImageW(None, path, 1, size, size, 0x0010)


def _apply_to_new_window(before, icon):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        for window, title in browser_windows().items():
            if window in before or not title.startswith(_TITLE) or not _user.IsWindowVisible(window):
                continue
            for slot, size in ((0, 16), (1, 32)):
                handle = _load_icon(str(icon), size)
                if handle:
                    result = ctypes.c_size_t()
                    _user.SendMessageTimeoutW(window, 0x0080, slot, handle, 2, 500, ctypes.byref(result))
            if _ole.CoInitializeEx(None, 0x2) >= 0:
                try:
                    _set_taskbar_properties(window, icon)
                finally:
                    _ole.CoUninitialize()
            return
        time.sleep(.05)


def apply_to_new_window(before, icon):
    threading.Thread(target=_apply_to_new_window, args=(before, icon),
                     daemon=True, name="FacialForge-Taskbar").start()
