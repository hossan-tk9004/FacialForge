"""Initial Windows bounds for the native Blender preview window."""
import ctypes
from ctypes import wintypes
import os

_user32 = ctypes.WinDLL('user32', use_last_error=True)
_enum_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.EnumWindows.argtypes = (_enum_callback, wintypes.LPARAM)
_user32.IsWindowVisible.argtypes = (wintypes.HWND,)
_user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
_user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
_user32.MonitorFromWindow.restype = wintypes.HANDLE
_user32.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT)


class MonitorInfo(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT),
                ('work', wintypes.RECT), ('flags', wintypes.DWORD)]


_user32.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(MonitorInfo))


def visible_windows():
    result = set()
    process_id = os.getpid()

    @_enum_callback
    def collect(window, _):
        owner = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == process_id and _user32.IsWindowVisible(window):
            result.add(window)
        return True

    return result if _user32.EnumWindows(collect, 0) else set()


def size_new_window(before):
    if not before:
        return
    added = visible_windows() - before
    if len(added) != 1:
        return
    window = added.pop()
    info = MonitorInfo()
    info.size = ctypes.sizeof(info)
    monitor = _user32.MonitorFromWindow(window, 2)  # Nearest monitor if the window spans the edge.
    if not monitor or not _user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return
    work = info.work
    width, height = work.right - work.left, work.bottom - work.top
    preview_width, preview_height = round(width * .60), round(height * .55)
    x, y = work.left + (width - preview_width) // 2, work.top + (height - preview_height) // 2
    _user32.SetWindowPos(window, None, x, y, preview_width, preview_height, 0x0004 | 0x0010)
