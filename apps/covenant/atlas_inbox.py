"""Session-local, one-use handoff. No file paths, commands, or automatic saves."""

import ctypes
import mmap
import os
import struct
from ctypes import wintypes

from atlas_launch import PREVIEW_LIMIT, REWARD_COUNTS, parse_preview

LINK = "Local\\DS3CovenantRouteTool.link.v1"
SIZE = PREVIEW_LIMIT + 64
_EMPTY = bytes(16)


def parse_handoff(payload):
    # Only two operations exist: focus and show a validated one-character draft.
    if payload == b"show":
        return None, ""
    key, separator, raw = payload.partition(b"\n")
    material = key.decode("ascii")
    if not separator or (material and material not in REWARD_COUNTS):
        raise ValueError("unknown material")
    report = parse_preview(raw)
    if len(report["players"]) != 1:
        raise ValueError("expected one character")
    return report, material


class AtlasInbox:
    """The main window owns a PID and a pending request ID, never a permanent stock file."""

    def __init__(self, name=LINK):
        self.name = name
        self.box = mmap.mmap(-1, 24, tagname=name)
        self.box[:] = struct.pack("<II", os.getpid(), 0) + _EMPTY

    def close(self):
        self.box[:] = bytes(24)
        self.box.close()

    def poll(self, controller, window):
        if self.box[4] != 1:
            return
        request = self.box[8:24]
        if request == _EMPTY:
            self.box[4] = 0
            return
        # If the sender timed out, a new empty mapping has no ready marker.
        try:
            with mmap.mmap(-1, SIZE, tagname=self.name + "." + request.hex()) as data:
                if self.box[8:24] != request or self.box[4] != 1:
                    return
                self.box[4] = 0
                state, size = struct.unpack_from("<II", data)
                if state != 1:
                    return
                result = 4
                try:
                    if 0 < size <= SIZE - 8:
                        preview, key = parse_handoff(data[8:8 + size])
                        result = controller.accept_atlas(preview, key)
                except (ValueError, TypeError, RecursionError, KeyError):
                    pass
                data[8:] = bytes(SIZE - 8)
                if result in (2, 5):
                    self._raise_window(window)
                struct.pack_into("<I", data, 0, result)
        except (OSError, ValueError):
            if self.box[8:24] == request:
                self.box[4] = 0

    @staticmethod
    def _raise_window(window):
        try:
            user = ctypes.windll.user32
            handle = wintypes.HWND(window.native.Handle.ToInt64())
            if user.IsIconic(handle):
                user.ShowWindowAsync(handle, 9)  # SW_RESTORE
            user.SetForegroundWindow(handle)
        except (AttributeError, OSError, RuntimeError):
            pass
