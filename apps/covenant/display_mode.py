"""Read monitor bounds at startup and display mode during a manual check."""

import ctypes
from ctypes import wintypes


class MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("display", wintypes.RECT), ("work", wintypes.RECT),
                ("flags", wintypes.DWORD), ("device", wintypes.WCHAR * 32)]


U32 = ctypes.c_uint32
# WinGDI DISPLAYCONFIG_PATH_INFO and DISPLAYCONFIG_MODE_INFO have fixed-width
# members, with source and target identifiers at DWORD offsets 0 and 5.
PathInfo = U32 * 18
ModeInfo = ctypes.c_uint64 * 8
ACTIVE_PATHS = 2
SOURCE_NAME = 1
ADVANCED_COLOR_INFO_2 = 15
COLOR_MODES = {0: "SDR", 1: "宽色域", 2: "HDR"}


def display_modes(user, device):
    paths, modes = U32(), U32()
    if user.GetDisplayConfigBufferSizes(ACTIVE_PATHS, ctypes.byref(paths), ctypes.byref(modes)):
        return None
    if not paths.value or not modes.value:
        return None
    entries, buffers = (PathInfo * paths.value)(), (ModeInfo * modes.value)()
    if user.QueryDisplayConfig(ACTIVE_PATHS, ctypes.byref(paths), entries,
                               ctypes.byref(modes), buffers, None):
        return None

    # Duplicate outputs may use different modes. Never infer a mode from
    # the primary display or from the user's HDR preference bit.
    results = set()
    for path in entries[:paths.value]:
        name = (U32 * 21)(SOURCE_NAME, 84, *path[:3])
        if user.DisplayConfigGetDeviceInfo(ctypes.byref(name)):
            return None
        source = ctypes.wstring_at(ctypes.addressof(name) + 20, 32).split("\0", 1)[0]
        if device != source:
            continue
        color = (U32 * 9)(ADVANCED_COLOR_INFO_2, 36, *path[5:8])
        if user.DisplayConfigGetDeviceInfo(ctypes.byref(color)):
            return None
        results.add(COLOR_MODES.get(color[8]))
    return results.pop() if len(results) == 1 else None


def game_monitor(hwnd):
    user = ctypes.WinDLL("user32")
    monitor_of = user.MonitorFromWindow
    monitor_of.argtypes = (wintypes.HWND, wintypes.DWORD)
    monitor_of.restype = wintypes.HANDLE
    monitor = monitor_of(hwnd, 0)
    get_info = user.GetMonitorInfoW
    get_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(MonitorInfo))
    get_info.restype = wintypes.BOOL
    info = MonitorInfo()
    info.size = ctypes.sizeof(info)
    if not monitor or not get_info(monitor, ctypes.byref(info)):
        return None
    return info


def game_display_mode(hwnd):
    info = game_monitor(hwnd)
    return display_modes(ctypes.WinDLL("user32"), info.device) if info else None
